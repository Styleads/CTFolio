"""Optional CTFd event linking, reconciliation, and foreground monitoring."""

import os
import random
import re
import stat
import time
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import attachments, ctfd, events, updates
from .finish_state import require_live
from .models import challenge_spec, proposal, rule_status, utc_now
from .paths import profile_roots
from .storage import (
    WorkspaceError, atomic_write, ensure_directory, read_bytes, read_record, regular_fd,
    write_record, writer_lock,
)

BOARD_TTL = 60
DETAIL_TTL = 300
FILE_BUDGET = 256 << 20


def warning(code, message):
    return {"code": code, "message": message}


def permission(state, challenge=None):
    rule = rule_status(state["rules"].get("platform_access"))
    scoped = rule_status((challenge or {}).get("rules", {}).get("platform_access", "allowed"))
    if rule != "allowed" or scoped != "allowed":
        raise WorkspaceError("platform_access", "Record organizer permission for platform access before syncing.")
    now = datetime.fromisoformat(utc_now())
    if state.get("starts_at") and now < datetime.fromisoformat(state["starts_at"]):
        raise WorkspaceError("event_not_started", "The event has not started.")
    if state.get("ends_at") and now >= datetime.fromisoformat(state["ends_at"]):
        raise WorkspaceError("event_closed", "The event has ended.")


def token_at(path):
    try:
        path = path.expanduser().absolute()
        with os.fdopen(regular_fd(path, os.O_RDONLY), "rb") as stream:
            info = os.fstat(stream.fileno())
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise ValueError
            token = stream.read(1025).decode("ascii").strip()
            if not re.fullmatch(r"[!-~]{1,1024}", token):
                raise ValueError
            return token
    except (OSError, ValueError, WorkspaceError):
        raise WorkspaceError("platform_credentials", "Use a private, owner-only regular file containing the player token.") from None


def config_path(event):
    return profile_roots()["config"] / "connections" / (event["platform"]["id"] + ".json")


def config_for(root, event, options=None):
    path = config_path(event)
    if options is not None:
        record = {"schema_version": 1, "root": str(root), "event_id": event["event_id"],
                  "url": event["platform"]["url"], **options}
        path.parent.parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        ensure_directory(path.parent.parent, create=True)
        ensure_directory(path.parent, create=True)
        write_record(path, record)
        return record
    try:
        ensure_directory(path.parent.parent)
        ensure_directory(path.parent)
        record = read_record(path, 1)
    except FileNotFoundError:
        raise WorkspaceError("platform_disconnected", "Enable this connection locally with sync --connect.") from None
    if (record.get("root") != str(root) or record.get("event_id") != event["event_id"]
            or record.get("url") != event["platform"]["url"]):
        raise WorkspaceError("platform_disconnected", "This workspace has no matching local connection authorization.")
    return record


def make_client(url, options):
    token = token_at(Path(options["token_file"])) if options["token_file"] else None
    return ctfd.Client(url, token, tuple(ctfd.origin(value) for value in options["storage_origins"]))


def settings(args):
    return {"token_file": str(args.token_file.expanduser().absolute()) if args.token_file else None,
            "no_files": args.no_files, "storage_origins": [ctfd.base_url(host) for host in args.storage_origin]}


def stable_id(category, used):
    prefix = re.sub(r"[^A-Z0-9]", "", (category or "CTFD").upper())[:20]
    if not prefix or prefix[0] not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        prefix = "CTFD"
    number = 1
    while f"{prefix}-{number:03}" in used:
        number += 1
    return f"{prefix}-{number:03}"


def new_platform(url):
    return {"id": str(uuid4()), "url": url, "observed": {}, "unavailable": []}


def plan_board(event, board):
    platform = event["platform"]
    observed = platform["observed"]
    used = {item["id"] for item in events.current(event)["challenges"]}
    aliases = {alias for item in events.current(event)["challenges"]
               for alias in [item.get("platform_id"), item["title"], *item.get("aliases", [])]}
    used.update(aliases)
    previous = set(platform["unavailable"])
    if board:
        unavailable = {key for key in observed if board.get(key) is None}
        platform["unavailable"] = sorted(unavailable)
    else:
        unavailable = previous
    changes = []
    conflicts = []
    for key, values in sorted(board.items(), key=lambda pair: int(pair[0][5:])):
        if values is None:
            continue
        current = events.current(event)["challenges"]
        local = next((item for item in current if item.get("platform_id") == key), None)
        if local is None:
            candidates = [item["id"] for item in current if item.get("platform_id") == key[5:]
                          or (not item.get("platform_id") and item["title"] == values["title"]
                              and item["category"] == values["category"])]
            if candidates:
                conflicts.append({"remote": key, "candidates": candidates})
                continue
            identifier = stable_id(values["category"], used)
            used.add(identifier)
            changes.append({"kind": "add_challenge", "challenge": challenge_spec(
                {"id": identifier, "platform_id": key, **values})})
            observed[key] = dict(values)
        else:
            plan_fields(event, local, values, changes, conflicts)
    warnings = [warning("empty_board", "CTFd returned an empty board. Existing challenge availability was preserved.")] if not board and observed else []
    return changes, conflicts, warnings, sorted(unavailable - previous), sorted(previous - unavailable)


def plan_fields(event, local, remote, changes, conflicts, resolution=None):
    key = local["platform_id"]
    baseline = event["platform"]["observed"].setdefault(key, {})
    patch = {}
    for field, value in remote.items():
        existing = local.get(field)
        last = baseline.get(field)
        if existing == value:
            baseline[field] = value
        elif existing == last or resolution == "use-remote":
            patch[field] = value
            baseline[field] = value
        elif resolution == "keep-local":
            baseline[field] = value
        elif value != last:
            conflicts.append({"challenge_id": local["id"], "field": field})
    if patch:
        changes.append({"kind": "challenge", "challenge_id": local["id"], "set": patch})


def init(root, raw, args):
    url = ctfd.base_url(args.ctfd)
    if (root / ".ctf" / "event.json").exists():
        raise WorkspaceError("event_exists", "Use sync --connect for an existing workspace.")
    state = proposal(raw, extended=True)
    # An empty board before start can be imported when the organizer permits access.
    permission({k: v for k, v in state.items() if k != "starts_at"})
    options = settings(args)
    board = make_client(url, options).board()
    event = {"event_id": str(uuid4()), "platform": new_platform(url), "schema_version": 3, "current": state}
    changes, conflicts, warnings, _, _ = plan_board(event, board)
    for start in range(0, len(changes), 50):
        updates.apply_changes(event, {"changes": changes[start:start + 50], "supersedes": None})
    ctfd.validate_platform(event["platform"], state)
    config_for(root, event, options)
    try:
        result = events.initialize(root, state, platform=event["platform"], event_id=event["event_id"])
    except (OSError, WorkspaceError):
        config_path(event).unlink(missing_ok=True)
        raise
    result.update(locked=sum(item is None for item in board.values()), conflicts=conflicts, linked=True)
    return result, warnings


def cache(root, event):
    default = {"schema_version": 1, "connection": event["platform"]["id"], "board": 0,
               "details": {}, "retry": 0}
    try:
        value = read_record(root / ".ctf" / "ctfd-cache.json", 1)
        if (value.get("connection") == default["connection"]
                and type(value.get("board")) in (int, float) and type(value.get("retry")) in (int, float)
                and isinstance(value.get("details"), dict)
                and all(type(stamp) in (int, float) for stamp in value["details"].values())):
            return value
    except (FileNotFoundError, WorkspaceError):
        pass
    return default


def status(root, event):
    platform = event.get("platform")
    if not platform:
        return {"linked": False}
    try:
        config_for(root, event)
        authorized = True
    except (WorkspaceError, OSError):
        authorized = False
    saved = cache(root, event)
    return {"linked": True, "authorized": authorized, "url": platform["url"],
            "last_success": saved["board"] or None, "unavailable": platform["unavailable"]}


def save(root, original, event, changes, apply, *, options=None):
    if not changes and original.get("platform") == event.get("platform"):
        if apply and options is not None:
            config_for(root, event, options)
        return []
    differences = []
    for start in range(0, len(changes) or 1, 50):
        group = changes[start:start + 50]
        batch, stale = updates.apply_changes(event, {"changes": group, "supersedes": None})
        differences.extend(batch)
        request_id = str(uuid4())
        label = "CTFd participant API refresh"
        response = {"event_id": event["event_id"], "revision": event["revision"] + 1, "changes": batch,
                    "stale_challenges": stale, "applied": apply}
        receipt = {"revision": response["revision"], "request_id": request_id,
                   "request_digest": updates.digest([request_id, group]), "source": {"label": "CTFd", "text": label,
                   "message_id": request_id}, "source_digest": updates.source_fingerprint(label),
                   "change_digest": updates.digest([group, None]), "change_scope": updates.change_scope(group),
                   "at": utc_now(), "scopes": [item["scope"] for item in batch], "response": response}
        updates.commit(root, original, event, receipt, False)
    ctfd.validate_platform(event["platform"], events.current(event))
    if apply:
        if original["schema_version"] < 3 and event["schema_version"] == 3:
            marker = root / ".ctf"
            backup = marker / f'event.v{original["schema_version"]}.backup.json'
            try:
                atomic_write(backup, read_bytes(marker / "event.json"), exclusive=True)
            except FileExistsError:
                if read_bytes(backup) != read_bytes(marker / "event.json"):
                    raise WorkspaceError("backup_conflict", "Existing backup differs from the event marker.") from None
        if options is not None:
            config_for(root, event, options)
        write_record(root / ".ctf" / "event.json", event)
    return differences


def connect(root, args):
    original = events.load_event(root)
    require_live(root, original)
    permission(events.current(original))
    url = ctfd.base_url(args.connect)
    if original.get("platform", {}).get("url", url) != url:
        raise WorkspaceError("platform_conflict", "Use a separate workspace for a different CTFd board.")
    options = settings(args)
    board = make_client(url, options).board()
    with writer_lock(root / ".ctf") if args.apply else nullcontext():
        latest = events.load_event(root)
        updates.check_revision(latest, original["revision"])
        if latest["event_id"] != original["event_id"] or latest.get("platform") != original.get("platform"):
            raise WorkspaceError("stale_revision", "The connection changed during linking.")
        require_live(root, latest)
        permission(events.current(latest))
        event = deepcopy(events.upgrade_record(latest))
        event["schema_version"] = 3
        if "platform" not in event:
            event["platform"] = new_platform(url)
        elif not status(root, latest)["authorized"]:
            # A copied workspace must never replace the original workspace's grant.
            event["platform"]["id"] = str(uuid4())
        mapping_changes = []
        for mapping in args.map:
            remote, separator, selector = mapping.partition("=")
            if not separator or remote not in board or board[remote] is None:
                raise WorkspaceError("invalid_input", "Map an available remote ID using ctfd:42=LOCAL-ID.")
            local = events.find_challenge(event, events.resolve_challenge(event, selector))
            prior = local.get("platform_id")
            if (prior and prior not in (remote, remote[5:])
                    or any(item is not local and item.get("platform_id") == remote
                           for item in events.current(event)["challenges"])):
                raise WorkspaceError("platform_conflict", "The requested identity mapping conflicts with an existing mapping.")
            if prior == remote:
                continue
            key = local["id"]
            mapping_changes.append({"kind": "challenge", "challenge_id": key, "set": {"platform_id": remote}})
        if mapping_changes:
            # Commit mappings and the new link together. Reconciliation starts on the same snapshot.
            preview = deepcopy(event)
            updates.apply_changes(preview, {"changes": mapping_changes, "supersedes": None})
        else:
            preview = event
        changes, conflicts, warnings, _, _ = plan_board(preview, board)
        event["platform"] = preview["platform"]
        if mapping_changes:
            # Combine patches on the same challenge to keep scopes unique.
            for change in mapping_changes:
                patch = next((item for item in changes if item.get("challenge_id") == change["challenge_id"]), None)
                if patch:
                    patch["set"].update(change["set"])
                else:
                    changes.append(change)
        differences = save(root, latest, event, changes, args.apply, options=options)
    return {"changes": [item["scope"] for item in differences], "conflicts": conflicts, "applied": args.apply}, warnings


def disconnect(root, apply):
    events.load_event(root)
    with writer_lock(root / ".ctf") if apply else nullcontext():
        event = events.load_event(root)
        if apply and event.get("platform") and status(root, event)["authorized"]:
            config_path(event).unlink()
    return {"disconnected": apply}, []


def refresh(root, *, selector=None, apply=False, automatic=False, no_files=False, resolution=None,
            budget=None):
    if budget is None:
        budget = [FILE_BUDGET]
    original = events.load_event(root)
    if not original.get("platform"):
        if automatic:
            return {}, []
        raise WorkspaceError("platform_disconnected", "Link this workspace with sync --connect.")
    if automatic and not status(root, original)["authorized"]:
        return {}, []
    require_live(root, original)
    permission(events.current(original))
    configuration = config_for(root, original)
    cached = cache(root, original)
    now = time.time()
    if cached["retry"] > now:
        raise ctfd.RateLimited(cached["retry"] - now)
    selected = None
    if selector is not None:
        selected = events.find_challenge(original, events.resolve_challenge(original, selector))
        permission(events.current(original), selected)
        key = selected.get("platform_id")
        if key not in original["platform"]["observed"]:
            return {"linked_challenge": False}, []
        if key in original["platform"]["unavailable"]:
            raise WorkspaceError("platform_access", "This challenge was unavailable on the latest board.")
        detail_stamp = cached["details"].get(key, 0)
        if automatic and 0 <= now - detail_stamp < DETAIL_TTL:
            return {"cached": True}, []
    elif automatic and 0 <= now - cached["board"] < BOARD_TTL:
        return {"cached": True}, []
    # Preview operations avoid creating locks or cache files.
    with writer_lock(root / ".ctf", wait=False, name="ctfd-refresh.lock") if apply else nullcontext():
        current = events.load_event(root)

        def guard(event):
            if (event.get("platform", {}).get("id") != original["platform"]["id"]
                    or config_for(root, event) != configuration):
                raise WorkspaceError("platform_disconnected", "The local connection changed during refresh.")
            require_live(root, event)
            challenge = events.find_challenge(event, selected["id"]) if selected else None
            permission(events.current(event), challenge)
            if challenge and (challenge.get("platform_id") != key or key in event["platform"]["unavailable"]):
                raise WorkspaceError("platform_access", "This challenge is unavailable.")

        guard(current)
        client = make_client(current["platform"]["url"], configuration)
        cached = cache(root, current)
        now = time.time()
        if cached["retry"] > now:
            raise ctfd.RateLimited(cached["retry"] - now)
        stamp = cached["details"].get(key, 0) if selected else cached["board"]
        if automatic and 0 <= now - stamp < (DETAIL_TTL if selected else BOARD_TTL):
            return {"cached": True}, []
        try:
            if selected:
                fields, references, notices = client.detail(key)
                if resolution:
                    values = client.board().get(key)
                    if values is None:
                        raise WorkspaceError("platform_access", "This challenge is unavailable on the board.")
                    fields = {**values, **fields}
            else:
                board = client.board()
        except ctfd.RateLimited as exc:
            if apply:
                cached["retry"] = time.time() + exc.retry_after
                write_record(root / ".ctf" / "ctfd-cache.json", cached)
            raise
        with writer_lock(root / ".ctf") if apply else nullcontext():
            latest = events.load_event(root)
            guard(latest)
            event = deepcopy(latest)
            added = unavailable = returned = []
            locked = None
            if selected:
                changes, conflicts = [], []
                warnings = [warning("platform_detail", notice) for notice in notices]
                local = events.find_challenge(event, selected["id"])
                plan_fields(event, local, fields, changes, conflicts, resolution)
            else:
                changes, conflicts, warnings, unavailable, returned = plan_board(event, board)
                added = [change["challenge"]["id"] for change in changes if change["kind"] == "add_challenge"]
                locked = sum(item is None for item in board.values())
            differences = save(root, latest, event, changes, apply)
        result = {"changes": [item["scope"] for item in differences], "added": added, "conflicts": conflicts, "unavailable": unavailable,
                  "returned": returned, "locked": locked, "applied": apply, "revision": event["revision"]}
        if not selected:
            result["visible"] = sorted(key for key, value in board.items() if value is not None)
            result["point_changes"] = [item for item in differences if item["scope"].endswith("/points")]
        if not apply:
            return result, warnings
        if selected:
            result["downloads"] = []
            if not no_files and not configuration["no_files"]:
                for name, reference in references.items():
                    if reference is None:
                        continue
                    try:
                        guard(events.load_event(root))
                        if not budget[0]:
                            raise WorkspaceError("platform_size", "The automatic file transfer budget was reached.")
                        limit = min(attachments.MAX_BYTES, budget[0])
                        try:
                            content = client.get(reference, limit, attachment=True)
                        except WorkspaceError as exc:
                            if exc.code in ("platform_size", "platform_unavailable"):
                                budget[0] -= limit
                            raise
                        budget[0] -= len(content)
                        latest = events.load_event(root)
                        registered = attachments.register(root, selected["id"], {
                            "request_id": str(uuid4()), "expected_revision": latest["revision"], "name": name,
                        }, apply=True, downloaded=content, guard=guard)
                        result["revision"] = registered["revision"]
                        result["downloads"].append({**registered["attachment"], "changed": registered["applied"],
                                                    "path": ".ctf/attachments/" + registered["attachment"]["sha256"]})
                    except ctfd.RateLimited as exc:
                        cached["retry"] = time.time() + exc.retry_after
                        warnings.append(warning(exc.code, str(exc)))
                        break
                    except WorkspaceError as exc:
                        warnings.append(warning(exc.code, str(exc)))
                        if exc.code in ("platform_disconnected", "event_finished", "event_closed",
                                        "platform_access", "stale_revision"):
                            break
            if not no_files and not warnings:
                cached["details"][key] = time.time()
        else:
            cached["board"] = time.time()
        write_record(root / ".ctf" / "ctfd-cache.json", cached)
        return result, warnings


def command(root, args):
    if args.status:
        return status(root, events.load_event(root)), []
    if args.disconnect:
        return disconnect(root, args.apply)
    if args.connect:
        return connect(root, args)
    if args.resolve and (not args.apply or not args.selector):
        raise WorkspaceError("invalid_arguments", "Resolve a conflict with a challenge ID and --apply.")
    if args.full:
        result, warnings = refresh(root, apply=args.apply)
        if not args.apply:
            warnings.append(warning("preview_board_only", "Full preview checks the board. Applying it opens visible challenges."))
            return result, warnings
        event = events.load_event(root)
        platform = event["platform"]
        visible = set(result["visible"])
        budget = [FILE_BUDGET]
        result["details"] = {}
        for local in events.current(event)["challenges"]:
            key = local.get("platform_id")
            if key not in visible or key not in platform["observed"]:
                continue
            try:
                detail, notices = refresh(root, selector=local["id"], apply=True, no_files=args.no_files, budget=budget)
                result["details"][local["id"]] = detail
                warnings.extend(notices)
                result["revision"] = detail["revision"]
                if any(item["code"] in ("rate_limited", "platform_access", "platform_disconnected") for item in notices):
                    break
            except WorkspaceError as exc:
                warnings.append(warning(exc.code, str(exc)))
                if exc.code in ("rate_limited", "event_finished", "event_closed", "platform_disconnected", "platform_access"):
                    break
        result["partial"] = bool(warnings)
        return result, warnings
    return refresh(root, selector=args.selector, apply=args.apply, no_files=args.no_files, resolution=args.resolve)


def automatic(root, selector=None):
    warnings = []
    try:
        result, notices = refresh(root, apply=True, automatic=True)
        warnings.extend(notices)
        for name in ("added", "unavailable", "returned", "changes", "conflicts"):
            if result.get(name):
                warnings.append(warning("ctfd_" + name, f"CTFd {name}: {', '.join(map(str, result[name][:10]))}"))
        if selector and events.load_event(root).get("platform"):
            try:
                detail, notices = refresh(root, selector=selector, apply=True, automatic=True)
            except WorkspaceError as exc:
                if exc.code != "unknown_challenge":
                    raise
                refresh(root, apply=True)
                detail, notices = refresh(root, selector=selector, apply=True, automatic=True)
            warnings.extend(notices)
            if detail.get("downloads"):
                count = sum(item["changed"] for item in detail["downloads"])
                if count:
                    warnings.append(warning("ctfd_downloads", f"Registered {count} CTFd attachment versions."))
    except OSError:
        warnings.append(warning("platform_storage", "CTFd refresh could not access local storage."))
    except WorkspaceError as exc:
        if exc.code not in ("event_finished", "event_closed", "event_not_started"):
            warnings.append(warning(exc.code, str(exc)))
    return warnings


def watch(root, interval, emit):
    if not 30 <= interval <= 3600:
        raise WorkspaceError("invalid_arguments", "Choose a watch interval between 30 and 3600 seconds.")
    event = events.load_event(root)
    with writer_lock(root / ".ctf", wait=False, name="ctfd-watch.lock"):
        if "platform" not in event:
            raise WorkspaceError("platform_disconnected", "Link this workspace with sync --connect.")
        config_for(root, event)
        emit({"status": "watching", "interval": interval}, [])
        failures = 0
        last_notice = None
        try:
            while True:
                delay = interval
                try:
                    data, notices = refresh(root, apply=True)
                    if data["conflicts"]:
                        notices.append(warning("platform_conflict", "Review unresolved CTFd changes with sync."))
                    if any(data[key] for key in ("changes", "returned", "unavailable")) or notices != (last_notice or []):
                        emit({key: value for key, value in data.items() if key != "visible"}, notices)
                    last_notice = notices
                    failures = 0
                except ctfd.RateLimited as exc:
                    delay = max(interval, exc.retry_after)
                    notice = [warning(exc.code, str(exc))]
                    if notice != last_notice:
                        emit({"status": "waiting"}, notice)
                    last_notice = notice
                except WorkspaceError as exc:
                    if exc.code in ("event_finished", "event_closed", "platform_disconnected"):
                        return {"status": "stopped", "reason": exc.code}, []
                    if exc.code not in ("platform_unavailable", "platform_response", "writer_busy", "event_not_started"):
                        raise
                    notice = [warning(exc.code, str(exc))]
                    if notice != last_notice:
                        emit({"status": "waiting"}, notice)
                    last_notice = notice
                    if exc.code in ("platform_unavailable", "platform_response"):
                        failures = min(5, failures + 1)
                        delay = max(interval, min(900, interval * 2**failures + random.uniform(0, 5)))
                deadline = time.monotonic() + delay
                while time.monotonic() < deadline:
                    time.sleep(min(2, max(0, deadline - time.monotonic())))
                    event = events.load_event(root)
                    try:
                        require_live(root, event)
                        permission({k: v for k, v in events.current(event).items() if k != "starts_at"})
                        config_for(root, event)
                    except WorkspaceError as exc:
                        return {"status": "stopped", "reason": exc.code}, []
        except KeyboardInterrupt:
            return {"status": "stopped", "reason": "interrupted"}, []
