"""Bounded CTfolio transfer format. Member names are never extraction paths."""

import hashlib
import json
import os
import re
from pathlib import Path

from . import event_transfer, profile_transfer
from .installation import directories
from .models import fields
from .paths import discover_event
from .storage import WorkspaceError, atomic_write, parse_json, regular_fd

MAGIC = b"CTfolio\n"
MAX_TOTAL = 128 << 20
MAX_HEADER = 128 << 10
MAX_RECORD = 16 << 20
MAX_MEMBERS = 513
BLOB = re.compile(r"attachments/([a-f0-9]{64})")


def invalid():
    raise WorkspaceError("invalid_bundle", "Invalid, damaged or oversized CTfolio bundle.")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def check_member(name, size, kind):
    if name == kind + ".json":
        limit = MAX_RECORD
    elif kind == "event" and BLOB.fullmatch(name):
        limit = 64 << 20
    else:
        invalid()
    if type(size) is not int or not 0 <= size <= limit:
        invalid()


def pack(kind, payload, blobs):
    members = {kind + ".json": encode(payload), **blobs}
    if len(members) > MAX_MEMBERS or sum(map(len, members.values())) > MAX_TOTAL:
        invalid()
    entries = []
    for name, content in members.items():
        check_member(name, len(content), kind)
        entries.append({"path": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()})
    header = encode({"schema_version": 1, "type": kind, "members": entries})
    if len(header) > MAX_HEADER:
        invalid()
    return b"".join([MAGIC, len(header).to_bytes(4, "big"), header, *members.values()])


def unpack(path):
    directories(path.absolute().parent)
    with os.fdopen(regular_fd(path, os.O_RDONLY), "rb") as stream:
        if stream.read(len(MAGIC)) != MAGIC:
            invalid()
        length = int.from_bytes(stream.read(4), "big")
        if not 0 < length <= MAX_HEADER:
            invalid()
        header = parse_json(stream.read(length).decode(), "invalid_bundle")
        fields(header, ("schema_version", "type", "members"))
        if type(header["schema_version"]) is not int or header["schema_version"] != 1:
            raise WorkspaceError("unsupported_schema", "Use a compatible CTfolio bundle reader.")
        kind, entries = header["type"], header["members"]
        if kind not in ("profile", "event") or type(entries) is not list or len(entries) > MAX_MEMBERS:
            invalid()
        members = {}
        total = 0
        for item in entries:
            fields(item, ("path", "size", "sha256"))
            name, size = item["path"], item["size"]
            check_member(name, size, kind)
            total += size
            if name in members or total > MAX_TOTAL:
                invalid()
            data = stream.read(size)
            if len(data) != size or hashlib.sha256(data).hexdigest() != item["sha256"]:
                invalid()
            if name.startswith("attachments/") and name != "attachments/" + item["sha256"]:
                invalid()
            members[name] = data
        if stream.read(1):
            invalid()
        payload = parse_json(members.pop(kind + ".json").decode(), "invalid_bundle")
        return kind, payload, members


def destination(path):
    path = Path(os.path.abspath(path))
    directories(path.parent)
    if path.exists() or path.is_symlink():
        raise WorkspaceError("destination_exists", "Choose a new destination. Existing data was preserved.")
    return path


def transfer(args):
    try:
        return run(args)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        invalid()


def run(args):
    if args.command == "export":
        target = destination(args.path)
        if getattr(args, "event", None):
            kind = "event"
            root = discover_event(None if args.event is True else args.event)
            payload, blobs, details = event_transfer.export(root, args)
        else:
            if args.include_flags or args.include_files or args.include_text:
                raise WorkspaceError("invalid_arguments", "Private selections require an event export.")
            kind = "profile"
            payload, blobs = profile_transfer.export(), {}
            details = {"events": len(payload["events"]), "lessons": len(payload["lessons"])}
        content = pack(kind, payload, blobs)
        details["bytes"] = len(content)
        if args.apply:
            atomic_write(target, content, exclusive=True)
    else:
        kind, payload, blobs = unpack(args.path)
        if kind == "event":
            if args.trust_lessons or not args.into:
                raise WorkspaceError("invalid_arguments", "Supply --into NEW_DIRECTORY for event imports.")
            details = event_transfer.restore(destination(args.into), payload, blobs, args.apply)
        else:
            if args.into:
                raise WorkspaceError("invalid_arguments", "Profile imports use the current XDG profile.")
            details = profile_transfer.restore(payload, args.trust_lessons, args.apply)
    return {"type": kind, "applied": args.apply, "plaintext": True, **details}, []
