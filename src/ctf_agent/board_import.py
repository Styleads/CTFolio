"""Offline import of reviewed local JSON and CSV board snapshots."""

import csv
import io
import os
import re
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from . import events, sync, updates
from .finish_state import require_live
from .models import (
    attachment_name, challenge_identifier, challenge_patch, challenge_spec, integer, proposal,
    string, utc_now,
)
from .storage import WorkspaceError, atomic_write, parse_json, read_bytes, regular_fd, write_record, writer_lock

MAX_BOARD_BYTES = 2 << 20
MAX_ROWS = 500
SOURCE_ID = re.compile(r"[!-~]{1,180}")

FIELD_ALIASES = {
    "id": "source_id",
    "source_id": "source_id",
    "platform_id": "source_id",
    "challenge_id": "challenge_id",
    "title": "title",
    "name": "title",
    "category": "category",
    "points": "points",
    "value": "points",
    "statement": "statement",
    "description": "statement",
    "attachments": "attachments",
    "files": "attachments",
    "flag_format": "flag_format",
    "aliases": "aliases",
}


def _clean_source_id(value):
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise WorkspaceError("invalid_input", "Source ID must be a string or integer.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not SOURCE_ID.fullmatch(cleaned):
        raise WorkspaceError("invalid_input", "Source ID must be 1-180 printable ASCII characters without spaces.")
    return cleaned


def _parse_list_field(raw, field, *, is_csv):
    if raw is None:
        return None
    if is_csv:
        if not isinstance(raw, str):
            raise WorkspaceError("invalid_input", f"Invalid {field} column value.")
        items = [part.strip() for part in raw.split(";") if part.strip()]
    else:
        if not isinstance(raw, list):
            raise WorkspaceError("invalid_input", f"{field} must be a list of strings.")
        items = raw
    if len(items) > 100:
        raise WorkspaceError("invalid_input", f"{field} must contain at most 100 items.")
    if field == "attachments":
        return [attachment_name(item) for item in items]
    return [string(item, "alias", 200) for item in items]


def _normalize_row(raw_row, *, is_csv, ignored):
    if type(raw_row) is not dict:
        raise WorkspaceError("invalid_input", "Each board snapshot entry must be an object.")
    row = {}
    present = set()
    for raw_key, raw_value in raw_row.items():
        if is_csv and raw_key is None:
            raise WorkspaceError("invalid_input", "CSV row contains extra columns without headers.")
        norm_key = raw_key.strip().lower().replace(" ", "_") if is_csv else raw_key
        canonical = FIELD_ALIASES.get(norm_key)
        if canonical is None:
            ignored.add(norm_key)
            continue
        if is_csv and isinstance(raw_value, str):
            if raw_value == "":
                continue
        if canonical == "source_id":
            sid = _clean_source_id(raw_value)
            if sid is not None:
                if "source_id" in row and row["source_id"] != sid:
                    raise WorkspaceError("invalid_input", "Conflicting source ID fields in board snapshot row.")
                row["source_id"] = sid
                present.add("source_id")
        elif canonical == "challenge_id":
            cid = raw_value.strip() if is_csv and isinstance(raw_value, str) else raw_value
            if cid is not None:
                row["challenge_id"] = challenge_identifier(cid)
                present.add("challenge_id")
        elif canonical == "title":
            if canonical in row and raw_value != row[canonical]:
                raise WorkspaceError("invalid_input", "Conflicting title/name fields in board snapshot row.")
            row["title"] = string(raw_value, "title", 200)
            present.add("title")
        elif canonical == "category":
            if raw_value is None:
                row["category"] = None
            else:
                text = raw_value.strip() if is_csv and isinstance(raw_value, str) else raw_value
                row["category"] = None if (is_csv and not text) else string(text, "category", 64)
            present.add("category")
        elif canonical == "points":
            if canonical in row:
                parsed = _parse_points(raw_value, is_csv=is_csv)
                if parsed != row[canonical]:
                    raise WorkspaceError("invalid_input", "Conflicting points/value fields in board snapshot row.")
            row["points"] = _parse_points(raw_value, is_csv=is_csv)
            present.add("points")
        elif canonical == "statement":
            if canonical in row and raw_value != row[canonical]:
                raise WorkspaceError("invalid_input", "Conflicting statement/description fields in board snapshot row.")
            if raw_value is None:
                row["statement"] = None
            else:
                row["statement"] = string(raw_value, "statement", 8000)
            present.add("statement")
        elif canonical == "flag_format":
            row["flag_format"] = None if raw_value is None else string(raw_value, "flag_format", 200)
            present.add("flag_format")
        elif canonical in ("attachments", "aliases"):
            parsed = _parse_list_field(raw_value, canonical, is_csv=is_csv)
            if parsed is not None:
                row[canonical] = parsed
                present.add(canonical)
    if "title" not in row:
        raise WorkspaceError("invalid_input", "Each board snapshot row requires a title or name.")
    row.setdefault("source_id", None)
    # Validate patch fields through models.challenge_patch so limits and types stay uniform.
    patch_check = {k: row[k] for k in present if k not in ("source_id", "challenge_id")}
    if patch_check:
        validated = challenge_patch(patch_check)
        row.update(validated)
    return {"data": row, "present": present}


def _parse_points(value, *, is_csv):
    if value is None:
        return None
    if is_csv:
        if not isinstance(value, str):
            raise WorkspaceError("invalid_input", "points must be a nonnegative integer.")
        stripped = value.strip()
        if not stripped:
            return None
        if not stripped.isdecimal():
            raise WorkspaceError("invalid_input", "points must be a nonnegative integer.")
        return integer(int(stripped), "points")
    return integer(value, "points")


def load_snapshot(path, fmt=None):
    path = Path(path).expanduser()
    try:
        with os.fdopen(regular_fd(path, os.O_RDONLY), "rb") as stream:
            raw_bytes = stream.read(MAX_BOARD_BYTES + 1)
    except FileNotFoundError:
        raise WorkspaceError("invalid_input", "The board snapshot file does not exist.") from None
    if len(raw_bytes) > MAX_BOARD_BYTES:
        raise WorkspaceError("invalid_input", "Board snapshot exceeds the 2 MiB limit.")
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeError:
        raise WorkspaceError("invalid_input", "Board snapshot must be valid UTF-8.") from None

    if fmt is None:
        suffix = path.suffix.lower()
        if suffix == ".json":
            fmt = "json"
        elif suffix == ".csv":
            fmt = "csv"
        else:
            raise WorkspaceError("invalid_input", "Specify --format json or --format csv.")
    if fmt not in ("json", "csv"):
        raise WorkspaceError("invalid_input", "Supported board snapshot formats are json and csv.")

    ignored = set()
    rows = []
    if fmt == "json":
        parsed = parse_json(text, "invalid_input")
        if isinstance(parsed, dict):
            if "challenges" not in parsed or not isinstance(parsed["challenges"], list):
                raise WorkspaceError("invalid_input", "JSON board snapshot must be a list or an object with a challenges list.")
            raw_rows = parsed["challenges"]
        elif isinstance(parsed, list):
            raw_rows = parsed
        else:
            raise WorkspaceError("invalid_input", "JSON board snapshot must be a list or an object with a challenges list.")
        if len(raw_rows) > MAX_ROWS:
            raise WorkspaceError("invalid_input", f"Board snapshot contains more than {MAX_ROWS} rows.")
        for item in raw_rows:
            rows.append(_normalize_row(item, is_csv=False, ignored=ignored))
    else:
        if text.startswith("\ufeff"):
            text = text[1:]
        reader = csv.reader(io.StringIO(text, newline=""))
        try:
            header = next(reader)
        except StopIteration:
            raise WorkspaceError("invalid_input", "CSV board snapshot is empty.") from None
        norm_headers = []
        seen_headers = set()
        for col in header:
            cleaned = col.strip().lower().replace(" ", "_")
            if not cleaned:
                raise WorkspaceError("invalid_input", "CSV board snapshot contains an empty column header.")
            if cleaned in seen_headers:
                raise WorkspaceError("invalid_input", f"CSV board snapshot contains duplicate column header {cleaned!r}.")
            seen_headers.add(cleaned)
            norm_headers.append(cleaned)
        for index, values in enumerate(reader, start=1):
            if index > MAX_ROWS:
                raise WorkspaceError("invalid_input", f"Board snapshot contains more than {MAX_ROWS} rows.")
            if len(values) > len(norm_headers):
                raise WorkspaceError("invalid_input", "CSV row contains extra columns without headers.")
            if all(cell == "" for cell in values):
                continue
            raw_row = {norm_headers[i]: (values[i] if i < len(values) else "") for i in range(len(norm_headers))}
            rows.append(_normalize_row(raw_row, is_csv=True, ignored=ignored))

    seen_sids = set()
    for entry in rows:
        sid = entry["data"]["source_id"]
        if sid is not None:
            if sid in seen_sids:
                raise WorkspaceError("invalid_input", f"Duplicate source ID {sid!r} in board snapshot.")
            seen_sids.add(sid)

    canonical_rows = [{k: entry["data"][k] for k in sorted(entry["data"])} for entry in rows]
    return {
        "format": fmt,
        "rows": rows,
        "ignored_fields": sorted(ignored),
        "digest": updates.digest(canonical_rows),
    }


def _ignored_warning(ignored):
    if not ignored:
        return []
    return [{
        "code": "ignored_fields",
        "message": f"Ignored unrecognized board snapshot field(s): {', '.join(ignored)}.",
    }]


def _row_to_challenge(row_data, identifier):
    spec = {"id": identifier, "title": row_data["title"]}
    if row_data.get("source_id") is not None:
        spec["platform_id"] = row_data["source_id"]
    for field in ("category", "points", "statement", "attachments", "flag_format", "aliases"):
        if field in row_data:
            spec[field] = row_data[field]
    return challenge_spec(spec)


def init_from_file(root, raw, board_path, *, fmt=None):
    if (root / ".ctf" / "event.json").exists():
        raise WorkspaceError("event_exists", "Use board-import for an existing workspace.")
    state = proposal(raw, extended=True)
    snap = load_snapshot(board_path, fmt=fmt)
    used = {item["id"] for item in state["challenges"]}
    used_platform = {item["platform_id"] for item in state["challenges"] if item.get("platform_id")}
    merged_challenges = list(state["challenges"])
    for index, entry in enumerate(snap["rows"], start=1):
        row = entry["data"]
        sid = row["source_id"]
        if sid is None:
            raise WorkspaceError(
                "invalid_input",
                f"Board snapshot row {index} is missing a stable source ID. Add source IDs or initialize manually and use board-import --map.",
            )
        if sid in used_platform:
            raise WorkspaceError("ambiguous_challenge", f"Source ID {sid!r} conflicts with an existing challenge in the proposal.")
        identifier = row.get("challenge_id") or sync.stable_id(row.get("category"), used, default_prefix="CHAL")
        if identifier in used:
            raise WorkspaceError("ambiguous_challenge", f"Challenge ID {identifier!r} already exists in the proposal.")
        used.add(identifier)
        used_platform.add(sid)
        merged_challenges.append(_row_to_challenge(row, identifier))
    merged = {**state, "challenges": merged_challenges}
    result = events.initialize(root, merged)
    result.update(format=snap["format"], imported_rows=len(snap["rows"]), ignored_fields=snap["ignored_fields"])
    return result, _ignored_warning(snap["ignored_fields"])


def _parse_mappings(mappings, event):
    parsed = {}
    for entry in mappings:
        source_key, sep, target = entry.rpartition("=")
        if not sep or not source_key or not target:
            raise WorkspaceError("invalid_input", "Use --map SOURCE=LOCAL-ID or --map SOURCE=NEW.")
        if source_key in parsed:
            raise WorkspaceError("invalid_input", f"Duplicate mapping for {source_key!r}.")
        if target == "NEW":
            parsed[source_key] = "NEW"
        else:
            parsed[source_key] = events.resolve_challenge(event, target)
    return parsed


def _candidate_matches(challenges, row, *, exclude_linked=False):
    title_key = row["title"].strip().casefold()
    category_key = (row.get("category") or "").strip().casefold()
    exact_both = []
    title_only = []
    for item in challenges:
        if exclude_linked and item.get("platform_id"):
            continue
        if item["title"].strip().casefold() == title_key:
            title_only.append(item["id"])
            if (item.get("category") or "").strip().casefold() == category_key:
                exact_both.append(item["id"])
    return exact_both or title_only


def import_board(root, path, *, fmt=None, apply=False, mappings=(), label=None, message_id=None):
    path = Path(path).expanduser()
    snap = load_snapshot(path, fmt=fmt)
    warnings = _ignored_warning(snap["ignored_fields"])

    def perform():
        original = events.load_event(root)
        require_live(root, original)
        map_table = _parse_mappings(mappings, original)
        event = deepcopy(events.upgrade_record(original))
        state = event["current"]
        challenges = state["challenges"]
        by_id = {item["id"]: item for item in challenges}
        by_platform = {item["platform_id"]: item for item in challenges if item.get("platform_id")}
        observed_platform = event.get("platform", {}).get("observed", {})
        used_ids = set(by_id)
        used_keys = set()
        claimed_local = set()

        changes = []
        added = []
        updated = []
        unchanged = []
        ambiguous = []

        for index, entry in enumerate(snap["rows"], start=1):
            row = entry["data"]
            present = entry["present"]
            sid = row["source_id"]
            row_key = sid if sid is not None else f"row:{index}"
            used_keys.add(row_key)

            local = None
            explicit_new = False
            if row_key in map_table:
                target = map_table[row_key]
                if target == "NEW":
                    explicit_new = True
                else:
                    local = by_id[target]
            elif row.get("challenge_id") in by_id:
                local = by_id[row["challenge_id"]]
            elif sid is not None and sid in by_platform:
                local = by_platform[sid]
            elif sid is None:
                ambiguous.append({
                    "row": index,
                    "key": row_key,
                    "title": row["title"],
                    "reason": "missing_source_id",
                    "candidates": _candidate_matches(challenges, row),
                })
                continue
            else:
                candidates = _candidate_matches(challenges, row, exclude_linked=True)
                if candidates:
                    ambiguous.append({
                        "row": index,
                        "key": row_key,
                        "title": row["title"],
                        "reason": "candidate_match",
                        "candidates": candidates,
                    })
                    continue
                explicit_new = True

            if explicit_new:
                if sid is not None and sid in by_platform:
                    raise WorkspaceError("platform_conflict", f"Source ID {sid!r} is already bound to a local challenge.")
                identifier = row.get("challenge_id") or sync.stable_id(row.get("category"), used_ids, default_prefix="CHAL")
                if identifier in used_ids:
                    raise WorkspaceError("ambiguous_challenge", f"Challenge ID {identifier!r} already exists.")
                used_ids.add(identifier)
                challenge_obj = _row_to_challenge(row, identifier)
                changes.append({"kind": "add_challenge", "challenge": challenge_obj})
                added.append(identifier)
                continue

            cid = local["id"]
            if cid in claimed_local:
                raise WorkspaceError("ambiguous_challenge", f"Multiple board rows map to challenge {cid}.")
            claimed_local.add(cid)

            patch = {}
            if sid is not None:
                existing_pid = local.get("platform_id")
                if existing_pid is None:
                    if sid in by_platform and by_platform[sid] is not local:
                        raise WorkspaceError("platform_conflict", f"Source ID {sid!r} is already bound to another challenge.")
                    patch["platform_id"] = sid
                elif existing_pid != sid:
                    if existing_pid in observed_platform:
                        raise WorkspaceError(
                            "platform_conflict",
                            f"Challenge {cid} is linked to platform ID {existing_pid!r} and cannot be rebound to {sid!r}.",
                        )
                    raise WorkspaceError(
                        "platform_conflict",
                        f"Challenge {cid} already has source ID {existing_pid!r}, conflicting with {sid!r}.",
                    )

            for field in ("title", "category", "points", "statement", "attachments", "flag_format", "aliases"):
                if field not in present:
                    continue
                new_val = row[field]
                if field == "aliases":
                    merged_aliases = list(dict.fromkeys([*local.get("aliases", ()), *new_val]))
                    if merged_aliases != list(local.get("aliases", ())):
                        patch["aliases"] = merged_aliases
                elif local.get(field) != new_val:
                    patch[field] = new_val

            if patch:
                changes.append({"kind": "challenge", "challenge_id": cid, "set": patch})
                updated.append(cid)
            else:
                unchanged.append(cid)

        unknown_maps = set(map_table) - used_keys
        if unknown_maps:
            raise WorkspaceError("invalid_input", f"Mapping key(s) did not match any row: {', '.join(sorted(unknown_maps))}.")

        if apply and ambiguous:
            raise WorkspaceError(
                "ambiguous_challenge",
                "Resolve ambiguous board rows with --map SOURCE=LOCAL or --map SOURCE=NEW before applying.",
            )

        if not changes:
            return {
                "applied": apply,
                "format": snap["format"],
                "revision": event["revision"],
                "added": [],
                "updated": [],
                "unchanged": unchanged,
                "ambiguous": ambiguous,
                "changes": [],
                "stale_challenges": [],
                "ignored_fields": snap["ignored_fields"],
            }, warnings

        final_count = len(challenges) + len(added)
        if final_count > 100 and event["schema_version"] < 3:
            event["schema_version"] = 3

        source_obj = {
            "label": string(label, "source label", 200) if label else f"Board import ({path.name})",
            "text": f"Imported local {snap['format'].upper()} board snapshot ({len(snap['rows'])} rows, digest {snap['digest'][:12]})",
        }
        if message_id is not None:
            source_obj["message_id"] = string(message_id, "message ID", 200)

        differences = []
        stale_all = set()
        for start in range(0, len(changes), 50):
            group = changes[start:start + 50]
            batch, stale = updates.apply_changes(event, {"changes": group, "supersedes": None})
            differences.extend(batch)
            stale_all.update(stale)
            request_id = str(uuid4())
            revision = event["revision"] + 1
            response = {
                "event_id": event["event_id"],
                "revision": revision,
                "source_id": f"SRC-{revision:04d}",
                "changes": batch,
                "stale_challenges": stale,
                "applied": apply,
            }
            receipt = {
                "revision": revision,
                "request_id": request_id,
                "request_digest": updates.digest(["board-import", snap["digest"], start, group]),
                "source": source_obj,
                "source_digest": updates.source_fingerprint(source_obj["text"]),
                "change_digest": updates.digest([group, None]),
                "change_scope": updates.change_scope(group),
                "at": utc_now(),
                "scopes": [item["scope"] for item in batch],
                "response": response,
            }
            updates.commit(root, original, event, receipt, False)

        if apply:
            if original["schema_version"] < event["schema_version"]:
                marker = root / ".ctf"
                backup = marker / f'event.v{original["schema_version"]}.backup.json'
                try:
                    atomic_write(backup, read_bytes(marker / "event.json"), exclusive=True)
                except FileExistsError:
                    if read_bytes(backup) != read_bytes(marker / "event.json"):
                        raise WorkspaceError("backup_conflict", "Existing backup differs from the event marker.") from None
            write_record(root / ".ctf" / "event.json", event)

        return {
            "applied": apply,
            "format": snap["format"],
            "revision": event["revision"],
            "added": added,
            "updated": updated,
            "unchanged": unchanged,
            "ambiguous": ambiguous,
            "changes": [item["scope"] for item in differences],
            "stale_challenges": sorted(stale_all),
            "ignored_fields": snap["ignored_fields"],
        }, warnings

    if not apply:
        return perform()
    events.load_event(root)
    with writer_lock(root / ".ctf"):
        return perform()
