"""Checkpoint and submission changes commit together in one challenge record."""

import hashlib
import json
from datetime import datetime

from .attachments import list_attachments
from .events import current, find_challenge, load_event, rules_for, work_revision
from .finish_state import read_finish, require_live
from .models import CONTRIBUTIONS, KINDS, mutation, utc_now
from .paths import reminder_preferences
from .storage import WorkspaceError, atomic_write, ensure_directory, read_bytes, read_record, sync_directory, write_record, writer_lock

CHALLENGE_SCHEMA = 2
OMITTED_SCHEMA = 3


def paths(root, challenge_id, practice=False):
    parent = root / ".ctf" / "practice" if practice else root / "challenges"
    challenge = parent / challenge_id
    return parent, challenge, challenge / "flags.json"


def read_challenge(root, event, challenge_id, practice=False):
    parent, directory, path = paths(root, challenge_id, practice)
    try:
        ensure_directory(parent)
        ensure_directory(directory)
        record = read_record(path, (1, CHALLENGE_SCHEMA, OMITTED_SCHEMA))
    except FileNotFoundError:
        return {
            "schema_version": CHALLENGE_SCHEMA,
            "event_id": event["event_id"],
            "challenge_id": challenge_id,
            "revision": 0,
            "attempts": [],
            "checkpoints": [],
            "parts": [empty_part(spec) for spec in part_definitions(event, challenge_id)],
            "receipts": {},
        }
    validate_record(record, event, challenge_id)
    return record


def read_live(root, event, challenge_id, state):
    record = read_challenge(root, event, challenge_id)
    if state and state["snapshots"]:
        previous = state["snapshots"][-1]["challenge_revisions"].get(challenge_id)
        if previous is not None and record["revision"] < previous:
            raise WorkspaceError("stale_record", "Restore the challenge record from a backup matching the last snapshot.")
    return record


def part_definitions(event, challenge_id):
    return find_challenge(event, challenge_id).get("parts", [{"id": "P1", "required": True}])


def empty_part(spec):
    return {**spec, "candidates": [], "submissions": [], "confirmation": None}


def entries(record, key):
    return [entry for part in record["parts"] for entry in part[key]]


def effective_submissions(part):
    active = {}
    for entry in part["submissions"]:
        if "supersedes" in entry:
            previous = active.pop(entry["supersedes"])
            if entry["candidate_id"] != previous["candidate_id"]:
                raise ValueError
        active[entry["id"]] = entry
    return [entry for entry in active.values() if entry["result"] != "VOID"]


def validate_record(record, event, challenge_id):
    try:
        attempts = record["attempts"]
        checkpoints = record["checkpoints"]
        if any(type(group) is not list for group in (attempts, checkpoints, record["parts"])):
            raise ValueError
        if any(type(part[key]) is not list for part in record["parts"] for key in ("candidates", "submissions")):
            raise ValueError
        candidates = entries(record, "candidates")
        submissions = entries(record, "submissions")
        receipts = record["receipts"]
        definitions = part_definitions(event, challenge_id)
        if record["schema_version"] == 1 and len(record["parts"]) != 1:
            raise ValueError
        if record["parts"][-1]["id"] == "WHOLE":
            definitions = [*definitions, {"id": "WHOLE", "required": False}]
        if (
            record["event_id"] != event["event_id"]
            or record["challenge_id"] != challenge_id
            or len(definitions) != len(record["parts"])
            or type(record["revision"]) is not int
            or type(receipts) is not dict
            or record["revision"] != len(receipts)
            or record["revision"] != len(attempts) + len(checkpoints) + len(submissions)
                + sum("manual" not in entry for entry in candidates)
        ):
            raise ValueError
        for group, prefix in ((attempts, "A"), (checkpoints, "E"), (candidates, "C"), (submissions, "S")):
            expected = {f"A{i:03d}" if prefix == "A" else f"{prefix}{i}" for i in range(1, len(group) + 1)}
            if {entry["id"] for entry in group} != expected:
                raise ValueError
        if [entry["id"] for entry in attempts] != [f"A{i:03d}" for i in range(1, len(attempts) + 1)]:
            raise ValueError
        attempt_ids = {entry["id"] for entry in attempts}
        if any(type(entry["client"]) is not str or type(entry["at"]) is not str for entry in attempts):
            raise ValueError
        if any(entry["kind"] not in KINDS or type(entry["summary"]) is not str
               or type(entry["sources"]) is not list or any(type(source) is not str for source in entry["sources"])
               for entry in checkpoints):
            raise ValueError
        for entry in checkpoints + candidates + submissions:
            if entry["attempt_id"] not in attempt_ids and not (
                entry["attempt_id"] is None and (entry.get("contribution") == "TEAMMATE" or "supersedes" in entry)
            ):
                raise ValueError
        if [entry["id"] for entry in checkpoints] != [f"E{i}" for i in range(1, len(checkpoints) + 1)]:
            raise ValueError
        for spec, part in zip(definitions, record["parts"], strict=True):
            if any(part[key] != value for key, value in spec.items()):
                raise ValueError
            candidate_ids = {entry["id"] for entry in part["candidates"]}
            for entry in part["candidates"]:
                if type(entry["value"]) is not str or type(entry["statement_revision"]) is not int:
                    raise ValueError
                if "omitted" in entry:
                    if record["schema_version"] != OMITTED_SCHEMA or entry["omitted"] is not True or entry["value"]:
                        raise ValueError
                elif not entry["value"].strip():
                    raise ValueError
                if entry.get("manual") and not any(
                    sub["candidate_id"] == entry["id"] and "supersedes" not in sub for sub in part["submissions"]
                ):
                    raise ValueError
            for entry in part["submissions"]:
                if (
                    entry.get("contribution", "UNKNOWN") not in CONTRIBUTIONS
                    or entry["result"] not in ("ACCEPTED", "REJECTED", "VOID")
                    or (entry["result"] == "VOID" and "supersedes" not in entry)
                    or (entry["candidate_id"] not in candidate_ids and not (
                        entry["candidate_id"] is None and entry.get("contribution") == "TEAMMATE"
                    ))
                ):
                    raise ValueError
            active = effective_submissions(part)
            if len({entry["candidate_id"] for entry in active}) != len(active):
                raise ValueError
            accepted = [entry["id"] for entry in active if entry["result"] == "ACCEPTED"]
            confirmed = part["confirmation"]
            if accepted != ([] if confirmed is None else [confirmed["submission_id"]]):
                raise ValueError
            if confirmed is not None:
                result = next(entry for entry in active if entry["id"] == confirmed["submission_id"])
                if (confirmed["candidate_id"] != result["candidate_id"]
                        or confirmed.get("contribution", "UNKNOWN") != result.get("contribution", "UNKNOWN")):
                    raise ValueError
    except (KeyError, IndexError, TypeError, ValueError, StopIteration):
        raise WorkspaceError("corrupt_data", "Invalid challenge record.") from None


def outcome(record):
    parts = record["parts"]
    if any(part["id"] == "WHOLE" and part["confirmation"] for part in parts) or all(
        part["confirmation"] for part in parts if part["required"]
    ):
        return "SOLVED"
    if any(part["confirmation"] for part in parts):
        return "PARTIAL"
    return "UNSOLVED" if record["attempts"] or entries(record, "submissions") else "UNATTEMPTED"


def open_parts(record):
    if any(part["id"] == "WHOLE" and part["confirmation"] for part in record["parts"]):
        return []
    return [part for part in record["parts"] if part["id"] != "WHOLE" and part["confirmation"] is None]


def candidate_views(record, revision):
    multipart = sum(part["id"] != "WHOLE" for part in record["parts"]) > 1 or record["parts"][0]["id"] != "P1"
    actionable = {part["id"] for part in open_parts(record) if not unresolved_parts(record, part)}
    views = []
    for part in record["parts"]:
        statuses = {entry["candidate_id"]: entry["result"] for entry in effective_submissions(part)}
        for entry in part["candidates"]:
            state = "FOUND" if part["id"] in actionable else "INACTIVE"
            if entry["statement_revision"] != revision:
                state = "STALE"
            if entry.get("omitted"):
                state = "OMITTED"
            views.append({
                "id": entry["id"],
                "state": statuses.get(entry["id"], state),
                **({"value_omitted": True} if entry.get("omitted") else {}),
                **({"part_id": part["id"]} if multipart else {}),
            })
    return sorted(views, key=lambda view: int(view["id"][1:]))


def work_state(record):
    if not open_parts(record):
        return "DONE"
    if not record["attempts"]:
        return "UNSTARTED"
    last = next((entry for entry in reversed(record["checkpoints"])
                 if entry["attempt_id"] == record["attempts"][-1]["id"]), None)
    if last:
        return last.get("work_state") or ("BLOCKED" if last["kind"] == "blocker" else "IN_PROGRESS")
    return "IN_PROGRESS"


def context(root, challenge_id, practice=False):
    event = load_event(root)
    challenge = find_challenge(event, challenge_id)
    if practice:
        require_live(root, event, practice=True)
        record = read_challenge(root, event, challenge_id, practice=True)
    else:
        record = read_live(root, event, challenge_id, read_finish(root, event))
    revision = work_revision(event, challenge_id)
    recent = record["checkpoints"][-1] if record["checkpoints"] else None
    attempt = record["attempts"][-1] if record["attempts"] else None
    if attempt and open_parts(record):
        activity = (
            entry["at"] for entry in record["checkpoints"] + entries(record, "candidates") + entries(record, "submissions")
            if entry["attempt_id"] == attempt["id"]
        )
        attempt = {**attempt, "last_activity": max(activity, default=attempt["at"])}
    else:
        attempt = None
    views = candidate_views(record, revision)
    return {
        "event_id": event["event_id"],
        "event_name": current(event)["name"],
        "event_revision": event["revision"],
        "rules": rules_for(event, challenge),
        "rule_details": {"event": current(event)["rules"], "challenge": challenge.get("rules", {})},
        "flag_format": challenge.get("flag_format", current(event).get("flag_format")),
        "work_revision": revision,
        "attachments": [{**info, "path": ".ctf/attachments/" + info["sha256"]}
                        for info in list_attachments(event, challenge_id)],
        "hint_purchases": [
            entry for entry in event.get("hint_purchases", {}).values()
            if entry["challenge_id"] == challenge_id
        ],
        "recent_event_changes": [
            {"revision": entry["revision"], "scopes": scopes}
            for entry in event.get("updates", [])[-10:]
            if (scopes := [
                scope for scope in entry["scopes"]
                if scope.partition("/")[0] in ("event", challenge_id)
            ])
        ],
        "challenge": challenge,
        "revision": record["revision"],
        "outcome": outcome(record),
        "active_attempt": attempt,
        "latest_checkpoint": recent,
        "checkpoint_stale": bool(recent and recent.get("work_revision", 1) != revision),
        "candidates": views[-10:],
        "candidate_count": len(views),
        "work_state": work_state(record),
        "reminders": reminders(current(event), record, attempt),
        "parts": [
            {"id": part["id"], "required": part["required"], "confirmed": part["confirmation"] is not None,
             "waiting_for": unresolved_parts(record, part)}
            for part in record["parts"]
        ],
    }


def unresolved_parts(record, part):
    return [other["id"] for other in record["parts"]
            if other["id"] in part.get("requires", ()) and other["confirmation"] is None]


def reminders(state, record, attempt):
    if not attempt or work_state(record) != "IN_PROGRESS":
        return []
    try:
        preferences = reminder_preferences() or {}
    except (OSError, WorkspaceError):
        preferences = {}
    limits = {"checkpoint": 5, "reassess": 10, "park": 20}
    limits.update(preferences.get("reminder_minutes") or {})
    limits.update(state.get("reminder_minutes") or {})
    minutes = (datetime.fromisoformat(utc_now()) - datetime.fromisoformat(attempt["last_activity"])).total_seconds() / 60
    return [key for key, limit in limits.items() if 0 < limit <= minutes]


def apply_change(record, operation, raw, revision, challenge):
    now = utc_now()
    if operation == "begin":
        if not open_parts(record):
            raise WorkspaceError("result_conflict", "This challenge has no open parts.")
        if "reclaim_reason" in raw and not record["attempts"]:
            raise WorkspaceError("attempt_conflict", "Start an attempt before requesting a reclaim.")
        if record["attempts"] and record["attempts"][-1]["client"] == raw["client"] and "reclaim_reason" not in raw:
            raise WorkspaceError("attempt_exists", "This client already owns the active attempt. Use context.")
        attempt_id = f"A{len(record['attempts']) + 1:03d}"
        attempt = {"id": attempt_id, "client": raw["client"], "at": now}
        if "reclaim_reason" in raw:
            attempt.update({"reclaims": record["attempts"][-1]["id"], "reclaim_reason": raw["reclaim_reason"]})
        record["attempts"].append(attempt)
        return {"attempt_id": attempt_id}

    if operation == "correct":
        return correct_result(record, raw, now, challenge)

    remote_confirmation = operation == "accept" and raw.get("contribution") == "TEAMMATE" and "attempt_id" not in raw and "value" not in raw
    if not remote_confirmation and (not record["attempts"] or any(
        record["attempts"][-1][key] != raw.get(input_key)
        for key, input_key in (("id", "attempt_id"), ("client", "client"))
    )):
        raise WorkspaceError("attempt_conflict", "Use the active attempt or resume as a new client.")
    attempt_id = raw.get("attempt_id")
    if operation == "checkpoint":
        evidence_id = f"E{len(record['checkpoints']) + 1}"
        record["checkpoints"].append({
            "id": evidence_id,
            "attempt_id": attempt_id,
            "at": now,
            "kind": raw["kind"],
            "summary": raw["summary"],
            "sources": raw["sources"],
            "work_revision": revision,
            **{key: raw[key] for key in ("work_state", "blocker_code", "label", "consulted_solution") if key in raw},
        })
        return {"evidence_id": evidence_id}
    part = select_part(record, operation, raw)
    if any(part["id"] == "WHOLE" and part["confirmation"] for part in record["parts"]):
        raise WorkspaceError("result_conflict", "An authoritative whole-challenge result is already confirmed.")
    if "value" in raw and unresolved_parts(record, part):
        raise WorkspaceError("part_blocked", "Confirm the part prerequisites before recording a candidate.")
    if operation == "candidate":
        if part["confirmation"] is not None:
            raise WorkspaceError("result_conflict", "This challenge already has a confirmed answer.")
        matching = [entry for entry in part["candidates"] if entry["value"] == raw["value"]]
        checked = raw.get("revalidate_candidate_id")
        if checked is not None:
            if (
                not matching or matching[-1]["id"] != checked or matching[-1]["statement_revision"] == revision
                or any(item["candidate_id"] == checked for item in part["submissions"])
            ):
                raise WorkspaceError("candidate_conflict", "Only a stale, unsubmitted candidate of the same value can be revalidated.")
        elif matching:
            raise WorkspaceError("duplicate_candidate", "This exact candidate is already on record.")
        candidate_id = f"C{len(entries(record, 'candidates')) + 1}"
        part["candidates"].append({
            "id": candidate_id,
            "value": raw["value"],
            "attempt_id": attempt_id,
            "statement_revision": revision,
            **({"revalidates": checked} if checked is not None else {}),
            "at": now,
        })
        return {"candidate_id": candidate_id, "part_id": part["id"], "state": "FOUND"}

    return record_result(record, part, operation, raw, revision, challenge, now)


def select_part(record, operation, raw):
    selected = raw.get("part_id")
    if selected is None:
        declared = [part for part in record["parts"] if part["id"] != "WHOLE"]
        if len(declared) != 1:
            raise WorkspaceError("ambiguous_part", "Specify the part ID explicitly.")
        return declared[0]
    if selected == "WHOLE" and (
        operation != "accept" or "candidate_id" in raw or "value" in raw
    ):
        raise WorkspaceError("invalid_input", "WHOLE requires a flagless authoritative confirmation.")
    for part in record["parts"]:
        if part["id"] == selected:
            return part
    if selected != "WHOLE":
        raise WorkspaceError("unknown_part", "Part ID is absent from this challenge.")
    part = empty_part({"id": "WHOLE", "required": False})
    record["parts"].append(part)
    return part


def record_result(record, part, operation, raw, revision, challenge, now):
    candidate_id = raw.get("candidate_id")
    active = effective_submissions(part)
    if part["confirmation"] or (candidate_id and any(entry["candidate_id"] == candidate_id for entry in active)):
        raise WorkspaceError("result_conflict", "A result is already recorded. Use an explicit correction.")
    if candidate_id:
        candidate = next((entry for entry in part["candidates"] if entry["id"] == candidate_id), None)
        if candidate is None:
            raise WorkspaceError("unknown_candidate", "Candidate ID is absent from this part.")
        if candidate.get("omitted"):
            raise WorkspaceError("omitted_candidate", "Record a new exact candidate before confirming a result.")
        if candidate["statement_revision"] != revision:
            raise WorkspaceError("stale_candidate", "Review the current inputs and revalidate the candidate first.")
    elif "value" in raw:
        if any(entry["value"] == raw["value"] for entry in part["candidates"]):
            raise WorkspaceError("duplicate_candidate", "Use the existing candidate ID or revalidate it first.")
        candidate_id = f"C{len(entries(record, 'candidates')) + 1}"
        part["candidates"].append({
            "id": candidate_id, "value": raw["value"], "attempt_id": raw["attempt_id"],
            "statement_revision": revision, "at": now, "manual": True,
        })
    return append_result(record, part, {
        "candidate_id": candidate_id, "result": "ACCEPTED" if operation == "accept" else "REJECTED",
        "attempt_id": raw.get("attempt_id"), "feedback": raw["feedback"], "at": now,
        "contribution": raw.get("contribution", "UNKNOWN"),
        "work_revision": revision, "observed_points": challenge.get("points"),
    })


def append_result(record, part, entry):
    submission_id = f"S{len(entries(record, 'submissions')) + 1}"
    part["submissions"].append({**entry, "id": submission_id})
    accepted = [item for item in effective_submissions(part) if item["result"] == "ACCEPTED"]
    if len(accepted) > 1:
        raise WorkspaceError("result_conflict", "Correct the current acceptance before accepting another result.")
    if accepted:
        result, = accepted
        part["confirmation"] = {
            "candidate_id": result["candidate_id"], "submission_id": result["id"], "at": result["at"],
            "contribution": result.get("contribution", "UNKNOWN"), "confirmed_by": "player",
        }
    else:
        part["confirmation"] = None
    return {"candidate_id": entry["candidate_id"], "submission_id": submission_id,
            "part_id": part["id"], "state": entry["result"]}


def correct_result(record, raw, now, challenge):
    for part in record["parts"]:
        previous = next((entry for entry in effective_submissions(part)
                         if entry["id"] == raw["supersedes"]), None)
        if previous is None:
            continue
        if previous["result"] == raw["result"] or (raw["result"] == "REJECTED" and previous["candidate_id"] is None):
            raise WorkspaceError("result_conflict", "Select a different, applicable result.")
        return append_result(record, part, {
            **previous, "supersedes": previous["id"], "result": raw["result"], "at": now,
            "feedback": raw["feedback"], "source": raw["source"],
            "observed_points": challenge.get("points"),
        })
    raise WorkspaceError("result_conflict", "Select a current result to correct.")


def change(root, challenge_id, operation, raw, practice=False):
    raw = mutation(operation, raw)
    if "consulted_solution" in raw and not practice:
        raise WorkspaceError("invalid_input", "Record solution consultation in practice only.")
    canonical = json.dumps([operation, raw], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    load_event(root)
    with writer_lock(root / ".ctf"):
        event = load_event(root)
        challenge = find_challenge(event, challenge_id)
        if practice:
            record = read_challenge(root, event, challenge_id, practice=True)
        else:
            record = read_live(root, event, challenge_id, read_finish(root, event))
        receipt = record["receipts"].get(raw["request_id"])
        if receipt is not None:
            if receipt["digest"] != digest:
                raise WorkspaceError("request_conflict", "Request ID already belongs to a different change.")
            return receipt["response"]
        require_live(root, event, correction=operation == "correct", practice=practice)
        if raw["expected_revision"] != record["revision"]:
            raise WorkspaceError("stale_revision", "Challenge changed. Refresh context before writing.")
        if raw.get("expected_event_revision", 1) != event["revision"]:
            raise WorkspaceError("stale_event_revision", "Event changed. Refresh context and pass the current event revision.")
        result = apply_change(record, operation, raw, work_revision(event, challenge_id), challenge)
        record["revision"] += 1
        response = {"challenge_id": challenge_id, "revision": record["revision"], **result}
        record["receipts"][raw["request_id"]] = {"digest": digest, "response": response}
        parent, directory, path = paths(root, challenge_id, practice)
        ensure_directory(parent, create=True)
        sync_directory(parent.parent)
        ensure_directory(directory, create=True)
        sync_directory(parent)
        if record["schema_version"] == 1:
            backup = path.with_name("flags.v1.backup.json")
            original = read_bytes(path)
            try:
                if read_bytes(backup) != original:
                    raise WorkspaceError("backup_conflict", "The previous schema backup differs from the record.")
            except FileNotFoundError:
                atomic_write(backup, original)
            record["schema_version"] = CHALLENGE_SCHEMA
        validate_record(record, event, challenge_id)
        write_record(path, record)
        return response
