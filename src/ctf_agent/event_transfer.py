"""Project portable evidence and rebuild event-local views in a private sibling."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID

from . import challenges, events, reports
from .finish_state import read_finish
from .models import (
    BLOCKERS, CLIENT, fields, identifier, integer, proposal, rule_status, string, timestamp,
)
from .storage import (
    WorkspaceError, atomic_write, ensure_directory, reader_lock, regular_fd, sync_directory, write_record,
)
from .updates import digest

OMITTED = "Omitted in transfer"


def require(condition):
    if not condition:
        raise WorkspaceError("invalid_event", "Invalid or inconsistent portable event records.")


def select(record, keys):
    return {key: record[key] for key in keys.split() if key in record}


def portable_marker(event, text, files):
    current = events.current(event)
    state = select(current, "baseline starts_at ends_at score_policy score_adjustment reminder_minutes")
    state.update(name=current["name"] if text else "Transferred event", challenges=[],
                 rules={key: rule_status(value) for key, value in current["rules"].items()},
                 source={"label": "Transfer", "text": OMITTED})
    if current.get("official_score"):
        state["official_score"] = {**current["official_score"], "source": OMITTED}
    hints, receipts = {}, {}
    for item in current["challenges"]:
        key = item["id"]
        task = select(item, "id points parts dependencies effort_minutes")
        task.update(title=key, category=reports.category(item),
                    rules={k: rule_status(v) for k, v in item.get("rules", {}).items()})
        if text:
            task.update(select(item, "title statement"))
        if files:
            task.update(select(item, "attachments"))
        if item.get("hints"):
            task["hints"] = []
            for number, hint in enumerate(item["hints"], 1):
                hints[key, hint["id"]] = f"H{number}"
                task["hints"].append({"id": f"H{number}", "cost": hint.get("cost")})
        state["challenges"].append(task)
    extended = not 1 <= len(state["challenges"]) <= 100
    state = proposal(state, extended=extended)
    marker = {
        "schema_version": 3 if extended else 2, "event_id": str(UUID(event["event_id"])), "revision": event["revision"],
        "created_at": timestamp(event["created_at"], "creation"), "import": state,
        "current": state, "updates": [], "work_revisions": {}, "attachments": {}, "hint_purchases": {},
    }
    # Preserve revision numbers without copying organizer messages, paths or request IDs.
    for number, update in enumerate(event.get("updates", []), 2):
        source = update["response"]
        stale = source["stale_challenges"]
        response = {"event_id": marker["event_id"], "revision": number, "stale_challenges": stale, "applied": True}
        scopes = []
        if files and "attachment" in source:
            info = select(source["attachment"], "name version size sha256 registered_at")
            key = update["scopes"][0].split("/")[0]
            marker["attachments"].setdefault(key, {}).setdefault(info["name"], []).append(info)
            scopes.append(f"{key}/attachments/{info['name']}")
            response["attachment"] = info
        else:
            changes = []
            for delta in source.get("changes", []):
                if "/purchases/" in delta["scope"]:
                    purchase = select(delta["after"], "receipt_id hint_id challenge_id cost")
                    receipt = receipts.setdefault(purchase["receipt_id"], f"R{len(receipts) + 1}")
                    purchase["receipt_id"] = receipt
                    purchase["hint_id"] = hints[purchase["challenge_id"], purchase["hint_id"]]
                    before = marker["hint_purchases"].get(receipt)
                    marker["hint_purchases"][receipt] = purchase
                    scope = f"{purchase['challenge_id']}/purchases/{receipt}"
                    scopes.append(scope)
                    changes.append({"scope": scope, "before": before, "after": purchase})
            response["changes"] = changes
        marker["work_revisions"].update(dict.fromkeys(stale, number))
        marker["updates"].append({
            "revision": number, "request_id": f"transfer-{number}", "request_digest": digest(response),
            "at": timestamp(update["at"], "update"), "scopes": scopes, "response": response,
        })
    return marker


def portable_record(record, flags, text):
    result = select(record, "event_id challenge_id revision")
    result.update(schema_version=challenges.CHALLENGE_SCHEMA, attempts=[], checkpoints=[], parts=[],
                  receipts={f"transfer-{i}": {"digest": None} for i in range(record["revision"])})
    for attempt in record["attempts"]:
        result["attempts"].append({"id": attempt["id"], "at": timestamp(attempt["at"], "attempt"),
                                   "client": identifier(attempt["client"], "client", CLIENT) if text else "transfer"})
    for entry in record["checkpoints"]:
        if "work_revision" in entry:
            integer(entry["work_revision"], "work revision")
        if "consulted_solution" in entry:
            require(type(entry["consulted_solution"]) is bool)
        note = select(entry, "id attempt_id kind work_revision consulted_solution")
        note["at"] = timestamp(entry["at"], "checkpoint")
        note.update(summary=entry["summary"] if text else OMITTED, sources=entry["sources"] if text else [])
        require(entry.get("blocker_code") in (None, *BLOCKERS))
        require(entry.get("work_state") in (None, "WAITING_USER", "BLOCKED", "PARKED", "IN_PROGRESS"))
        require(entry.get("label") in (None, "OBSERVED", "VERIFIED", "INFERRED", "HYPOTHESIS", "REJECTED"))
        note.update(select(entry, "work_state blocker_code label"))
        result["checkpoints"].append(note)
    for part in record["parts"]:
        exported = challenges.empty_part(select(part, "id required requires points"))
        for candidate in part["candidates"]:
            if "manual" in candidate:
                require(candidate["manual"] is True)
            if "revalidates" in candidate:
                require(re.fullmatch("C[1-9][0-9]*", candidate["revalidates"]))
            item = select(candidate, "id attempt_id statement_revision manual revalidates")
            item["at"] = timestamp(candidate["at"], "candidate")
            if flags and not candidate.get("omitted"):
                item["value"] = string(candidate["value"], "candidate", 1000)
            else:
                result["schema_version"] = challenges.OMITTED_SCHEMA
                item.update(value="", omitted=True)
            exported["candidates"].append(item)
        for sub in part["submissions"]:
            item = select(sub, "id attempt_id candidate_id contribution result work_revision observed_points supersedes")
            if "work_revision" in item:
                integer(item["work_revision"], "work revision")
            item.update(at=timestamp(sub["at"], "submission"),
                        feedback=string(sub["feedback"], "feedback", 1000) if text else OMITTED)
            if "supersedes" in item:
                item["source"] = string(sub["source"], "source", 1000) if text else OMITTED
            if item.get("observed_points") is not None:
                integer(item["observed_points"], "points")
            exported["submissions"].append(item)
        if part["confirmation"]:
            confirmed = select(part["confirmation"], "candidate_id submission_id contribution")
            confirmed.update(at=timestamp(part["confirmation"]["at"], "confirmation"), confirmed_by="player")
            exported["confirmation"] = confirmed
        result["parts"].append(exported)
    return result


def attachment_index(event):
    index = {}
    for names in event["attachments"].values():
        for versions in names.values():
            for item in versions:
                sha = item["sha256"]
                require(re.fullmatch("[0-9a-f]{64}", sha))
                size = integer(item["size"], "attachment size")
                require(size <= 64 << 20 and index.setdefault("attachments/" + sha, size) == size)
    require(len(index) <= 512 and sum(index.values()) <= 128 << 20)
    return index


def summary(payload, blobs):
    return {"challenges": len(payload["live"]), "closed": bool(payload["snapshots"]),
            "includes": payload["includes"], "attachments": len(blobs),
            "destination": "fresh event directory",
            "candidates": sum(len(challenges.entries(record, "candidates"))
                              for mode in ("live", "practice") for record in payload[mode].values())}


def export(root, args):
    events.load_event(root)
    with reader_lock(root / ".ctf"):
        event = events.load_event(root)
        state = read_finish(root, event)
        if state and not state["snapshots"]:
            raise WorkspaceError("finish_pending", "Complete finish before transferring this event.")
        flags, files, text = args.include_flags, args.include_files, args.include_text
        marker = portable_marker(event, text, files)
        payload = {"marker": marker, "live": {}, "practice": {}, "snapshots": [], "writeups": {},
                   "includes": {"flags": flags, "files": files, "text": text}}
        answers = []
        for item in events.current(event)["challenges"]:
            key = item["id"]
            rules = events.rules_for(event, item)
            if (flags or files or text) and rules.get("private_reporting") != "allowed":
                raise WorkspaceError("action_denied", "Private selections require allowed private reporting for every task.")
            if text:
                narrative, issues = reports.read_narrative(root, key)
                if issues:
                    raise WorkspaceError("writeup_unavailable", "Check player writeups before including private text.")
                if narrative is not None:
                    payload["writeups"][key] = narrative
            for mode in ("live", "practice"):
                if mode == "practice" and not state:
                    continue
                record = (challenges.read_live(root, event, key, state) if mode == "live"
                          else challenges.read_challenge(root, event, key, practice=True))
                answers.extend(c["value"] for c in challenges.entries(record, "candidates") if c["value"])
                payload[mode][key] = portable_record(record, flags, text)
        if state:
            prior = state["snapshots"][-1]
            revisions = {k: v["revision"] for k, v in payload["live"].items()}
            if prior["input"] != digest([event["revision"], revisions]):
                raise WorkspaceError("finish_pending", "Restore missing records and rerun finish before export.")
            payload["snapshots"] = [
                select(s, "revision cutoff recorded_at event_revision challenge_revisions input") for s in state["snapshots"]
            ]
        blobs = {}
        for name, size in attachment_index(marker).items():
            ensure_directory(root / ".ctf" / "attachments")
            with os.fdopen(regular_fd(root / ".ctf" / name, os.O_RDONLY), "rb") as stream:
                content = stream.read(size + 1)
            require(len(content) == size and hashlib.sha256(content).hexdigest() == name.split("/")[1])
            blobs[name] = content
        if not flags and answers:
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            for value in set(answers):
                if json.dumps(value, ensure_ascii=False)[1:-1] in raw or any(value.encode() in b for b in blobs.values()):
                    raise WorkspaceError("private_collision", "Candidate overlaps selected data. Remove private selections or review the source.")
        return payload, blobs, summary(payload, blobs)


def stage(root, data, blobs):
    fields(data, ("marker", "live", "practice", "snapshots", "includes", "writeups"))
    options = fields(data["includes"], ("flags", "files", "text"))
    require(all(type(v) is bool for v in options.values()))
    directory = root / ".ctf"
    ensure_directory(directory, create=True)
    write_record(directory / "event.json", data["marker"])
    event = events.load_event(root)
    require(event == portable_marker(event, options["text"], options["files"]))
    if any(options.values()):
        require(all(events.rules_for(event, item).get("private_reporting") == "allowed"
                    for item in events.current(event)["challenges"]))
    require(attachment_index(event) == {k: len(v) for k, v in blobs.items()})
    for name, content in blobs.items():
        ensure_directory(directory / "attachments", create=True)
        atomic_write(directory / name, content)
    ids = {item["id"] for item in events.current(event)["challenges"]}
    require(type(data["writeups"]) is dict and set(data["writeups"]) <= ids)
    for key, narrative in data["writeups"].items():
        require(options["text"] and len(narrative.encode()) <= 256 * 1024)
        parent, folder, _ = challenges.paths(root, key)
        ensure_directory(parent, create=True)
        ensure_directory(folder, create=True)
        atomic_write(folder / "writeup.md", narrative.encode())
        sync_directory(parent)
    snapshots = data["snapshots"]
    require(type(snapshots) is list)
    for mode in ("live", "practice"):
        require(type(data[mode]) is dict and set(data[mode]) == (ids if mode == "live" or snapshots else set()))
        for key, record in data[mode].items():
            if record["schema_version"] not in (challenges.CHALLENGE_SCHEMA, challenges.OMITTED_SCHEMA):
                raise WorkspaceError("unsupported_schema", "Use a compatible challenge reader.")
            challenges.validate_record(record, event, key)
            require(record == portable_record(record, options["flags"], options["text"]))
            if record["revision"]:
                parent, folder, path = challenges.paths(root, key, mode == "practice")
                ensure_directory(parent, create=True)
                ensure_directory(folder, create=True)
                write_record(path, record)
                sync_directory(parent)
    if snapshots:
        for snapshot in snapshots:
            fields(snapshot, ("revision", "cutoff", "recorded_at", "event_revision", "challenge_revisions", "input"))
            require(set(snapshot["challenge_revisions"]) <= ids)
            require(snapshot["input"] == digest([snapshot["event_revision"], snapshot["challenge_revisions"]]))
            snapshot.update(rows=[], score={}, proposals=[], transferred=True)
        revisions = {k: v["revision"] for k, v in data["live"].items()}
        require(snapshots[-1]["input"] == digest([event["revision"], revisions]))
        state = {"schema_version": 1, "event_id": event["event_id"], "cutoff": snapshots[-1]["cutoff"],
                 "snapshots": snapshots}
        write_record(directory / "finish.json", state)
        read_finish(root, event)
        reports.finish(root, restoring=True)
    elif rule_status(events.current(event)["rules"]["private_reporting"]) == "allowed":
        reports.finish(root, draft=True)
    else:
        os.close(regular_fd(directory / "event.lock", os.O_CREAT | os.O_RDWR))
    sync_directory(directory)
    sync_directory(root)


def restore(target, payload, blobs, apply):
    with tempfile.TemporaryDirectory(prefix=".ctfolio-", dir=target.parent if apply else None) as name:
        root = Path(name)
        stage(root, payload, blobs)
        result = summary(payload, blobs)
        if apply:
            if target.exists() or target.is_symlink():
                raise WorkspaceError("destination_exists", "Choose a new event directory.")
            os.rename(root, target)
            sync_directory(target.parent)
        return result
