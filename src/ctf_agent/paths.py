"""Workspace discovery and the per-user XDG profile."""

import hashlib
import os
import platform
from pathlib import Path

from .storage import WorkspaceError, ensure_directory, read_record


def profile_roots():
    home = Path.home()
    roots = {}
    for key, env, default in (
        ("config", "XDG_CONFIG_HOME", ".config"),
        ("data", "XDG_DATA_HOME", ".local/share"),
        ("state", "XDG_STATE_HOME", ".local/state"),
    ):
        override = Path(os.environ.get(env, ""))
        roots[key] = (override if override.is_absolute() else home / default) / "ctf-agent"
    return roots


def environment_id():
    try:
        machine = Path("/etc/machine-id").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        machine = platform.node()
    identity = [machine, platform.machine(), str(Path("/").stat().st_dev)]
    # Linux keeps the initial mount namespace ID stable; isolated namespaces differ.
    try:
        identity.append(os.readlink("/proc/self/ns/mnt"))
    except OSError:
        pass
    return hashlib.sha256(":".join(identity).encode()).hexdigest()[:24]


def inventory():
    path = profile_roots()["state"] / "tools.json"
    try:
        ensure_directory(path.parent)
        record = read_record(path, 1)
    except FileNotFoundError:
        return None, [{"code": "inventory_missing", "message": "The profile has no tool inventory."}]
    except (WorkspaceError, OSError) as exc:
        code = exc.code if isinstance(exc, WorkspaceError) else "access_denied"
        return None, [{"code": code, "message": "The tool inventory could not be read."}]
    tools = record.get("tools")
    if "environments" in record:
        environments = record["environments"]
        current = environments.get(environment_id()) if isinstance(environments, dict) else None
        if current is None and isinstance(environments, dict):
            return None, [{"code": "inventory_missing", "message": "This environment has no tool inventory."}]
        tools = current.get("tools") if isinstance(current, dict) else None
    if not isinstance(tools, list) or any(
        not isinstance(entry, dict)
        or not isinstance(entry.get("tool_id"), str)
        or entry.get("status") not in ("available", "unavailable", "inaccessible")
        for entry in tools
    ):
        return None, [{"code": "corrupt_data", "message": "Invalid tool inventory."}]
    return [{"tool_id": entry["tool_id"], "status": entry["status"]} for entry in tools], []


def discover_event(explicit):
    start = explicit.resolve() if explicit is not None else Path.cwd()
    candidates = (start,) if explicit is not None else (start, *start.parents)
    for root in candidates:
        marker_dir = root / ".ctf"
        try:
            ensure_directory(marker_dir)
            (marker_dir / "event.json").lstat()
        except FileNotFoundError:
            continue
        return root
    raise WorkspaceError("missing_context", "No event marker found. Use init or pass an event root.")


def reminder_preferences():
    from .models import event_patch, fields

    directory = profile_roots()["config"]
    try:
        ensure_directory(directory)
        settings = read_record(directory / "preferences.json", 1)
    except FileNotFoundError:
        return None
    fields(settings, ("schema_version", "reminder_minutes"))
    event_patch({"reminder_minutes": settings["reminder_minutes"]})
    return settings
