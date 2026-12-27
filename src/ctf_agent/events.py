"""Event markers, compatibility reads, and private schema backups."""

from uuid import UUID, uuid4

from .models import attachment_name, integer, proposal, rule_status, utc_now
from .storage import (
    WorkspaceError, atomic_write, ensure_directory, read_bytes, read_record, sync_directory,
    write_record, writer_lock,
)

EVENT_SCHEMA = 2
LINKED_SCHEMA = 3
PLATFORM_SCHEMA = 4


def load_event(root):
    marker = root / ".ctf"
    ensure_directory(marker)
    try:
        event = read_record(marker / "event.json", (1, EVENT_SCHEMA, LINKED_SCHEMA, PLATFORM_SCHEMA))
    except FileNotFoundError:
        raise WorkspaceError("missing_context", "The event marker is missing.") from None
    try:
        UUID(event["event_id"])
        extended = event["schema_version"] in (LINKED_SCHEMA, PLATFORM_SCHEMA)
        proposal(event["import"], extended=extended)
        provider = None
        if "platform" in event:
            from . import providers
            if not extended:
                raise ValueError
            providers.validate_platform(event["platform"], event["current"], schema_version=event["schema_version"])
            provider = providers.platform_provider(event)
            opened = event.get("opened_details", [])
            if not isinstance(opened, list) or not set(opened) <= event["platform"]["observed"].keys():
                raise ValueError
            if "board_tracking" in event:
                from .board_history import validate
                validate(event["board_tracking"], provider=provider)
        revision = event["revision"]
        if type(revision) is not int:
            raise ValueError
        if event["schema_version"] == 1:
            if revision != 1:
                raise ValueError
        else:
            proposal(event["current"], extended=extended)
            if (
                type(event["updates"]) is not list or revision != len(event["updates"]) + 1
                or type(event["work_revisions"]) is not dict
                or type(event["attachments"]) is not dict
                or type(event["hint_purchases"]) is not dict
            ):
                raise ValueError
            work = {}
            purchases = {}
            attachments = {}
            ids = {entry["id"] for entry in event["current"]["challenges"]}
            for number, update in enumerate(event["updates"], start=2):
                response = update["response"]
                if (
                    update["revision"] != number or response["revision"] != number
                    or response["event_id"] != event["event_id"]
                    or type(response["stale_challenges"]) is not list
                ):
                    raise ValueError
                if "board_changes" in response:
                    from .board_history import validate_changes
                    validate_changes(response["board_changes"], ids, provider=provider)
                if "attachment" in response:
                    info = response["attachment"]
                    name = attachment_name(info["name"])
                    key, separator, filename = update["scopes"][0].partition("/attachments/")
                    if key not in ids or not separator or filename != name:
                        raise ValueError
                    versions = attachments.setdefault(key, {}).setdefault(name, [])
                    if info["version"] != len(versions) + 1 or not isinstance(info["sha256"], str):
                        raise ValueError
                    versions.append(info)
                else:
                    for change in response["changes"]:
                        key, separator, receipt = change["scope"].partition("/purchases/")
                        if not separator:
                            continue
                        purchase = change["after"]
                        if (key not in ids or purchase["challenge_id"] != key
                                or purchase["receipt_id"] != receipt or change["before"] != purchases.get(receipt)):
                            raise ValueError
                        integer(purchase["cost"], "confirmed hint cost")
                        purchases[receipt] = purchase
                for challenge_id in response["stale_challenges"]:
                    if challenge_id not in ids:
                        raise ValueError
                    work[challenge_id] = number
            if (work != event["work_revisions"] or purchases != event["hint_purchases"]
                    or attachments != event["attachments"]):
                raise ValueError
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, WorkspaceError):
        raise WorkspaceError("corrupt_data", "Invalid event record.") from None
    return event


def current(event):
    return event["current"] if event["schema_version"] != 1 else event["import"]


def upgrade_record(event):
    if event["schema_version"] != 1:
        return event
    return {
        **event, "schema_version": EVENT_SCHEMA, "current": proposal(event["import"]),
        "updates": [], "work_revisions": {}, "attachments": {}, "hint_purchases": {},
    }


def backup_legacy(root):
    marker = root / ".ctf"
    path = marker / "event.v1.backup.json"
    original = read_bytes(marker / "event.json")
    try:
        if read_bytes(path) != original:
            raise WorkspaceError("backup_conflict", "An existing schema backup differs from the event marker.")
    except FileNotFoundError:
        atomic_write(path, original)


def initialize(root, raw, *, platform=None, event_id=None, board_tracking=None):
    from . import providers

    extended = platform is not None or (
        isinstance(raw, dict) and isinstance(raw.get("challenges"), list)
        and not (1 <= len(raw["challenges"]) <= 100)
    )
    imported = proposal(raw, extended=extended)
    marker = root / ".ctf"
    marker_file = marker / "event.json"
    if marker_file.exists() or marker_file.is_symlink():
        load_event(root)
    ensure_directory(marker, create=True)
    sync_directory(root)
    with writer_lock(marker):
        if marker_file.exists() or marker_file.is_symlink():
            event = load_event(root)
            if (proposal(event["import"], extended=event["schema_version"] in (LINKED_SCHEMA, PLATFORM_SCHEMA)) != imported
                    or event.get("platform") != platform):
                raise WorkspaceError("event_exists", "This workspace has a different import. Use update to extend it.")
        else:
            event = {
                "schema_version": 1, "event_id": event_id or str(uuid4()), "revision": 1,
                "created_at": utc_now(), "import": imported,
            }
            if platform is not None:
                target_schema = PLATFORM_SCHEMA if providers.needs_schema_4(platform) else LINKED_SCHEMA
                event.update(schema_version=target_schema, platform=platform, current=imported,
                             updates=[], work_revisions={}, attachments={}, hint_purchases={})
            elif not (1 <= len(imported["challenges"]) <= 100):
                event.update(schema_version=LINKED_SCHEMA, current=imported,
                             updates=[], work_revisions={}, attachments={}, hint_purchases={})
            else:
                event = upgrade_record(event)
            if board_tracking is not None:
                event["board_tracking"] = board_tracking
            write_record(marker_file, event)
    return {
        "event_id": event["event_id"], "revision": event["revision"], "name": imported["name"],
        "challenge_ids": [entry["id"] for entry in imported["challenges"]],
    }


def find_challenge(event, challenge_id):
    for entry in current(event)["challenges"]:
        if entry["id"] == challenge_id:
            return entry
    raise WorkspaceError("unknown_challenge", "Challenge ID is absent from this event.")


def resolve_challenge(event, selector):
    challenges = current(event)["challenges"]
    for entry in challenges:
        if entry["id"] == selector:
            return entry["id"]
    platform_matches = [entry["id"] for entry in challenges if entry.get("platform_id") == selector]
    if platform_matches:
        return platform_matches[0]
    key = selector.strip().casefold()
    matches = [
        entry["id"] for entry in challenges
        if any(name.strip().casefold() == key for name in (entry["title"], *entry.get("aliases", ())))
    ]
    if len(matches) > 1:
        raise WorkspaceError("ambiguous_challenge", "Multiple challenges match. Use an explicit challenge ID.")
    if not matches:
        raise WorkspaceError("unknown_challenge", "Challenge is absent from this event.")
    return matches[0]


def rules_for(event, challenge):
    inherited = {key: rule_status(value) for key, value in current(event)["rules"].items()}
    scoped = {key: rule_status(value) for key, value in challenge.get("rules", {}).items()}
    for key, status in scoped.items():
        parent = inherited.get(key)
        if parent == "prohibited" or (parent == "conditional" and status == "allowed"):
            continue
        inherited[key] = status
    return inherited


def work_revision(event, challenge_id):
    return event.get("work_revisions", {}).get(challenge_id, 1)
