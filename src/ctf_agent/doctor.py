"""Read-only diagnostics for registrations, inventory, and optional event markers."""

from .challenges import paths, read_live
from .environment import stale_tools
from .events import current, load_event
from .finish_state import read_finish
from .installation import registration
from .paths import discover_event, inventory, reminder_preferences
from .reports import audit, previous_report
from .storage import WorkspaceError, reader_lock


def diagnose(explicit):
    warnings = []
    try:
        adapters, adapter_warnings = registration("repair")
        warnings.extend(adapter_warnings)
    except WorkspaceError as exc:
        adapters = None
        warnings.append({"code": exc.code, "message": str(exc)})
    tools, inventory_warnings = inventory()
    warnings.extend(inventory_warnings)
    stale = stale_tools() if tools is not None else []
    try:
        reminder_preferences()
    except (WorkspaceError, OSError):
        warnings.append({"code": "preferences_unavailable", "message": "Check the profile reminder preferences."})
    event = None
    try:
        root = discover_event(explicit)
        with reader_lock(root / ".ctf"):
            event = inspect_event(root, warnings)
    except WorkspaceError as exc:
        if explicit is not None or exc.code != "missing_context":
            warnings.append({"code": exc.code, "message": str(exc)})
    return {
        "adapters": adapters, "tools": tools, "stale_tools": stale, "event": event,
        "repair_command": "ctf-agent repair --apply",
    }, warnings


def inspect_event(root, warnings):
    data = load_event(root)
    state = read_finish(root, data)
    upgrades = []

    def migration(path, backup):
        upgrades.append({"source": str(path.relative_to(root)), "from": 1, "to": 2,
                         "backup": str(path.with_name(backup).relative_to(root)),
                         "backup_bytes": path.stat().st_size})

    if data["schema_version"] == 1:
        migration(root / ".ctf" / "event.json", "event.v1.backup.json")
    checked = 0
    revisions = {}
    for challenge in current(data)["challenges"]:
        key = challenge["id"]
        try:
            record = read_live(root, data, key, state)
            revisions[key] = record["revision"]
            if record["schema_version"] == 1:
                migration(paths(root, key)[2], "flags.v1.backup.json")
            if "Missing or damaged registered original" in audit(root, data, challenge, record):
                warnings.append({"code": "damaged_attachment", "message": (
                    f"Restore the registered original for {key} from verified backup bytes."
                )})
            checked += 1
        except (WorkspaceError, OSError) as exc:
            code = exc.code if isinstance(exc, WorkspaceError) else "access_denied"
            warnings.append({"code": code, "message": (
                f"Check {key} against a matching backup. Adapter repair cannot restore event records."
            )})
    if state:
        prior = state["snapshots"][-1] if state["snapshots"] else None
        if (not prior or previous_report(root / "walkthrough.md") is None
                or prior["event_revision"] != data["revision"] or prior["challenge_revisions"] != revisions):
            warnings.append({"code": "finish_pending", "message": "Check original records, then rerun finish to rebuild the private report."})
    result = {"root": str(root), "revision": data["revision"], "challenges_checked": checked, "migrations": upgrades}
    if data.get("platform"):
        from .sync import status
        result["platform"] = status(root, data, details=True)
    return result
