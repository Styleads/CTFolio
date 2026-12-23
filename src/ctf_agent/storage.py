"""Private JSON records and short-lived Linux writer locks."""

import fcntl
import json
import os
import stat
import tempfile
from contextlib import contextmanager


class WorkspaceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def parse_json(raw, code):
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate key")
            obj[key] = value
        return obj

    def invalid_constant(_value):
        raise ValueError("invalid constant")

    try:
        value = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        # Reject lone JSON surrogates at the boundary, including in object keys.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise WorkspaceError(code, "Expected valid UTF-8 JSON with unique object keys.") from None


def ensure_directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise WorkspaceError("unsafe_path", f"Expected a regular directory at {path.name}.")


def regular_fd(path, flags, mode=0o600):
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    except OSError as exc:
        if path.is_symlink():
            raise WorkspaceError("unsafe_path", f"Symbolic link at {path.name}.") from None
        raise exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise WorkspaceError("unsafe_path", f"Expected a regular file at {path.name}.")
    return fd


def read_bytes(path):
    with os.fdopen(regular_fd(path, os.O_RDONLY), "rb") as stream:
        return stream.read()


def read_record(path, version):
    result = parse_json(read_bytes(path), "corrupt_data")
    if type(result) is not dict or type(result.get("schema_version")) is not int:
        raise WorkspaceError("corrupt_data", f"Missing schema version in {path.name}.")
    supported = version if isinstance(version, tuple) else (version,)
    if result["schema_version"] not in supported:
        raise WorkspaceError(
            "unsupported_schema", f"Unsupported {path.name} schema. Use a compatible CTFolio installation."
        )
    return result


def sync_directory(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, content, *, exclusive=False):
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
        sync_directory(path.parent)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def write_record(path, record):
    raw = json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2)
    atomic_write(path, (raw + "\n").encode("utf-8"))


@contextmanager
def writer_lock(directory, *, wait=True, name="event.lock"):
    fd = regular_fd(directory / name, os.O_CREAT | os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WorkspaceError("writer_busy", "A workspace writer is active. Retry once it finishes.") from None
        yield
    finally:
        os.close(fd)


@contextmanager
def reader_lock(directory):
    """Take a nonblocking shared lock without creating a file during previews."""
    try:
        fd = regular_fd(directory / "event.lock", os.O_RDONLY)
    except FileNotFoundError:
        raise WorkspaceError("missing_lock", "Check the workspace backup. The event lock file is missing.") from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WorkspaceError("writer_busy", "A workspace writer is active. Retry once it finishes.") from None
        yield
    finally:
        os.close(fd)
