"""Local tool inventory with explicit, scoped Arch package transactions."""

import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .installation import directories
from .paths import environment_id, inventory, profile_roots
from .storage import WorkspaceError, read_record, write_record, writer_lock

TOOLS = {
    "python": ("python3", None, ("--version",)),
    "git": ("git", "git", ("--version",)),
    "jq": ("jq", "jq", ("--version",)),
    "pdfinfo": ("pdfinfo", "poppler", ("-v",)),
    "tesseract": ("tesseract", "tesseract", ("--version",)),
    "ffprobe": ("ffprobe", "ffmpeg", ("-version",)),
}
PACMAN = Path("/usr/bin/pacman")
SUDO = Path("/usr/bin/sudo")
MAX_AGE = 86400


def system():
    release = platform.freedesktop_os_release() if Path("/etc/os-release").exists() else {}
    arch = release.get("ID") == "arch" or "arch" in release.get("ID_LIKE", "").split()
    return {
        "os": release.get("PRETTY_NAME", platform.system()),
        "architecture": platform.machine(),
        "cpu_count": os.cpu_count(),
        "package_manager": "pacman" if arch and trusted(PACMAN) else None,
    }


def trusted(path):
    try:
        path = path.resolve(strict=True)
        info = path.stat()
        return (
            path.parent == Path("/usr/bin") and path.is_file()
            and info.st_uid == 0 and not (info.st_mode & 0o022)
            and os.access(path, os.X_OK)
        )
    except (OSError, RuntimeError):
        return False


def safe_path():
    # A relative PATH entry can resolve to an executable in an event folder.
    return os.pathsep.join(entry for entry in os.get_exec_path() if Path(entry).is_absolute())


def executable_signature(path):
    try:
        info = Path(path).stat()
    except OSError:
        return None
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def probe(command):
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, errors="replace", timeout=2,
            cwd="/", env={"PATH": "/usr/bin", "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (result.stdout or result.stderr).splitlines()
    return lines[0][:200] if result.returncode == 0 and lines else None


def inspect_tool(tool, previous, refresh):
    executable, package, version_args = TOOLS[tool]
    found = shutil.which(executable, path=safe_path())
    if found:
        status = "available"
    elif any(os.path.lexists(Path(root) / executable) for root in safe_path().split(os.pathsep) if root):
        status = "inaccessible"
    else:
        status = "unavailable"
    now = int(time.time())
    signature = executable_signature(found) if found else None
    if (
        previous and not refresh and previous.get("executable") == found
        and previous.get("status") == status and previous.get("signature") == signature
        and recent(previous, now)
    ):
        return previous
    version = probe([str(Path(found).resolve()), *version_args]) if found and trusted(Path(found)) else None
    installed_package = probe([str(PACMAN), "-Q", "--", package]) if package and trusted(PACMAN) else None
    return {
        "tool_id": tool, "status": status, "executable": found,
        "version": version, "package": package, "installed_package": installed_package,
        "verified_at": now, "signature": signature,
    }


def recent(entry, now):
    verified = entry.get("verified_at")
    return type(verified) is int and 0 <= now - verified < MAX_AGE


def stored(path):
    try:
        directories(path.parent)
        record = read_record(path, 1)
    except FileNotFoundError:
        return {"schema_version": 1, "tools": [], "environments": {}}
    environments = record.get("environments", {})
    tools = record.get("tools")
    if not isinstance(environments, dict) or not isinstance(tools, list) or any(
        not isinstance(entry, dict) or not isinstance(entry.get("tool_id"), str) for entry in tools
    ):
        raise WorkspaceError("corrupt_data", "Invalid tool inventory.")
    return record


def current_entries(record, key):
    if "environments" not in record:
        return record["tools"]
    environments = record["environments"]
    entry = environments.get(key, {})
    tools = entry.get("tools") if isinstance(entry, dict) else None
    if not isinstance(tools, list) or any(
        not isinstance(tool, dict) or not isinstance(tool.get("tool_id"), str) for tool in tools
    ):
        if entry == {}:
            return []
        raise WorkspaceError("corrupt_data", "Invalid environment inventory.")
    return tools


def install_packages(packages):
    if not trusted(SUDO) or not sys.stdin.isatty() or not sys.stderr.isatty():
        raise WorkspaceError("terminal_required", "Run the selected package transaction in an interactive terminal.")
    return subprocess.run(
        [str(SUDO), str(PACMAN), "-S", "--needed", "--", *packages],
        stdout=sys.stderr, check=False, cwd="/",
    ).returncode


def setup(args):
    path = profile_roots()["state"] / "tools.json"
    selected = set(args.install or ()) | set(args.decline or ())
    if set(args.install or ()).intersection(args.decline or ()):
        raise WorkspaceError("invalid_arguments", "Select either install or decline for each tool.")
    targets = sorted(set(args.tool or ()) | selected or TOOLS.keys())
    key = environment_id()
    host = system()

    def perform():
        record = stored(path)
        previous = {entry["tool_id"]: entry for entry in current_entries(record, key)}
        saved = record.get("environments", {}).get(key, {})
        decisions = saved.get("decisions", {})
        if not isinstance(decisions, dict):
            raise WorkspaceError("corrupt_data", "Invalid saved package decisions.")
        entries = {tool: inspect_tool(tool, previous.get(tool), args.refresh) for tool in targets}
        plans = []
        for tool in sorted(selected):
            package = TOOLS[tool][1]
            decision = "install" if tool in (args.install or ()) else "decline"
            if decision == "install" and not package:
                raise WorkspaceError("invalid_arguments", "This tool has no managed package.")
            plans.append({"tool": tool, "package": package, "decision": decision})
        packages = sorted({
            item["package"] for item in plans
            if item["decision"] == "install" and entries[item["tool"]]["status"] != "available"
        })
        supported = host["package_manager"] == "pacman"
        command = [str(SUDO), str(PACMAN), "-S", "--needed", "--", *packages] if packages and supported else None
        warnings = []
        transaction = None
        if packages and not supported:
            warnings.append({"code": "package_manager_unavailable", "message": "Install missing tools with your system package manager, then refresh setup."})
        elif packages and args.apply:
            transaction = install_packages(packages)
            for tool in args.install:
                entries[tool] = inspect_tool(tool, None, True)
            if transaction or any(entries[tool]["status"] != "available" for tool in args.install):
                warnings.append({"code": "package_verification_failed", "message": "One or more selected tools could not be verified."})
        if args.apply:
            environments = record.setdefault("environments", {})
            environment = environments.setdefault(key, {})
            for item in plans:
                tool = item["tool"]
                decisions[tool] = {
                    **item, "status": entries[tool]["status"], "returncode": transaction,
                }
            combined = list((previous | entries).values())
            environment.update({"tools": combined, "system": host, "decisions": decisions})
            record["tools"] = combined  # Keep the flat inventory readable by older helpers.
            write_record(path, record)
        return {
            "environment_id": key, "system": host, "tools": list(entries.values()),
            "plan": plans, "package_command": command,
            "suggestions": [
                {"tool": tool, "package": TOOLS[tool][1], "requires_admin": True}
                for tool, entry in entries.items()
                if TOOLS[tool][1] and entry["status"] == "unavailable"
                and supported
            ],
            "package_source": "Configured pacman repositories" if command else None,
            "applied": args.apply, "package_returncode": transaction,
        }, warnings

    if not args.apply:
        return perform()
    directories(path.parent, create=True)
    with writer_lock(path.parent):
        return perform()


def stale_tools():
    path = profile_roots()["state"] / "tools.json"
    _, warnings = inventory()
    if warnings:
        return []
    return [
        entry["tool_id"] for entry in current_entries(stored(path), environment_id())
        if not recent(entry, int(time.time()))
    ]
