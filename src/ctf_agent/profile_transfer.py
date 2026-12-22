"""Additive profile transfers with SQLite backups and pending lesson review."""

import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID, uuid5

from . import learning
from .installation import directories
from .models import CATEGORIES, CONTRIBUTIONS, event_patch, fields, integer
from .paths import profile_roots, reminder_preferences
from .storage import (
    WorkspaceError, atomic_write, read_bytes, read_record, regular_fd,
    sync_directory, write_record, writer_lock,
)
from .updates import digest


def require(valid):
    if not valid:
        raise WorkspaceError("invalid_profile", "Invalid portable profile data.")


def validate(data):
    fields(data, ("events", "lessons", "preferences"))
    prefs = data["preferences"]
    if prefs is not None:
        fields(prefs, ("schema_version", "reminder_minutes"))
        require(type(prefs["schema_version"]) is int and prefs["schema_version"] == 1)
        event_patch({"reminder_minutes": prefs["reminder_minutes"]})
    require(type(data["events"]) is dict and type(data["lessons"]) is list)
    for event_id, event in data["events"].items():
        require(str(UUID(event_id)) == event_id)
        fields(event, ("revision", "input", "rows"))
        require(0 < integer(event["revision"], "revision") < 2**63)
        require(re.fullmatch("[a-f0-9]{64}", event["input"]))
        require(type(event["rows"]) is dict and len(event["rows"]) <= 100)
        for key, row in event["rows"].items():
            require(str(UUID(key)) == key and type(row) is list and len(row) == 3)
            category, result, credit = row
            require(category in (*CATEGORIES, "other"))
            require(result in ("SOLVED", "PARTIAL", "UNSOLVED", "UNATTEMPTED"))
            require(credit == "" or all(item in CONTRIBUTIONS for item in credit.split(",")))
    seen = set()
    for lesson in data["lessons"]:
        fields(lesson, ("schema_version", "id", "event_id", "snapshot_revision", "supersedes",
                        "category", "issue", "recommendation", "confidence", "limitations"))
        require(type(lesson["schema_version"]) is int and lesson["schema_version"] == 1)
        uid = UUID(lesson["event_id"])
        require(str(uid) == lesson["event_id"] and lesson["id"] not in seen)
        seen.add(lesson["id"])
        require(integer(lesson["snapshot_revision"], "revision") > 0)
        template = next((value for key, value in learning.LESSONS.items()
                         if uuid5(uid, key).hex == lesson["id"]), None)
        require(template and all(lesson[k] == v for k, v in template.items() if k != "recommendation"))
        learning.checked_recommendation(lesson["recommendation"])
        require(type(lesson["supersedes"]) is list and len(lesson["supersedes"]) <= 5)
        require(all(learning.LESSON_ID.fullmatch(key) for key in lesson["supersedes"]))
    return data


@contextmanager
def database(path, write=False):
    try:
        directories(path.parent)
        os.close(regular_fd(path, os.O_RDONLY))
    except FileNotFoundError:
        if not write:
            yield None
            return
        os.close(regular_fd(path, os.O_CREAT | os.O_EXCL | os.O_RDWR))
    try:
        with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != learning.SCHEMA and not (version == 0 and path.stat().st_size == 0):
                raise WorkspaceError("unsupported_schema", "Use a compatible profile database reader.")
            if write:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    learning.create_tables(db)
                    db.execute("PRAGMA user_version = 1")
                    yield db
            else:
                db.execute("BEGIN")
                yield db if version else None
    except sqlite3.Error:
        raise WorkspaceError("profile_io", "Check the profile database and available space. Retry the same bundle.") from None


def export():
    roots = profile_roots()
    events = {}
    with database(roots["data"] / "aggregates.sqlite3") as db:
        if db is not None:
            for key, revision, fingerprint in db.execute("SELECT event_id, revision, input FROM event_totals"):
                events[key] = {"revision": revision, "input": fingerprint, "rows": {}}
            for key, uid, category, result, credit in db.execute(
                "SELECT event_id, challenge_uuid, category, outcome, contribution FROM contributions"
            ):
                events[key]["rows"][uid] = [category, result, credit]
    prefs = reminder_preferences()
    return validate({"preferences": prefs, "events": events, "lessons": learning.approved_lessons()})


def merge_events(root, events):
    path = root / "aggregates.sqlite3"
    backup = None
    with database(path) as source:
        if source is not None:
            backup = Path(tempfile.mkdtemp(prefix="before-import-", dir=root))
            os.close(regular_fd(backup / "aggregates.sqlite3", os.O_CREAT | os.O_EXCL | os.O_RDWR))
            with closing(sqlite3.connect(backup / "aggregates.sqlite3")) as copy:
                source.backup(copy)
            write_record(backup / "manifest.json", {
                "schema_version": 1, "database_schema": learning.SCHEMA, "added_events": sorted(events),
            })
            sync_directory(root)
    with database(path, write=True) as db:
        for key, event in events.items():
            db.execute("INSERT INTO event_totals VALUES (?, ?, ?)", (key, event["revision"], event["input"]))
            db.executemany("INSERT INTO contributions VALUES (?, ?, ?, ?, ?)",
                           [(key, uid, *row) for uid, row in event["rows"].items()])
    sync_directory(root)
    return str(backup) if backup else None


def restore(data, trust, apply):
    validate(data)
    roots = profile_roots()
    root = roots["data"]
    knowledge = learning.knowledge_dir()

    def plan(commit=False):
        local = export()
        conflicts = []
        additions = {}
        for key, event in data["events"].items():
            if key not in local["events"]:
                additions[key] = event
            elif local["events"][key] != event:
                conflicts.append(key)
        files = {}
        if data["preferences"] is not None:
            if local["preferences"] is None:
                files[roots["config"] / "preferences.json"] = data["preferences"]
            elif local["preferences"] != data["preferences"]:
                conflicts.append("preferences")
        for item in data["lessons"]:
            key = item["id"]
            target = knowledge / (key + ".md")
            try:
                directories(knowledge)
                if read_bytes(target) != learning.lesson_markdown(item):
                    conflicts.append(key)
                continue
            except FileNotFoundError:
                pass
            # Imported lessons cannot retire a local lesson.
            if trust:
                if any((knowledge / (old + ".md")).exists() for old in item["supersedes"]):
                    conflicts.append(key)
                else:
                    files[target] = item
            else:
                pending = root / "pending" / (digest(item) + ".json")
                try:
                    directories(pending.parent)
                    if read_record(pending, 1) != item:
                        conflicts.append(key)
                except FileNotFoundError:
                    files[pending] = item
        result = {"new_events": len(additions), "new_files": len(files), "conflicts": conflicts,
                  "lesson_mode": "trusted" if trust else "pending", "lesson_count": len(data["lessons"])}
        if commit:
            if conflicts:
                raise WorkspaceError("profile_conflict", "Inspect preview conflicts. Keep both profiles separate.")
            if additions or files:
                stage = Path(tempfile.mkdtemp(prefix="import-", dir=root))
                write_record(stage / "profile.json", data)
                sync_directory(root)
                try:
                    if additions:
                        result["backup"] = merge_events(root, additions)
                    for path, item in files.items():
                        directories(path.parent, create=True)
                        content = (learning.lesson_markdown(item) if path.suffix == ".md"
                                   else json.dumps(item, ensure_ascii=False).encode())
                        atomic_write(path, content, exclusive=True)
                except (OSError, WorkspaceError) as error:
                    code = error.code if isinstance(error, WorkspaceError) else "profile_io"
                    raise WorkspaceError(code, f"Retry the same bundle. Private recovery data remains in {stage.name}.") from None
                (stage / "profile.json").unlink()
                stage.rmdir()
        return result

    preview = plan()
    if not apply:
        return preview
    if preview["conflicts"]:
        raise WorkspaceError("profile_conflict", "Inspect preview conflicts. Keep both profiles separate.")
    directories(root, create=True)
    directories(knowledge, create=True)
    with writer_lock(root, wait=False), writer_lock(knowledge, wait=False):
        return plan(commit=True)
