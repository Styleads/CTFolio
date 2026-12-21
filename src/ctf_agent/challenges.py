"""Checkpoint and submission changes commit together in one challenge record."""

import hashlib
import json

from .events import find_challenge, load_event
from .models import mutation, utc_now
from .storage import WorkspaceError, ensure_directory, read_record, sync_directory, write_record, writer_lock

CHALLENGE_SCHEMA = 1


def paths(root, challenge_id):
    parent = root / "challenges"
    challenge = parent / challenge_id
    return parent, challenge, challenge / "flags.json"


def read_challenge(root, event, challenge_id):
    parent, directory, path = paths(root, challenge_id)
    try:
        ensure_directory(parent)
        ensure_directory(directory)
        record = read_record(path, CHALLENGE_SCHEMA)
    except FileNotFoundError:
        return {
            "schema_version": CHALLENGE_SCHEMA,
            "event_id": event["event_id"],
            "challenge_id": challenge_id,
            "revision": 0,
            "attempts": [],
            "checkpoints": [],
            "parts": [{"id": "P1", "required": True, "candidates": [], "submissions": [], "confirmation": None}],
            "receipts": {},
        }
    validate_record(record, event, challenge_id)
    return record


def indexed_ids(entries, prefix, *, padded=False):
    return [
        f"{prefix}{number:03d}" if padded else f"{prefix}{number}"
        for number in range(1, len(entries) + 1)
    ]


def validate_record(record, event, challenge_id):
    try:
        attempts = record["attempts"]
        checkpoints = record["checkpoints"]
        part, = record["parts"]
        candidates = part["candidates"]
        submissions = part["submissions"]
        receipts = record["receipts"]
        if (
            record["event_id"] != event["event_id"]
            or record["challenge_id"] != challenge_id
            or part["id"] != "P1"
            or part["required"] is not True
            or type(record["revision"]) is not int
            or type(receipts) is not dict
            or record["revision"] != len(receipts)
            or record["revision"] != len(attempts) + len(checkpoints) + len(candidates) + len(submissions)
        ):
            raise ValueError
        for entries, prefix in ((attempts, "A"), (checkpoints, "E"), (candidates, "C"), (submissions, "S")):
            if type(entries) is not list or [entry["id"] for entry in entries] != indexed_ids(
                entries, prefix, padded=prefix == "A"
            ):
                raise ValueError
        attempt_ids = {entry["id"] for entry in attempts}
        candidate_ids = {entry["id"] for entry in candidates}
        if any(entry["attempt_id"] not in attempt_ids for entry in checkpoints + candidates + submissions):
            raise ValueError
        for attempt in attempts:
            if type(attempt["client"]) is not str:
                raise ValueError
        for checkpoint in checkpoints:
            if type(checkpoint["summary"]) is not str or type(checkpoint["sources"]) is not list:
                raise ValueError
        if any(type(entry["value"]) is not str for entry in candidates):
            raise ValueError
        if any(
            entry["candidate_id"] not in candidate_ids or entry["result"] not in ("REJECTED", "ACCEPTED")
            for entry in submissions
        ) or len({entry["candidate_id"] for entry in submissions}) != len(submissions):
            raise ValueError
        accepted = [entry["candidate_id"] for entry in submissions if entry["result"] == "ACCEPTED"]
        confirmation = part["confirmation"]
        if accepted != ([] if confirmation is None else [confirmation["candidate_id"]]):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise WorkspaceError("corrupt_data", "Invalid challenge record.") from None


def outcome(record):
    if record["parts"][0]["confirmation"] is not None:
        return "SOLVED"
    return "UNSOLVED" if record["attempts"] else "UNATTEMPTED"


def context(root, challenge_id):
    event = load_event(root)
    challenge = find_challenge(event, challenge_id)
    record = read_challenge(root, event, challenge_id)
    part = record["parts"][0]
    statuses = {entry["candidate_id"]: entry["result"] for entry in part["submissions"]}
    return {
        "event_id": event["event_id"],
        "event_name": event["import"]["name"],
        "event_revision": event["revision"],
        "rules": event["import"]["rules"],
        "challenge": challenge,
        "revision": record["revision"],
        "outcome": outcome(record),
        "active_attempt": record["attempts"][-1] if record["attempts"] else None,
        "latest_checkpoint": record["checkpoints"][-1] if record["checkpoints"] else None,
        "candidates": [
            {"id": entry["id"], "state": statuses.get(entry["id"], "FOUND")}
            for entry in part["candidates"][-10:]
        ],
        "candidate_count": len(part["candidates"]),
    }


def apply_change(record, operation, raw):
    now = utc_now()
    part = record["parts"][0]
    if operation == "begin":
        if record["attempts"] and record["attempts"][-1]["client"] == raw["client"]:
            raise WorkspaceError("attempt_exists", "This client already owns the active attempt. Use context.")
        attempt_id = f"A{len(record['attempts']) + 1:03d}"
        record["attempts"].append({"id": attempt_id, "client": raw["client"], "at": now})
        return {"attempt_id": attempt_id}

    if not record["attempts"] or any(
        record["attempts"][-1][key] != raw[input_key]
        for key, input_key in (("id", "attempt_id"), ("client", "client"))
    ):
        raise WorkspaceError("attempt_conflict", "Use the active attempt or resume as a new client.")
    attempt_id = raw["attempt_id"]
    if operation == "checkpoint":
        evidence_id = f"E{len(record['checkpoints']) + 1}"
        record["checkpoints"].append({
            "id": evidence_id,
            "attempt_id": attempt_id,
            "at": now,
            "kind": raw["kind"],
            "summary": raw["summary"],
            "sources": raw["sources"],
        })
        return {"evidence_id": evidence_id}
    if operation == "candidate":
        if part["confirmation"] is not None:
            raise WorkspaceError("result_conflict", "This challenge already has a confirmed answer.")
        if any(entry["value"] == raw["value"] for entry in part["candidates"]):
            raise WorkspaceError("duplicate_candidate", "This exact candidate is already on record.")
        candidate_id = f"C{len(part['candidates']) + 1}"
        part["candidates"].append({
            "id": candidate_id,
            "value": raw["value"],
            "attempt_id": attempt_id,
            "statement_revision": 1,
            "at": now,
        })
        return {"candidate_id": candidate_id, "part_id": "P1", "state": "FOUND"}

    candidate_id = raw["candidate_id"]
    if not any(entry["id"] == candidate_id for entry in part["candidates"]):
        raise WorkspaceError("unknown_candidate", "Candidate ID is absent from this challenge.")
    if part["confirmation"] is not None or any(
        entry["candidate_id"] == candidate_id for entry in part["submissions"]
    ):
        raise WorkspaceError("result_conflict", "A submission result is already recorded for this answer or task.")
    result = "ACCEPTED" if operation == "accept" else "REJECTED"
    submission_id = f"S{len(part['submissions']) + 1}"
    part["submissions"].append({
        "id": submission_id,
        "candidate_id": candidate_id,
        "result": result,
        "attempt_id": attempt_id,
        "feedback": raw["feedback"],
        "at": now,
    })
    if operation == "accept":
        part["confirmation"] = {"candidate_id": candidate_id, "submission_id": submission_id, "at": now}
    return {"candidate_id": candidate_id, "submission_id": submission_id, "state": result}


def change(root, challenge_id, operation, raw):
    raw = mutation(operation, raw)
    canonical = json.dumps([operation, raw], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    load_event(root)
    with writer_lock(root / ".ctf"):
        event = load_event(root)
        find_challenge(event, challenge_id)
        record = read_challenge(root, event, challenge_id)
        receipt = record["receipts"].get(raw["request_id"])
        if receipt is not None:
            if receipt["digest"] != digest:
                raise WorkspaceError("request_conflict", "Request ID already belongs to a different change.")
            return receipt["response"]
        if raw["expected_revision"] != record["revision"]:
            raise WorkspaceError("stale_revision", "Challenge changed. Refresh context before writing.")
        result = apply_change(record, operation, raw)
        record["revision"] += 1
        response = {"challenge_id": challenge_id, "revision": record["revision"], **result}
        record["receipts"][raw["request_id"]] = {"digest": digest, "response": response}
        parent, directory, path = paths(root, challenge_id)
        ensure_directory(parent, create=True)
        sync_directory(root)
        ensure_directory(directory, create=True)
        sync_directory(parent)
        write_record(path, record)
        return response
