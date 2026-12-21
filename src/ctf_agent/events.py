"""Initialize events and retrieve their immutable Phase 1 import."""

from uuid import UUID, uuid4

from .models import proposal, utc_now
from .storage import WorkspaceError, ensure_directory, read_record, sync_directory, write_record, writer_lock

EVENT_SCHEMA = 1


def load_event(root):
    marker = root / ".ctf"
    ensure_directory(marker)
    try:
        event = read_record(marker / "event.json", EVENT_SCHEMA)
    except FileNotFoundError:
        raise WorkspaceError("missing_context", "The event marker is missing.") from None
    try:
        UUID(event["event_id"])
        proposal(event["import"])
        if type(event["revision"]) is not int or event["revision"] != 1:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, WorkspaceError):
        raise WorkspaceError("corrupt_data", "Invalid event record.") from None
    return event


def initialize(root, raw):
    imported = proposal(raw)
    marker = root / ".ctf"
    marker_file = marker / "event.json"
    if marker_file.exists() or marker_file.is_symlink():
        load_event(root)
    ensure_directory(marker, create=True)
    sync_directory(root)
    with writer_lock(marker):
        if marker_file.exists() or marker_file.is_symlink():
            event = load_event(root)
            if event["import"] != imported:
                raise WorkspaceError("event_exists", "This workspace already has a different import.")
        else:
            event = {
                "schema_version": EVENT_SCHEMA,
                "event_id": str(uuid4()),
                "revision": 1,
                "created_at": utc_now(),
                "import": imported,
            }
            write_record(marker / "event.json", event)
    return {
        "event_id": event["event_id"],
        "revision": event["revision"],
        "name": imported["name"],
        "challenge_ids": [entry["id"] for entry in imported["challenges"]],
    }


def find_challenge(event, challenge_id):
    for entry in event["import"]["challenges"]:
        if entry["id"] == challenge_id:
            return entry
    raise WorkspaceError("unknown_challenge", "Challenge ID is absent from this event.")
