"""Read-only diagnostics for registrations, inventory, and optional event markers."""

from .challenges import read_live
from .environment import stale_tools
from .events import current, load_event
from .finish_state import read_finish
from .installation import registration
from .paths import discover_event, inventory
from .storage import WorkspaceError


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
    event = None
    try:
        root = discover_event(explicit)
        data = load_event(root)
        state = read_finish(root, data)
        event = {"root": str(root), "revision": data["revision"], "challenges_checked": 0}
        for challenge in current(data)["challenges"]:
            try:
                read_live(root, data, challenge["id"], state)
                event["challenges_checked"] += 1
            except (WorkspaceError, OSError) as exc:
                code = exc.code if isinstance(exc, WorkspaceError) else "access_denied"
                warnings.append({"code": code, "message": (
                    f"Check {challenge['id']} against a matching backup. Adapter repair cannot restore event records."
                )})
    except WorkspaceError as exc:
        if explicit is not None or exc.code != "missing_context":
            warnings.append({"code": exc.code, "message": str(exc)})
    return {
        "adapters": adapters, "tools": tools, "stale_tools": stale, "event": event,
        "repair_command": "ctf-agent repair --apply",
    }, warnings
