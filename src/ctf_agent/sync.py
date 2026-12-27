"""Optional platform event linking, reconciliation, and foreground monitoring."""

import hashlib
import os
import random
import re
import stat
import time
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import attachments, board_history, events, providers, updates
from .finish_state import require_live
from .models import attachment_name, challenge_spec, proposal, rule_status, utc_now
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
    provider = providers.platform_provider(event)
    origin_value = providers.platform_origin(event)
    competition = providers.platform_competition(event)
    if options is not None:
        record = {"schema_version": 1, "root": str(root), "event_id": event["event_id"],
                  "provider": provider, "url": event["platform"]["url"], "origin": origin_value,
                  "competition": competition, **options}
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
    try:
        record_origin = record.get("origin") or providers.origin_key(record["url"])
    except (KeyError, ValueError, TypeError):
        raise WorkspaceError("platform_disconnected", "This workspace has no matching local connection authorization.") from None
    if (record.get("root") != str(root) or record.get("event_id") != event["event_id"]
            or record.get("url") != event["platform"]["url"]
            or record.get("provider", "ctfd") != provider
            or record_origin != origin_value
            or record.get("competition") != competition):
        raise WorkspaceError("platform_disconnected", "This workspace has no matching local connection authorization.")
    return record


def cache_path(root, event):
    return root / ".ctf" / f"{providers.platform_provider(event)}-cache.json"


def refresh_lock_name(event):
    return f"{providers.platform_provider(event)}-refresh.lock"


def watch_lock_name(event):
    return f"{providers.platform_provider(event)}-watch.lock"


def make_client(provider, url, options):
    token = token_at(Path(options["token_file"])) if options["token_file"] else None
    return providers.make_client(provider, url, token, tuple(providers.origin(value) for value in options["storage_origins"]))


def settings(args):
    return {"token_file": str(args.token_file.expanduser().absolute()) if args.token_file else None,
            "no_files": args.no_files, "storage_origins": [providers.base_url(host, label="storage") for host in args.storage_origin]}


def stable_id(category, used, default_prefix="CTFD"):
    prefix = re.sub(r"[^A-Z0-9]", "", (category or default_prefix).upper())[:20]
    if not prefix or prefix[0] not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        prefix = default_prefix
    number = 1
    while f"{prefix}-{number:03}" in used:
        number += 1
    return f"{prefix}-{number:03}"


def new_platform(url, *, provider="ctfd", competition=None):
    if provider == "ctfd" and competition is None:
        return {"id": str(uuid4()), "url": url, "observed": {}, "unavailable": []}
    return {
        "provider": provider,
        "id": str(uuid4()),
        "url": url,
        "origin": providers.origin_key(url),
        "competition": competition,
        "observed": {},
        "unavailable": [],
    }


def plan_board(event, board):
    platform = event["platform"]
    provider = providers.platform_provider(platform)
    label = providers.PROVIDER_LABELS[provider]
    default_prefix = "CTFD" if provider == "ctfd" else provider.upper()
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
    for key, values in sorted(board.items(), key=lambda pair: providers.remote_sort_key(pair[0])):
        if values is None:
            continue
        current = events.current(event)["challenges"]
        local = next((item for item in current if item.get("platform_id") == key), None)
        if local is None:
            bare_id = providers.native_id(key, provider)
            candidates = [item["id"] for item in current if item.get("platform_id") == bare_id
                          or (not item.get("platform_id") and item["title"] == values["title"]
                              and item["category"] == values["category"])]
            if candidates:
                conflicts.append({"remote": key, "candidates": candidates})
                continue
            identifier = stable_id(values["category"], used, default_prefix=default_prefix)
            used.add(identifier)
            changes.append({"kind": "add_challenge", "challenge": challenge_spec(
                {"id": identifier, "platform_id": key, **values})})
            observed[key] = dict(values)
        else:
            plan_fields(event, local, values, changes, conflicts)
    warnings = [warning("empty_board", f"{label} returned an empty board. Existing challenge availability was preserved.")] if not board and observed else []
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
    ctfd_url = getattr(args, "ctfd", None)
    if ctfd_url:
        provider = "ctfd"
        url = providers.base_url(ctfd_url, label="CTFd")
    else:
        provider = getattr(args, "provider", None)
        if provider not in providers.SUPPORTED_PROVIDERS:
            raise WorkspaceError("unsupported_provider", f"Unsupported platform provider: {provider!r}.")
        url = providers.base_url(getattr(args, "url", None), label=providers.PROVIDER_LABELS[provider])
    competition = providers.validate_competition(getattr(args, "competition", None))
    if (root / ".ctf" / "event.json").exists():
        raise WorkspaceError("event_exists", "Use sync --connect for an existing workspace.")
    state = proposal(raw, extended=True)
    # An empty board before start can be imported when the organizer permits access.
    permission({k: v for k, v in state.items() if k != "starts_at"})
    options = settings(args)
    client = make_client(provider, url, options)
    client_caps = getattr(client, "capabilities", providers.capabilities(provider))
    if not client_caps.get("board", True):
        raise WorkspaceError("unsupported_capability", f"{providers.PROVIDER_LABELS[provider]} does not support board discovery.")
    board = client.board()
    platform = new_platform(url, provider=provider, competition=competition)
    schema_version = 4 if providers.needs_schema_4(platform) else 3
    event = {"event_id": str(uuid4()), "platform": platform, "schema_version": schema_version, "current": state}
    changes, conflicts, warnings, _, _ = plan_board(event, board)
    for start in range(0, len(changes), 50):
        updates.apply_changes(event, {"changes": changes[start:start + 50], "supersedes": None})
    providers.validate_platform(event["platform"], state, schema_version=schema_version)
    board_history.observe({}, event, board, changes, baseline=True)
    cache(root, event)  # Reject newer cache formats before committing the link.
    config_for(root, event, options)
    try:
        result = events.initialize(root, state, platform=event["platform"], event_id=event["event_id"],
                                   board_tracking=event.get("board_tracking"))
    except (OSError, WorkspaceError):
        config_path(event).unlink(missing_ok=True)
        raise
    with writer_lock(root / ".ctf", name=refresh_lock_name(event)):
        saved = cache(root, event)
        if not saved["board"]:
            board_checked(root, saved, time.time(), event=event)
    result.update(locked=sum(item is None for item in board.values()), conflicts=conflicts, linked=True,
                  provider=provider, competition=competition)
    return result, warnings


def valid_validator(value):
    if not isinstance(value, dict):
        return False
    origin_value = value.get("origin")
    path_value = value.get("path")
    sha = value.get("sha256")
    size = value.get("size")
    etag = value.get("etag")
    last_modified = value.get("last_modified")
    try:
        if (not isinstance(origin_value, str) or providers.base_url(origin_value, label="storage") != origin_value
                or urlsplit(origin_value).path != ""):
            return False
    except WorkspaceError:
        return False
    if (not isinstance(path_value, str) or not path_value.startswith("/")
            or "?" in path_value or "#" in path_value or any(ord(char) < 32 for char in path_value)):
        return False
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return False
    if type(size) is not int or size < 0:
        return False
    if etag is not None and providers.clean_header(etag, 256) != etag:
        return False
    if last_modified is not None and providers.clean_header(last_modified, 128) != last_modified:
        return False
    return etag is not None or last_modified is not None


def clean_validators(raw, provider=None):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, entries in raw.items():
        if not isinstance(key, str) or not providers.valid_remote_id(key, provider=provider) or not isinstance(entries, dict):
            continue
        valid_entries = {}
        for name, item in entries.items():
            try:
                checked_name = attachment_name(name)
            except WorkspaceError:
                continue
            if checked_name == name and valid_validator(item):
                valid_entries[name] = {
                    "origin": item["origin"], "path": item["path"], "sha256": item["sha256"],
                    "size": item["size"], "etag": item.get("etag"), "last_modified": item.get("last_modified"),
                }
        if valid_entries:
            result[key] = valid_entries
    return result


def clean_pending_batch(raw, provider=None):
    if not isinstance(raw, list):
        return []
    seen = []
    for key in raw:
        if isinstance(key, str) and providers.valid_remote_id(key, provider=provider) and key not in seen:
            seen.append(key)
    return seen


def cache(root, event):
    provider = providers.platform_provider(event)
    default = {"schema_version": 2, "connection": event["platform"]["id"], "board": 0,
               "details": {}, "retry": 0, "checks": {}, "validators": {}, "pending_batch": []}
    try:
        value = read_record(cache_path(root, event), (1, 2))
        if (value.get("connection") == default["connection"]
                and type(value.get("board")) in (int, float) and type(value.get("retry")) in (int, float)
                and isinstance(value.get("details"), dict)
                and all(type(stamp) in (int, float) for stamp in value["details"].values())):
            checks = value.get("checks", {})
            if isinstance(checks, dict) and all(valid_check(item) for item in checks.values()):
                return {**value, "schema_version": 2, "checks": checks,
                        "validators": clean_validators(value.get("validators"), provider=provider),
                        "pending_batch": clean_pending_batch(value.get("pending_batch"), provider=provider)}
    except WorkspaceError as exc:
        if exc.code == "unsupported_schema":
            raise
    except OSError:
        pass
    return default


def is_opened(event, key):
    observed = event.get("platform", {}).get("observed", {}).get(key)
    return key in event.get("opened_details", ()) or (
        observed is not None and bool(observed.keys() & {"statement", "attachments"}))


def latest_attachment_version(event, challenge_id, name):
    versions = event.get("attachments", {}).get(challenge_id, {}).get(name, [])
    return versions[-1] if versions else None


def verify_local_attachment(root, event, challenge_id, name):
    latest = latest_attachment_version(event, challenge_id, name)
    if latest is None:
        return None
    sha256 = latest["sha256"]
    path = root / ".ctf" / "attachments" / sha256
    try:
        content = read_bytes(path)
    except FileNotFoundError:
        return None
    if len(content) != latest["size"] or hashlib.sha256(content).hexdigest() != sha256:
        raise WorkspaceError("corrupt_attachment", "A stored attachment copy does not match its digest.")
    return latest


def fetch_attachment(client, reference, limit, validator):
    if hasattr(client, "download"):
        return client.download(reference, limit, validator=validator)
    content = client.get(reference, limit, attachment=True)
    return {"status": "downloaded", "content": content, "bytes_read": len(content), "validator": None}


def local_original_present(root, info):
    return (root / ".ctf" / "attachments" / info["sha256"]).is_file()


def task_missing_files(root, event, cached, challenge, *, downloads_disabled):
    key = challenge.get("platform_id")
    check = cached["checks"].get(key, {})
    missing = set(check.get("missing", ()))
    if not downloads_disabled:
        for name in challenge.get("attachments", ()):
            info = latest_attachment_version(event, challenge["id"], name)
            if info is None or not local_original_present(root, info):
                missing.add(name)
    else:
        for name in challenge.get("attachments", ()):
            info = latest_attachment_version(event, challenge["id"], name)
            if info is not None and not local_original_present(root, info):
                missing.add(name)
    return sorted(missing)


def incomplete_reason(root, event, cached, challenge, *, scoped, downloads_disabled):
    key = challenge["platform_id"]
    check = cached["checks"].get(key, {})
    opened = is_opened(event, key)
    if check.get("outcome") not in (None, "ok"):
        return "failed_detail"
    if not downloads_disabled:
        if check.get("downloads") == "partial" or check.get("missing"):
            return "incomplete_downloads"
        if opened:
            for name in challenge.get("attachments", ()):
                info = latest_attachment_version(event, challenge["id"], name)
                if info is None or not local_original_present(root, info):
                    return "missing_files"
    if scoped and not opened:
        return "unopened"
    if not scoped and key in cached["pending_batch"]:
        return "pending_batch" if not opened else "incomplete_downloads"
    return None


def update_pending_batch(root, event, *, complete=(), pending=()):
    with writer_lock(root / ".ctf", name=refresh_lock_name(event)):
        saved = cache(root, event)
        items = [key for key in saved["pending_batch"] if key not in complete]
        for key in pending:
            if key not in items:
                items.append(key)
        if items != saved["pending_batch"]:
            saved["pending_batch"] = items
            save_cache(root, saved, event=event)
        return items


RECOVERY = {
    "platform_disconnected": "Reconnect this workspace with sync --connect.",
    "platform_credentials": "Check the private player token file.",
    "platform_access": "Review organizer permission, membership and the player token.",
    "platform_unavailable": "Check connectivity and retry the refresh.",
    "platform_response": "Check the event URL and retry the refresh.",
    "rate_limited": "Wait until the next permitted retry time.",
    "partial": "Refresh the selected challenge, or register missing files manually.",
    "disabled": "Review the active download preference or register files manually.",
}


def valid_check(item):
    return (isinstance(item, dict) and type(item.get("at")) in (int, float)
            and item.get("outcome") in ("ok", "failed", *RECOVERY)
            and item.get("downloads") in (None, "complete", "partial", "disabled")
            and isinstance(item.get("missing", []), list)
            and all(isinstance(name, str) for name in item.get("missing", [])))


def save_cache(root, saved, *, event=None):
    target = cache_path(root, event) if event is not None else root / ".ctf" / "ctfd-cache.json"
    write_record(target, saved)


def board_checked(root, saved, now, *, event=None):
    saved["board"] = now
    saved["checks"]["board"] = {"at": now, "outcome": "ok"}
    save_cache(root, saved, event=event)


def check_status(stamp, latest, ttl, now, action):
    stale = bool(stamp and not 0 <= now - stamp < ttl)
    outcome = latest.get("outcome")
    download_state = latest.get("downloads")
    return {"last_success": stamp or None, "last_attempt": latest.get("at"), "stale": stale,
            "outcome": outcome or ("ok" if stamp else "unchecked"),
            "downloads": download_state, "missing_files": latest.get("missing", []),
            "recovery": RECOVERY.get(outcome) or RECOVERY.get(download_state)
            or (action if stale or not stamp or outcome == "failed" else None)}


def status(root, event, *, details=False):
    platform = event.get("platform")
    if not platform:
        return {"linked": False}
    configuration = None
    authorization_issue = None
    try:
        configuration = config_for(root, event)
    except (WorkspaceError, OSError):
        authorization_issue = "platform_disconnected"
    if configuration and details:
        try:
            if configuration.get("token_file"):
                token_at(Path(configuration["token_file"]))
            permission({key: value for key, value in events.current(event).items()
                        if key not in ("starts_at", "ends_at")})
        except WorkspaceError as exc:
            authorization_issue = exc.code
    saved = cache(root, event)
    now = time.time()
    unread = board_history.unread(root, event)["changes"]
    provider = providers.platform_provider(platform)
    result = {"linked": True, "authorized": configuration is not None, "provider": provider,
              "url": platform["url"], "origin": providers.platform_origin(platform),
              "competition": providers.platform_competition(platform),
              "capabilities": providers.capabilities(provider),
              "last_success": saved["board"] or None, "unavailable": platform["unavailable"],
              "board": check_status(saved["board"], saved["checks"].get("board", {}), BOARD_TTL,
                                    now, "Refresh the board with sync --apply."),
              "retry_after": saved["retry"] if saved["retry"] > now else None,
              "authorization_issue": authorization_issue, "recovery": RECOVERY.get(authorization_issue),
              "unread_count": len(unread), "unread_preview": unread[:5]}
    if details:
        downloads_disabled = bool(configuration["no_files"]) if configuration else False
        result["downloads_disabled"] = configuration.get("no_files") if configuration else None
        result["details"] = {
            row["id"]: check_status(saved["details"].get(key), saved["checks"].get(key, {}),
                                    DETAIL_TTL, now, f"Refresh the selected challenge with sync {row['id']} --apply.")
            for row in events.current(event)["challenges"]
            if (key := row.get("platform_id")) in platform["observed"]
        }
        id_by_key = {row.get("platform_id"): row["id"] for row in events.current(event)["challenges"]
                     if row.get("platform_id") in platform["observed"]}
        incomplete_tasks = [
            row["id"] for row in events.current(event)["challenges"]
            if (key := row.get("platform_id")) in platform["observed"]
            and key not in platform["unavailable"]
            and incomplete_reason(root, event, saved, row, scoped=False,
                                  downloads_disabled=downloads_disabled) is not None
        ]
        result["incomplete_tasks"] = incomplete_tasks
        result["pending_batch"] = [id_by_key[key] for key in saved["pending_batch"] if key in id_by_key]
        if incomplete_tasks and not authorization_issue:
            result["retry_command"] = "ctf-agent sync --incomplete --apply"
    return result


def save(root, original, event, changes, apply, *, options=None, transitions=()):
    if not changes and all(original.get(field) == event.get(field)
                           for field in ("platform", "board_tracking", "opened_details", "schema_version")):
        if apply and options is not None:
            config_for(root, event, options)
        return []
    provider = providers.platform_provider(event["platform"])
    provider_label = providers.PROVIDER_LABELS[provider]
    source_label = "CTFd participant API refresh" if provider == "ctfd" else f"{provider_label} v2 API refresh"
    differences = []
    for start in range(0, len(changes) or 1, 50):
        group = changes[start:start + 50]
        batch, stale = updates.apply_changes(event, {"changes": group, "supersedes": None})
        differences.extend(batch)
        request_id = str(uuid4())
        response = {"event_id": event["event_id"], "revision": event["revision"] + 1, "changes": batch,
                    "stale_challenges": stale, "applied": apply}
        if start == 0 and transitions:
            response["board_changes"] = transitions
        receipt = {"revision": response["revision"], "request_id": request_id,
                   "request_digest": updates.digest([request_id, group]), "source": {"label": provider_label, "text": source_label,
                   "message_id": request_id}, "source_digest": updates.source_fingerprint(source_label),
                   "change_digest": updates.digest([group, None]), "change_scope": updates.change_scope(group),
                   "at": utc_now(), "scopes": [item["scope"] for item in batch], "response": response}
        updates.commit(root, original, event, receipt, False)
    providers.validate_platform(event["platform"], events.current(event), schema_version=event["schema_version"])
    if apply:
        if original["schema_version"] < event["schema_version"] and event["schema_version"] in (3, 4):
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
    lock_name = "ctfd-refresh.lock"
    if args.apply:
        original = events.load_event(root)
        provider = providers.platform_provider(original) if "platform" in original else (getattr(args, "provider", None) or "ctfd")
        lock_name = f"{provider}-refresh.lock"
    with writer_lock(root / ".ctf", wait=False, name=lock_name) if args.apply else nullcontext():
        return connect_board(root, args)


def connect_board(root, args):
    original = events.load_event(root)
    require_live(root, original)
    permission(events.current(original))
    provider = getattr(args, "provider", None) or "ctfd"
    if provider not in providers.SUPPORTED_PROVIDERS:
        raise WorkspaceError("unsupported_provider", f"Unsupported platform provider: {provider!r}.")
    competition = providers.validate_competition(getattr(args, "competition", None))
    url = providers.base_url(args.connect, label=providers.PROVIDER_LABELS[provider])
    if "platform" in original:
        if (providers.platform_provider(original) != provider
                or original["platform"]["url"] != url
                or providers.platform_origin(original) != providers.origin_key(url)
                or providers.platform_competition(original) != competition):
            raise WorkspaceError("platform_conflict", "Use a separate workspace for a different platform board or competition.")
    options = settings(args)
    client = make_client(provider, url, options)
    if not getattr(client, "capabilities", providers.capabilities(provider)).get("board", True):
        raise WorkspaceError("unsupported_capability", f"{providers.PROVIDER_LABELS[provider]} does not support board discovery.")
    board = client.board()
    with writer_lock(root / ".ctf") if args.apply else nullcontext():
        latest = events.load_event(root)
        updates.check_revision(latest, original["revision"])
        if latest["event_id"] != original["event_id"] or latest.get("platform") != original.get("platform"):
            raise WorkspaceError("stale_revision", "The connection changed during linking.")
        require_live(root, latest)
        permission(events.current(latest))
        event = deepcopy(events.upgrade_record(latest))
        if "platform" not in event:
            event["platform"] = new_platform(url, provider=provider, competition=competition)
        elif not status(root, latest)["authorized"]:
            # A copied workspace must never replace the original workspace's grant.
            event["platform"]["id"] = str(uuid4())
        event["schema_version"] = 4 if providers.needs_schema_4(event["platform"]) else 3
        mapping_changes = []
        for mapping in args.map:
            remote, separator, selector = mapping.rpartition("=")
            if not separator or remote not in board or board[remote] is None:
                raise WorkspaceError("invalid_input", f"Map an available remote ID using {provider}:<id>=LOCAL-ID.")
            local = events.find_challenge(event, events.resolve_challenge(event, selector))
            prior = local.get("platform_id")
            bare_id = providers.native_id(remote, provider)
            if (prior and prior not in (remote, bare_id)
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
        transitions = board_history.observe(latest, preview, board, changes, baseline="platform" not in latest)
        if "board_tracking" in preview:
            event["board_tracking"] = preview["board_tracking"]
        saved = cache(root, event)
        differences = save(root, latest, event, changes, args.apply, options=options, transitions=transitions)
    if args.apply:
        board_checked(root, saved, time.time(), event=event)
    return {"changes": [item["scope"] for item in differences], "conflicts": conflicts, "applied": args.apply,
            "provider": provider, "competition": competition}, warnings


def disconnect(root, apply):
    events.load_event(root)
    with writer_lock(root / ".ctf") if apply else nullcontext():
        event = events.load_event(root)
        if apply and event.get("platform") and status(root, event)["authorized"]:
            config_path(event).unlink()
    return {"disconnected": apply}, []


def refresh(root, *, selector=None, apply=False, automatic=False, no_files=False, resolution=None,
            budget=None, board_out=None):
    if budget is None:
        budget = [FILE_BUDGET]
    original = events.load_event(root)
    if not original.get("platform"):
        if automatic:
            return {}, []
        raise WorkspaceError("platform_disconnected", "Link this workspace with sync --connect.")
    if automatic:
        try:
            config_for(root, original)
        except (WorkspaceError, OSError):
            return {}, []
    require_live(root, original)
    permission(events.current(original))
    configuration = config_for(root, original)
    if selector is not None and not apply:
        return preview_selection(root, selectors=[selector], no_files=no_files)
    provider = providers.platform_provider(original)
    provider_label = providers.PROVIDER_LABELS[provider]
    cached = cache(root, original)
    now = time.time()
    if cached["retry"] > now:
        raise providers.RateLimited(cached["retry"] - now, f"{provider_label} requested a slower refresh rate.")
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
    with writer_lock(root / ".ctf", wait=False, name=refresh_lock_name(original)) if apply else nullcontext():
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
        cached = cache(root, current)
        now = time.time()
        if cached["retry"] > now:
            raise providers.RateLimited(cached["retry"] - now, f"{provider_label} requested a slower refresh rate.")
        stamp = cached["details"].get(key, 0) if selected else cached["board"]
        if automatic and 0 <= now - stamp < (DETAIL_TTL if selected else BOARD_TTL):
            return {"cached": True}, []
        check_key = key if selected else "board"
        client_caps = providers.capabilities(provider)
        try:
            client = make_client(provider, current["platform"]["url"], configuration)
            client_caps = getattr(client, "capabilities", client_caps)
            if selected:
                if not client_caps.get("detail", True):
                    raise WorkspaceError("unsupported_capability", f"{provider_label} does not support challenge detail reads.")
                fields, references, notices = client.detail(key)
                if resolution:
                    if not client_caps.get("board", True):
                        raise WorkspaceError("unsupported_capability", f"{provider_label} does not support board discovery.")
                    values = client.board().get(key)
                    if values is None:
                        raise WorkspaceError("platform_access", "This challenge is unavailable on the board.")
                    fields = {**values, **fields}
            else:
                if not client_caps.get("board", True):
                    raise WorkspaceError("unsupported_capability", f"{provider_label} does not support board discovery.")
                board = client.board()
        except WorkspaceError as exc:
            if apply:
                if isinstance(exc, providers.RateLimited):
                    cached["retry"] = time.time() + exc.retry_after
                last_download = cached["checks"].get(check_key, {})
                cached["checks"][check_key] = {
                    **last_download, "at": now, "outcome": exc.code if exc.code in RECOVERY else "failed",
                }
                save_cache(root, cached, event=current)
            raise
        with writer_lock(root / ".ctf") if apply else nullcontext():
            latest = events.load_event(root)
            guard(latest)
            event = deepcopy(latest)
            added = unavailable = returned = []
            locked = None
            transitions = []
            if selected:
                changes, conflicts = [], []
                warnings = [warning("platform_detail", notice) for notice in notices]
                local = events.find_challenge(event, selected["id"])
                plan_fields(event, local, fields, changes, conflicts, resolution)
                if resolution:
                    transitions = board_history.observe(latest, event, {key: values}, changes, partial=True)
                if not {"statement", "attachments"}.intersection(event["platform"]["observed"][key]):
                    event["opened_details"] = sorted(set(event.get("opened_details", ())) | {key})
            else:
                changes, conflicts, warnings, unavailable, returned = plan_board(event, board)
                added = [change["challenge"]["id"] for change in changes if change["kind"] == "add_challenge"]
                locked = sum(item is None for item in board.values())
                transitions = board_history.observe(latest, event, board, changes)
            differences = save(root, latest, event, changes, apply, transitions=transitions)
        result = {"changes": [item["scope"] for item in differences], "added": added, "conflicts": conflicts, "unavailable": unavailable,
                  "returned": returned, "locked": locked, "applied": apply, "revision": event["revision"]}
        if not selected or transitions:
            result["board_changes"] = transitions
        if not selected:
            result["visible"] = sorted(key for key, value in board.items() if value is not None)
            result["point_changes"] = [item for item in differences if item["scope"].endswith("/points")]
            if not apply and board_out is not None:
                board_out.update(board)
        if not apply:
            return result, warnings
        if selected:
            result["downloads"] = []
            bytes_transferred = 0
            disabled = no_files or configuration["no_files"]
            file_notices = any(notice not in providers.UNSUPPORTED_STATEMENTS for notice in notices)
            missing = set(references) | set(fields.get("attachments", ()))
            checked = {"at": now, "outcome": "ok", "missing": sorted(missing),
                       "downloads": "disabled" if disabled else "partial" if missing or file_notices else "complete"}
            cached["details"][key] = time.time()
            cached["checks"][key] = checked
            save_cache(root, cached, event=current)
            if not disabled and references and not client_caps.get("attachments", True):
                warnings.append(warning(
                    "unsupported_capability",
                    f"{provider_label} does not support automatic attachment downloads.",
                ))
            elif not disabled:
                task_validators = cached["validators"].setdefault(key, {})
                for name, reference in references.items():
                    if reference is None:
                        continue
                    try:
                        current_event = events.load_event(root)
                        guard(current_event)
                        verified = verify_local_attachment(root, current_event, selected["id"], name)
                        had_local = verified is not None
                        cached_validator = task_validators.get(name)
                        use_validator = (
                            cached_validator if (verified is not None and valid_validator(cached_validator)
                                                 and cached_validator["sha256"] == verified["sha256"])
                            else None
                        )
                        if budget[0] <= 0 and use_validator is None:
                            raise WorkspaceError("platform_size", "The automatic file transfer budget was reached.")
                        limit = min(attachments.MAX_BYTES, max(0, budget[0]))
                        try:
                            dl = fetch_attachment(client, reference, limit, use_validator)
                        except providers.DownloadError as exc:
                            budget[0] = max(0, budget[0] - exc.bytes_read)
                            bytes_transferred += exc.bytes_read
                            raise
                        except WorkspaceError as exc:
                            if exc.code in ("platform_size", "platform_unavailable"):
                                budget[0] = max(0, budget[0] - limit)
                            raise
                        budget[0] = max(0, budget[0] - dl["bytes_read"])
                        bytes_transferred += dl["bytes_read"]
                        if dl["status"] == "not_modified" and verified is not None:
                            new_meta = dl.get("validator")
                            if new_meta and (new_meta.get("etag") or new_meta.get("last_modified")):
                                updated_meta = {**new_meta, "sha256": verified["sha256"], "size": verified["size"]}
                                if valid_validator(updated_meta):
                                    task_validators[name] = updated_meta
                            missing.discard(name)
                            result["downloads"].append({
                                **verified, "changed": False, "reused": True,
                                "verification": "validated_not_modified",
                                "path": ".ctf/attachments/" + verified["sha256"],
                            })
                            continue
                        content = dl["content"]
                        latest = events.load_event(root)
                        registered = attachments.register(root, selected["id"], {
                            "request_id": str(uuid4()), "expected_revision": latest["revision"], "name": name,
                        }, apply=True, downloaded=content, guard=guard)
                        att = registered["attachment"]
                        new_meta = dl.get("validator")
                        if new_meta and (new_meta.get("etag") or new_meta.get("last_modified")):
                            updated_meta = {**new_meta, "sha256": att["sha256"], "size": att["size"]}
                            if valid_validator(updated_meta):
                                task_validators[name] = updated_meta
                            else:
                                task_validators.pop(name, None)
                        else:
                            task_validators.pop(name, None)
                        if registered["applied"]:
                            verification = "updated" if att["version"] > 1 else "downloaded"
                        elif not had_local:
                            verification = "recovered"
                        else:
                            verification = "downloaded_unchanged"
                            warnings.append(warning(
                                "verification_downloaded",
                                f"{name} required a download to verify it is unchanged.",
                            ))
                        missing.discard(name)
                        result["revision"] = registered["revision"]
                        result["downloads"].append({
                            **att, "changed": registered["applied"], "reused": not registered["applied"],
                            "verification": verification, "path": ".ctf/attachments/" + att["sha256"],
                        })
                    except providers.RateLimited as exc:
                        cached["retry"] = time.time() + exc.retry_after
                        warnings.append(warning(exc.code, str(exc)))
                        break
                    except WorkspaceError as exc:
                        warnings.append(warning(exc.code, str(exc)))
                        if exc.code in ("platform_disconnected", "event_finished", "event_closed",
                                        "platform_access", "stale_revision"):
                            break
                if not task_validators:
                    cached["validators"].pop(key, None)
            checked["missing"] = sorted(missing)
            if not disabled:
                checked["downloads"] = "partial" if missing or file_notices else "complete"
            if not file_notices and (configuration["no_files"] or (not disabled and not missing)):
                cached["pending_batch"] = [item for item in cached["pending_batch"] if item != key]
            result["missing_files"] = sorted(missing)
            result["bytes_transferred"] = bytes_transferred
            save_cache(root, cached, event=current)
        else:
            board_checked(root, cached, time.time(), event=current)
        return result, warnings


def select_targets(root, *, selectors=(), categories=(), incomplete=False, full=False, visible=None,
                   no_files=False, event_override=None):
    original = event_override if event_override is not None else events.load_event(root)
    if not original.get("platform"):
        raise WorkspaceError("platform_disconnected", "Link this workspace with sync --connect.")
    require_live(root, original)
    permission(events.current(original))
    configuration = config_for(root, original)
    cached = cache(root, original)
    state = events.current(original)
    challenges = state["challenges"]
    by_id = {item["id"]: item for item in challenges}
    downloads_disabled = bool(no_files or configuration["no_files"])
    observed = original["platform"]["observed"]
    unavailable = set(original["platform"]["unavailable"])

    ordered_ids = []
    seen = set()

    def add_id(cid):
        if cid not in seen:
            seen.add(cid)
            ordered_ids.append(cid)

    scoped = bool(selectors or categories)
    if full:
        for item in challenges:
            add_id(item["id"])
    elif scoped:
        for selector in selectors:
            add_id(events.resolve_challenge(original, selector))
        for raw_category in categories:
            needle = raw_category.strip().casefold()
            matches = [
                item["id"] for item in challenges
                if (item.get("category") or "").strip().casefold() == needle
            ]
            if not matches:
                raise WorkspaceError("unknown_category", f"No challenge matches category {raw_category!r}.")
            for cid in matches:
                add_id(cid)
    else:
        for item in challenges:
            key = item.get("platform_id")
            if key in observed and key not in unavailable:
                if incomplete_reason(root, original, cached, item, scoped=False,
                                     downloads_disabled=downloads_disabled) is not None:
                    add_id(item["id"])

    selected = []
    skipped = []
    for cid in ordered_ids:
        item = by_id[cid]
        key = item.get("platform_id")
        if key not in observed:
            skipped.append({"id": cid, "platform_id": key, "reason": "unlinked"})
            continue
        if key in unavailable or (visible is not None and key not in visible):
            skipped.append({"id": cid, "platform_id": key, "reason": "unavailable"})
            continue
        try:
            permission(state, item)
        except WorkspaceError:
            skipped.append({"id": cid, "platform_id": key, "reason": "platform_access"})
            continue
        reason = incomplete_reason(root, original, cached, item, scoped=scoped or full,
                                   downloads_disabled=downloads_disabled)
        if incomplete and reason is None:
            skipped.append({"id": cid, "platform_id": key, "reason": "complete"})
            continue
        selected.append((item, reason))
    return original, configuration, cached, selected, skipped


def preview_selection(root, *, selectors=(), categories=(), incomplete=False, full=False, no_files=False,
                      visible=None, event_override=None):
    event, configuration, cached, selected, skipped = select_targets(
        root, selectors=selectors, categories=categories, incomplete=incomplete, full=full,
        visible=visible, no_files=no_files, event_override=event_override,
    )
    downloads_disabled = bool(no_files or configuration["no_files"])
    now = time.time()
    tasks = []
    will_open = 0
    already_opened = 0
    known_file_count = 0
    tasks_with_unknown_file_count = 0
    unknown_sizes = 0
    files_requiring_download = []

    for item, reason in selected:
        key = item["platform_id"]
        cid = item["id"]
        opened = is_opened(event, key)
        if opened:
            already_opened += 1
        else:
            will_open += 1
        expected = item.get("attachments")
        if expected is not None:
            expected_list = list(expected)
            file_count = len(expected_list)
            known_file_count += file_count
        else:
            expected_list = []
            file_count = None
            tasks_with_unknown_file_count += 1
        registered_names = [name for name in expected_list if latest_attachment_version(event, cid, name) is not None]
        missing = task_missing_files(root, event, cached, item, downloads_disabled=downloads_disabled)
        task_unknown_sizes = None if file_count is None else len(missing)
        if task_unknown_sizes is not None:
            unknown_sizes += task_unknown_sizes
        verification_download = False
        if not downloads_disabled:
            validators = cached["validators"].get(key, {})
            for name in registered_names:
                info = latest_attachment_version(event, cid, name)
                validator = validators.get(name)
                if info is not None and not (
                    local_original_present(root, info) and valid_validator(validator)
                    and validator["sha256"] == info["sha256"]
                ):
                    verification_download = True
                    files_requiring_download.append(f"{cid}/{name}")
        tasks.append({
            "id": cid, "platform_id": key, "category": item.get("category"), "title": item["title"],
            "will_open": not opened, "opened": opened, "known_file_count": file_count,
            "registered_file_count": len(registered_names), "missing_files": missing,
            "unknown_sizes": task_unknown_sizes, "verification_requires_download": verification_download,
            "reason": reason,
        })

    warnings = []
    provider = providers.platform_provider(event)
    provider_label = providers.PROVIDER_LABELS[provider]
    opens_challenge = providers.capabilities(provider).get("detail_opens_challenge", False)
    if will_open:
        if opens_challenge:
            tracking = (
                f"Applying will open {will_open} challenge(s) on CTFd. "
                "CTFd 3.8.9 may record each detail request as opened."
            )
            warnings.append(warning("tracking_implications", tracking))
        else:
            tracking = (
                f"Applying will fetch details for {will_open} challenge(s) from the {provider_label} "
                "board endpoint without a separate per-challenge open call."
            )
    else:
        tracking = "All selected challenges have already been opened locally."
    board_stamp = cached["board"]
    if not board_stamp or not 0 <= now - board_stamp < BOARD_TTL:
        warnings.append(warning("board_stale", "Local board snapshot is stale or unchecked. Run sync --apply to refresh it first."))
    if files_requiring_download:
        warnings.append(warning(
            "verification_requires_download",
            f"{len(files_requiring_download)} registered file(s) lack HTTP validators and may require a download to verify.",
        ))

    result = {
        "applied": False, "mode": "full" if full else "selective",
        "downloads_disabled": downloads_disabled, "tracking_implications": tracking,
        "tasks": tasks, "skipped": skipped,
        "summary": {
            "selected": len(tasks), "will_open": will_open, "already_opened": already_opened,
            "skipped": len(skipped), "known_file_count": known_file_count,
            "tasks_with_unknown_file_count": tasks_with_unknown_file_count,
            "unknown_sizes": unknown_sizes,
            "files_requiring_download_to_verify": files_requiring_download,
            "max_file_bytes": attachments.MAX_BYTES, "batch_budget_bytes": FILE_BUDGET,
        },
    }
    return result, warnings


def sync_batch(root, *, selectors=(), categories=(), incomplete=False, full=False, no_files=False, visible=None):
    event, configuration, _, selected, skipped = select_targets(
        root, selectors=selectors, categories=categories, incomplete=incomplete, full=full,
        visible=visible, no_files=no_files,
    )
    budget = [FILE_BUDGET]
    tasks = []
    warnings = []
    complete_keys = set()
    pending_keys = []
    revision = event["revision"]
    halted = False
    reused_files = downloaded_files = updated_files = missing_total = bytes_transferred = 0
    fatal_codes = {"rate_limited", "event_finished", "event_closed", "platform_disconnected", "platform_access"}

    for item, _ in selected:
        cid = item["id"]
        key = item["platform_id"]
        if halted:
            tasks.append({
                "id": cid, "platform_id": key, "status": "pending", "opened": is_opened(event, key),
                "changes": [], "conflicts": [], "downloads": [], "missing_files": [], "warnings": [], "error": None,
            })
            pending_keys.append(key)
            continue
        try:
            detail, notices = refresh(root, selector=cid, apply=True, no_files=no_files, budget=budget)
            warnings.extend(notices)
            revision = detail["revision"]
            downloads = detail.get("downloads", [])
            missing_files = detail.get("missing_files", [])
            bytes_transferred += detail.get("bytes_transferred", 0)
            for dl in downloads:
                if dl.get("reused") and dl.get("verification") == "validated_not_modified":
                    reused_files += 1
                elif dl.get("changed"):
                    if dl.get("verification") == "updated":
                        updated_files += 1
                    else:
                        downloaded_files += 1
            downloads_off = bool(no_files or configuration["no_files"])
            if not downloads_off:
                missing_total += len(missing_files)
            notice_codes = {notice["code"] for notice in notices}
            task_fatal = notice_codes & fatal_codes
            notice_issues = any(
                notice["code"] != "verification_downloaded"
                and (notice["code"] != "platform_detail" or notice["message"] not in providers.UNSUPPORTED_STATEMENTS)
                for notice in notices
            )
            file_issues = (bool(missing_files) and not downloads_off) or notice_issues
            if not downloads_off and file_issues:
                task_status = "partial"
                pending_keys.append(key)
            else:
                task_status = "ok"
                if not notice_issues and (configuration["no_files"] or not missing_files):
                    complete_keys.add(key)
            tasks.append({
                "id": cid, "platform_id": key, "status": task_status, "opened": True,
                "changes": detail["changes"], "conflicts": detail["conflicts"],
                "downloads": downloads, "missing_files": missing_files,
                "warnings": notices, "error": None,
            })
            if task_fatal:
                halted = True
        except WorkspaceError as exc:
            err = {"code": exc.code, "message": str(exc)}
            warnings.append(warning(exc.code, str(exc)))
            tasks.append({
                "id": cid, "platform_id": key, "status": "failed", "opened": is_opened(event, key),
                "changes": [], "conflicts": [], "downloads": [], "missing_files": [],
                "warnings": [], "error": err,
            })
            pending_keys.append(key)
            if exc.code in fatal_codes:
                halted = True

    latest = events.load_event(root)
    update_pending_batch(root, latest, complete=complete_keys, pending=pending_keys)
    counts = {name: sum(task["status"] == name for task in tasks) for name in ("ok", "partial", "failed", "pending")}
    incomplete_ids = [task["id"] for task in tasks if task["status"] != "ok"]
    result = {
        "applied": True, "revision": revision, "tasks": tasks, "skipped": skipped,
        "summary": {
            "total": len(tasks), **counts, "skipped": len(skipped),
            "reused_files": reused_files, "downloaded_files": downloaded_files,
            "updated_files": updated_files, "missing_files": missing_total,
            "bytes_transferred": bytes_transferred,
        },
        "incomplete": incomplete_ids,
        "retry_command": "ctf-agent sync --incomplete --apply" if incomplete_ids else None,
        "partial": bool(incomplete_ids),
    }
    return result, warnings


def command(root, args):
    selectors = list(getattr(args, "selectors", ()))
    categories = list(getattr(args, "category", ()))
    incomplete = bool(getattr(args, "incomplete", False))
    if args.changes or args.ack is not None:
        if (selectors or categories or incomplete or args.apply or args.map or args.resolve
                or args.no_files or args.token_file or args.storage_origin):
            raise WorkspaceError("invalid_arguments", "Run sync --changes or sync --ack TOKEN on its own.")
        if args.changes:
            return board_history.unread(root, events.load_event(root)), []
        with writer_lock(root / ".ctf"):
            return board_history.acknowledge(root, events.load_event(root), args.ack), []
    if args.status:
        return status(root, events.load_event(root), details=True), []
    if args.disconnect:
        return disconnect(root, args.apply)
    if args.connect:
        return connect(root, args)
    if args.resolve and (not args.apply or len(selectors) != 1 or categories or incomplete or args.full):
        raise WorkspaceError("invalid_arguments", "Resolve a conflict with a single challenge ID and --apply.")
    if args.full:
        board_snapshot = {} if not args.apply else None
        result, warnings = refresh(root, apply=args.apply, board_out=board_snapshot)
        visible = set(result["visible"])
        if not args.apply:
            projected = deepcopy(events.load_event(root))
            planned, _, _, _, _ = plan_board(projected, board_snapshot)
            for start in range(0, len(planned), 50):
                updates.apply_changes(projected, {"changes": planned[start:start + 50], "supersedes": None})
            plan, plan_warnings = preview_selection(root, full=True, no_files=args.no_files,
                                                    visible=visible, event_override=projected)
            warnings.append(warning("preview_board_only", "Full preview checks the board. Applying it opens visible challenges."))
            warnings.extend(plan_warnings)
            result.update({k: plan[k] for k in ("tasks", "skipped", "summary", "tracking_implications", "downloads_disabled")})
            return result, warnings
        batch, batch_warnings = sync_batch(root, full=True, no_files=args.no_files, visible=visible)
        warnings.extend(batch_warnings)
        result["details"] = {
            task["id"]: {
                "changes": task["changes"], "conflicts": task["conflicts"], "downloads": task["downloads"],
                "missing_files": task["missing_files"], "revision": batch["revision"],
            }
            for task in batch["tasks"] if task["status"] in ("ok", "partial")
        }
        result.update({k: batch[k] for k in ("tasks", "skipped", "summary", "incomplete", "retry_command", "partial")})
        result["revision"] = batch["revision"]
        return result, warnings
    if selectors or categories or incomplete:
        if not args.apply:
            return preview_selection(root, selectors=selectors, categories=categories,
                                     incomplete=incomplete, no_files=args.no_files)
        if len(selectors) == 1 and not categories and not incomplete:
            return refresh(root, selector=selectors[0], apply=True, no_files=args.no_files, resolution=args.resolve)
        return sync_batch(root, selectors=selectors, categories=categories,
                          incomplete=incomplete, no_files=args.no_files)
    return refresh(root, apply=args.apply, no_files=args.no_files)


def automatic(root, selector=None):
    warnings = []
    event = events.load_event(root)
    if not event.get("platform"):
        return warnings
    provider = providers.platform_provider(event)
    label = providers.PROVIDER_LABELS[provider]
    try:
        result, notices = refresh(root, apply=True, automatic=True)
        warnings.extend(notices)
        for name in ("added", "unavailable", "returned", "changes", "conflicts"):
            if result.get(name):
                warnings.append(warning(f"{provider}_{name}", f"{label} {name}: {', '.join(map(str, result[name][:10]))}"))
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
                    warnings.append(warning(f"{provider}_downloads", f"Registered {count} {label} attachment versions."))
    except OSError:
        warnings.append(warning("platform_storage", f"{label} refresh could not access local storage."))
    except WorkspaceError as exc:
        if exc.code not in ("event_finished", "event_closed", "event_not_started"):
            warnings.append(warning(exc.code, str(exc)))
    return warnings


def watch(root, interval, emit):
    if not 30 <= interval <= 3600:
        raise WorkspaceError("invalid_arguments", "Choose a watch interval between 30 and 3600 seconds.")
    event = events.load_event(root)
    if "platform" not in event:
        raise WorkspaceError("platform_disconnected", "Link this workspace with sync --connect.")
    provider_label = providers.PROVIDER_LABELS[providers.platform_provider(event)]
    with writer_lock(root / ".ctf", wait=False, name=watch_lock_name(event)):
        config_for(root, event)
        emit({"status": "watching", "interval": interval}, [])
        failures = 0
        last_notice = None
        waiting = False
        try:
            while True:
                delay = interval
                try:
                    data, notices = refresh(root, apply=True)
                    if data["conflicts"]:
                        notices.append(warning("platform_conflict", f"Review unresolved {provider_label} changes with sync."))
                    if waiting:
                        emit({"status": "recovered"}, [])
                        last_notice = None
                        waiting = False
                    if any(data[key] for key in ("changes", "returned", "unavailable", "board_changes")) or notices != (last_notice or []):
                        emit({key: value for key, value in data.items() if key != "visible"}, notices)
                    last_notice = notices
                    failures = 0
                except providers.RateLimited as exc:
                    delay = max(interval, exc.retry_after)
                    notice = [warning(exc.code, str(exc))]
                    if notice != last_notice:
                        emit({"status": "waiting"}, notice)
                    last_notice = notice
                    waiting = True
                except WorkspaceError as exc:
                    if exc.code in ("event_finished", "event_closed", "platform_disconnected"):
                        return {"status": "stopped", "reason": exc.code}, []
                    if exc.code not in ("platform_unavailable", "platform_response", "writer_busy", "event_not_started"):
                        raise
                    notice = [warning(exc.code, str(exc))]
                    if notice != last_notice:
                        emit({"status": "waiting"}, notice)
                    last_notice = notice
                    waiting = True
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
