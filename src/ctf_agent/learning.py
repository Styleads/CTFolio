"""Reviewed local lessons and minimal, revision-keyed profile aggregates."""

import json
import os
import re
import sqlite3
from contextlib import closing
from uuid import UUID, uuid5

from .installation import directories
from .models import CATEGORIES, CONTRIBUTIONS, fields, invalid, list_of, string
from .paths import profile_roots
from .storage import (
    WorkspaceError, atomic_write, parse_json, read_bytes, read_record, regular_fd, sync_directory, write_record, writer_lock,
)
from .updates import digest

LESSONS = {
    "separate-feedback": {
        "category": "verification", "issue": "A candidate was rejected.",
        "recommendation": "Record platform feedback separately from confidence in the underlying evidence.",
        "confidence": "medium", "limitations": "A rejection may leave the cause unresolved.",
    },
    "checkpoint-handoff": {
        "category": "handoff", "issue": "A challenge had more than one attempt.",
        "recommendation": "Save the latest verified finding and the next permitted action before handing off.",
        "confidence": "medium", "limitations": "A checkpoint cannot recover changes made after it was saved.",
    },
    "record-blockers": {
        "category": "planning", "issue": "A checkpoint recorded a blocker.",
        "recommendation": "Record the missing prerequisite and who can resolve it before parking a task.",
        "confidence": "medium", "limitations": "Some blockers require clarification from the organizer.",
    },
}
LESSON_ID = re.compile(r"[0-9a-f]{32}")
SCHEMA = 1


def create_tables(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS event_totals (
        event_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, input TEXT NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS contributions (
        event_id TEXT NOT NULL, challenge_uuid TEXT NOT NULL, category TEXT NOT NULL,
        outcome TEXT NOT NULL, contribution TEXT NOT NULL,
        PRIMARY KEY (event_id, challenge_uuid)
    )""")


def sync_aggregates(event_id, snapshot):
    contributions = []
    for row in snapshot["rows"]:
        if "outcome" not in row or row["outcome"] == "UNVERIFIED":
            continue
        if (row.get("category") not in (*CATEGORIES, "other")
                or row["outcome"] not in ("SOLVED", "PARTIAL", "UNSOLVED", "UNATTEMPTED")
                or not isinstance(row.get("contribution"), list)
                or any(label not in CONTRIBUTIONS for label in row["contribution"])):
            raise WorkspaceError("corrupt_data", "Invalid profile labels in event snapshot.")
        contributions.append((
            event_id, str(uuid5(UUID(event_id), row["id"])), row["category"],
            row["outcome"], ",".join(row["contribution"]),
        ))
    fingerprint = digest([snapshot["input"], sorted(contributions)])
    directory = profile_roots()["data"]
    directories(directory, create=True)
    with writer_lock(directory):
        path = directory / "aggregates.sqlite3"
        os.close(regular_fd(path, os.O_CREAT | os.O_RDWR))
        try:
            with closing(sqlite3.connect(path)) as connection, connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, SCHEMA):
                    raise WorkspaceError("unsupported_schema", "A compatible profile reader is required.")
                create_tables(connection)
                prior = connection.execute(
                    "SELECT revision, input FROM event_totals WHERE event_id = ?", (event_id,)
                ).fetchone()
                revision = snapshot["revision"]
                if prior and prior[0] >= revision:
                    if prior[0] == revision and prior[1] != fingerprint:
                        raise WorkspaceError("profile_conflict", "This event revision has a different profile snapshot.")
                    return
                connection.execute("DELETE FROM contributions WHERE event_id = ?", (event_id,))
                connection.executemany("INSERT INTO contributions VALUES (?, ?, ?, ?, ?)", contributions)
                connection.execute(
                    "INSERT INTO event_totals VALUES (?, ?, ?) ON CONFLICT(event_id) DO UPDATE SET "
                    "revision = excluded.revision, input = excluded.input",
                    (event_id, revision, fingerprint),
                )
                connection.execute("PRAGMA user_version = 1")
            sync_directory(directory)
        except sqlite3.Error:
            raise WorkspaceError("profile_io", "Could not update the local aggregates database.") from None


def knowledge_dir():
    return profile_roots()["data"] / "knowledge"


def lesson_markdown(lesson):
    metadata = json.dumps(lesson, ensure_ascii=True).replace("--", r"\u002d\u002d")
    return f"<!-- {metadata} -->\n\n    {lesson['recommendation']}\n".encode("utf-8")


def approved_lessons():
    root = knowledge_dir()
    try:
        directories(root)
    except FileNotFoundError:
        return []
    lessons = []
    for path in sorted(root.glob("*.md")):
        if not LESSON_ID.fullmatch(path.stem):
            continue
        try:
            raw = read_bytes(path)
            first, _, _ = raw.partition(b"\n")
            if not first.startswith(b"<!-- ") or not first.endswith(b" -->"):
                continue
            lesson = parse_json(first[5:-4], "corrupt_data")
            if (lesson["schema_version"] == SCHEMA and lesson["id"] == path.stem
                    and all(isinstance(lesson[key], str) for key in ("issue", "category", "recommendation"))
                    and isinstance(lesson["supersedes"], list)
                    and all(isinstance(key, str) and LESSON_ID.fullmatch(key) for key in lesson["supersedes"])
                    and raw == lesson_markdown(lesson)):
                lessons.append(lesson)
        except (KeyError, TypeError, OSError, WorkspaceError):
            continue
    superseded = {key for lesson in lessons for key in lesson["supersedes"]}
    return [lesson for lesson in lessons if lesson["id"] not in superseded]


def search(query=None):
    terms = set((query or "").casefold().split())
    results = []
    for item in approved_lessons():
        text = " ".join((item["category"], item["recommendation"], item["issue"])).casefold()
        matches = sum(term in text for term in terms)
        if not terms or matches:
            results.append((matches, item))
    results.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [item for _, item in results[:5]]


def proposals(snapshot, decisions):
    source = {"snapshot_revision": snapshot["revision"]}
    return [
        {"id": key, "source": source, **LESSONS[key], "decision": decisions.get(key, {}).get("decision", "pending")}
        for key in snapshot["proposals"]
    ]


def checked_recommendation(value, known_answers=()):
    recommendation = string(value, "recommendation", 400)
    if (
        any(ord(char) < 32 for char in recommendation)
        or re.search(r"https?://|[/\\`]|\{[^}]*\}|[\w.+-]+@[\w.-]+", recommendation)
        or any(value.strip() and value.strip() in recommendation for value in known_answers)
    ):
        invalid("Use a reusable sentence with all private details removed.")
    return recommendation


def decide(root, event, snapshot, raw, known_answers):
    path = root / ".ctf" / "lessons.json"
    try:
        record = read_record(path, SCHEMA)
    except FileNotFoundError:
        record = {"schema_version": SCHEMA, "decisions": {}}
    decisions = record["decisions"]
    if raw is None:
        return {"proposals": proposals(snapshot, decisions)}
    fields(raw, ("proposal", "decision", "expected_snapshot"), ("reviewed", "recommendation", "supersedes"))
    key = raw["proposal"]
    if key not in snapshot["proposals"] or raw["expected_snapshot"] != snapshot["revision"]:
        raise WorkspaceError("stale_revision", "Read the current lesson proposals before recording a decision.")
    decision = raw["decision"]
    if decision not in ("approve", "reject"):
        invalid("Choose approve or reject.")
    receipt = digest(raw)
    previous = decisions.get(key)
    if previous:
        if previous["receipt"] == receipt:
            return previous
        raise WorkspaceError("lesson_conflict", "This proposal already has a recorded decision.")
    entry = {"decision": decision, "receipt": receipt}
    if decision == "approve":
        if raw.get("reviewed") is not True:
            raise WorkspaceError("confirmation_required", "Approve only a player-reviewed reusable lesson.")
        recommendation = checked_recommendation(raw.get("recommendation", LESSONS[key]["recommendation"]), known_answers)

        def valid_id(value):
            if not isinstance(value, str) or not LESSON_ID.fullmatch(value):
                invalid("Invalid superseded lesson ID.")
            return value

        supersedes = list_of(raw.get("supersedes", []), "superseded lessons", valid_id, limit=5)
        lesson_id = uuid5(UUID(event["event_id"]), key).hex
        lesson = {
            "schema_version": SCHEMA, "id": lesson_id, "event_id": event["event_id"],
            "snapshot_revision": snapshot["revision"], **LESSONS[key],
            "recommendation": recommendation, "supersedes": supersedes,
        }
        directory = knowledge_dir()
        directories(directory, create=True)
        with writer_lock(directory):
            target = directory / f"{lesson_id}.md"
            payload = lesson_markdown(lesson)
            try:
                existing = read_bytes(target)
            except FileNotFoundError:
                active = {item["id"] for item in approved_lessons()}
                if not set(supersedes) <= active:
                    raise WorkspaceError("lesson_conflict", "Select current approved lessons to supersede.")
                atomic_write(target, payload)
            else:
                if existing != payload:
                    raise WorkspaceError("lesson_conflict", "An existing approved lesson has different content.")
        entry["lesson_id"] = lesson_id
    elif set(raw) - {"proposal", "decision", "expected_snapshot"}:
        invalid("Rejection takes only the proposal, snapshot, and decision.")
    decisions[key] = entry
    write_record(path, record)
    return entry
