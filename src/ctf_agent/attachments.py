"""Private content-addressed copies of explicitly registered inbox files."""

import hashlib
import os
import stat
from contextlib import ExitStack, contextmanager
from copy import deepcopy

from .events import find_challenge, load_event, upgrade_record
from .finish_state import require_live
from .models import attachment_name, utc_now
from .storage import WorkspaceError, atomic_write, ensure_directory, read_bytes, sync_directory, writer_lock
from .updates import check_revision, commit, digest, envelope, request_receipt

MAX_BYTES = 64 * 1024 * 1024


@contextmanager
def inbox_file(root, challenge_id, name):
    with ExitStack() as stack:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        try:
            for part in ("challenges", challenge_id, "files"):
                fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                stack.callback(os.close, fd)
            file_fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
        except FileNotFoundError:
            raise WorkspaceError("missing_attachment", "Place the attachment in the challenge files directory first.") from None
        except OSError as exc:
            if isinstance(exc, PermissionError):
                raise
            raise WorkspaceError("unsafe_path", "The attachment path must contain regular directories and a regular file.") from None
        with os.fdopen(file_fd, "rb") as stream:
            yield stream


def signature(info):
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def snapshot(root, challenge_id, name):
    with inbox_file(root, challenge_id, name) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise WorkspaceError("unsafe_path", "Only regular attachment files can be registered.")
        if before.st_size > MAX_BYTES:
            raise WorkspaceError("attachment_too_large", "An attachment may contain at most 64 MiB.")
        content = stream.read(MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        if len(content) > MAX_BYTES or signature(before) != signature(after) or len(content) != after.st_size:
            raise WorkspaceError("attachment_changed", "The attachment changed while it was read. Retry after the copy finishes.")
    return content


def store_original(root, sha256, content):
    directory = root / ".ctf" / "attachments"
    ensure_directory(directory, create=True)
    sync_directory(directory.parent)
    path = directory / sha256
    try:
        if read_bytes(path) != content:
            raise WorkspaceError("corrupt_attachment", "A stored attachment copy does not match its digest.")
    except FileNotFoundError:
        atomic_write(path, content)


def list_attachments(event, challenge_id):
    return [versions[-1] for versions in event.get("attachments", {}).get(challenge_id, {}).values()]


def register(root, challenge_id, raw, apply=False, *, downloaded=None, guard=None):
    raw = envelope(raw, ("name",))
    name = attachment_name(raw["name"])
    request_digest = digest(["attachment", challenge_id, raw])

    def perform():
        original = load_event(root)
        event = deepcopy(upgrade_record(original))
        find_challenge(event, challenge_id)
        if guard is not None:
            guard(original)
        replay = request_receipt(event, raw, request_digest)
        if replay is not None:
            return replay
        require_live(root, event)
        check_revision(event, raw["expected_revision"])
        content = snapshot(root, challenge_id, name) if downloaded is None else downloaded
        sha256 = hashlib.sha256(content).hexdigest()
        versions = event["attachments"].setdefault(challenge_id, {}).setdefault(name, [])
        if versions and versions[-1]["sha256"] == sha256:
            if apply:
                store_original(root, sha256, content)
            return {"event_id": event["event_id"], "revision": event["revision"],
                    "attachment": versions[-1], "stale_challenges": [], "applied": False}
        info = {
            "name": name, "version": len(versions) + 1, "size": len(content), "sha256": sha256,
            "registered_at": utc_now(),
        }
        versions.append(info)
        revision = event["revision"] + 1
        response = {
            "event_id": event["event_id"], "revision": revision, "attachment": info,
            "stale_challenges": [challenge_id],
            "previous_bytes_unavailable": len(versions) == 1, "applied": apply,
        }
        receipt = {
            "revision": revision, "request_id": raw["request_id"], "request_digest": request_digest,
            "at": info["registered_at"], "scopes": [f"{challenge_id}/attachments/{name}"], "response": response,
        }
        if apply:
            store_original(root, sha256, content)
        return commit(root, original, event, receipt, apply)

    if not apply:
        return perform()
    load_event(root)
    with writer_lock(root / ".ctf"):
        return perform()
