import os
from pathlib import Path

import pytest

from ctf_agent import challenges, events, reports, storage


@pytest.fixture
def event(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "isolated-profile"))
    events.initialize(tmp_path, {
        "name": "Paper Trail", "source": {"label": "brief", "text": "A sample"},
        "rules": {"private_reporting": "allowed"},
        "challenges": [{"id": "MISC-001", "title": "[x](https://example.invalid)",
                        "category": "misc", "statement": "<img src=remote>\n```"}],
    })
    return tmp_path


def test_atomic_replace_interruption_keeps_committed_checkpoint(event, monkeypatch):
    challenges.change(event, "MISC-001", "begin", {
        "request_id": "first", "expected_revision": 0, "client": "manual",
    })
    payload = {
        "request_id": "save", "expected_revision": 1, "client": "manual", "attempt_id": "A001",
        "kind": "observation", "summary": "A saved note.",
    }
    real_replace = os.replace

    def interrupted(source, target):
        if Path(target).name == "flags.json":
            raise OSError("simulated interruption")
        real_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", interrupted)
        with pytest.raises(OSError):
            challenges.change(event, "MISC-001", "checkpoint", payload)
    assert challenges.context(event, "MISC-001")["latest_checkpoint"] is None
    assert not list((event / "challenges" / "MISC-001").glob("*.tmp"))
    result = challenges.change(event, "MISC-001", "checkpoint", payload)
    assert challenges.change(event, "MISC-001", "checkpoint", payload) == result


def test_report_failed_replacement_preserves_previous_and_recovers(event, monkeypatch):
    reports.finish(event, draft=True)
    path = event / "walkthrough.md"
    original = path.read_bytes()
    assert b"    <img src=remote>" in original
    assert b"\\[x\\]" in original
    challenges.change(event, "MISC-001", "begin", {
        "request_id": "first", "expected_revision": 0, "client": "manual",
    })
    with monkeypatch.context() as patch:
        def interrupted(source, target):
            raise OSError("simulated interrupted generation")
        patch.setattr(storage.os, "replace", interrupted)
        with pytest.raises(OSError):
            reports.finish(event, draft=True)
    assert path.read_bytes() == original
    reports.finish(event, draft=True)
    assert b"Outcome **UNSOLVED**" in path.read_bytes()


def test_profile_roots_and_incompatible_inventory(tmp_path, monkeypatch):
    from ctf_agent.paths import inventory, profile_roots

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    monkeypatch.setenv("XDG_STATE_HOME", "relative/ignored")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "custom"))
    roots = profile_roots()
    assert roots == {
        "config": tmp_path / ".config/ctf-agent",
        "data": tmp_path / "custom/ctf-agent",
        "state": tmp_path / ".local/state/ctf-agent",
    }
    assert inventory()[1][0]["code"] == "inventory_missing"
    assert not roots["state"].exists()
    roots["state"].mkdir(parents=True, mode=0o700)
    state = roots["state"] / "tools.json"
    state.write_text('{"schema_version":2,"tools":[]}')
    before = state.read_bytes()
    tools, warnings = inventory()
    assert tools is None and warnings[0]["code"] == "unsupported_schema"
    assert state.read_bytes() == before


def test_upgrade_preserves_legacy_marker_until_first_committed_edit(event, monkeypatch):
    from ctf_agent import updates

    marker = event / ".ctf" / "event.json"
    existing = events.load_event(event)
    legacy = {key: existing[key] for key in ("event_id", "revision", "created_at", "import")}
    legacy.update({"schema_version": 1, "compatible_extra": "Keep this value"})
    storage.write_record(marker, legacy)
    legacy_bytes = marker.read_bytes()
    challenges.change(event, "MISC-001", "begin", {
        "request_id": "legacy-start", "expected_revision": 0, "client": "manual",
    })
    updated = {
        "request_id": "upgrade", "expected_revision": 1,
        "source": {"label": "Announcement", "text": "The name has changed."},
        "changes": [{"kind": "event", "set": {"name": "Revised Paper Trail"}}],
    }
    backup = marker.with_name("event.v1.backup.json")
    assert updates.update(event, updated)["revision"] == 2
    assert marker.read_bytes() == legacy_bytes and not backup.exists()

    def out_of_space(path, content):
        raise OSError("simulated backup space failure")

    with monkeypatch.context() as patch:
        patch.setattr(events, "atomic_write", out_of_space)
        with pytest.raises(OSError):
            updates.update(event, updated, apply=True)
    assert not backup.exists() and marker.read_bytes() == legacy_bytes

    original_replace = os.replace

    def interruption(source, target):
        if Path(target) == marker:
            raise OSError("simulated migration interruption")
        original_replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", interruption)
        with pytest.raises(OSError):
            updates.update(event, updated, apply=True)
    assert marker.read_bytes() == backup.read_bytes() == legacy_bytes
    result = updates.update(event, updated, apply=True)
    assert updates.update(event, updated, apply=True) == result
    migrated = events.load_event(event)
    assert migrated["schema_version"] == 2
    assert migrated["event_id"] == legacy["event_id"]
    assert migrated["import"] == legacy["import"]
    assert migrated["compatible_extra"] == legacy["compatible_extra"]
    assert backup.stat().st_mode & 0o777 == 0o600
    assert challenges.context(event, "MISC-001")["active_attempt"]["id"] == "A001"


def test_attachment_copy_before_commit_is_safe_to_retry(event, monkeypatch):
    from ctf_agent import attachments

    inbox = event / "challenges" / "MISC-001" / "files"
    inbox.mkdir(parents=True)
    (inbox / "paper.txt").write_text("harmless attachment")
    original_replace = os.replace

    def interruption(source, target):
        if Path(target).name == "event.json":
            raise OSError("simulated interruption before attachment registration")
        original_replace(source, target)

    payload = {"request_id": "paper", "name": "paper.txt", "expected_revision": 1}
    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", interruption)
        with pytest.raises(OSError):
            attachments.register(event, "MISC-001", payload, apply=True)
    assert not attachments.list_attachments(events.load_event(event), "MISC-001")
    originals = event / ".ctf" / "attachments"
    blob, = originals.iterdir()
    assert blob.read_text() == "harmless attachment"
    registered = attachments.register(event, "MISC-001", payload, apply=True)
    assert registered["attachment"]["version"] == 1
    assert attachments.register(event, "MISC-001", payload, apply=True) == registered
    (inbox / "paper-alias.txt").write_text("harmless attachment")
    second = attachments.register(event, "MISC-001", {
        "request_id": "paper-alias", "name": "paper-alias.txt", "expected_revision": 2,
    }, apply=True)
    assert second["attachment"]["sha256"] == registered["attachment"]["sha256"]
    assert list(originals.iterdir()) == [blob]


def test_unchanged_attachment_restores_missing_original_and_rejects_damage(event):
    from ctf_agent import attachments

    inbox = event / "challenges" / "MISC-001" / "files"
    inbox.mkdir(parents=True)
    (inbox / "note").write_bytes(b"original")
    first = {"request_id": "one", "name": "note", "expected_revision": 1}
    saved = attachments.register(event, "MISC-001", first, apply=True)
    blob = event / ".ctf" / "attachments" / saved["attachment"]["sha256"]
    blob.unlink()
    repeat = {**first, "request_id": "two", "expected_revision": 2}
    attachments.register(event, "MISC-001", repeat)
    assert not blob.exists()
    assert attachments.register(event, "MISC-001", repeat, apply=True)["revision"] == 2
    assert blob.read_bytes() == b"original"
    blob.write_bytes(b"damaged")
    with pytest.raises(storage.WorkspaceError) as error:
        attachments.register(event, "MISC-001", repeat, apply=True)
    assert error.value.code == "corrupt_attachment"
    assert blob.read_bytes() == b"damaged"


def test_challenge_schema_upgrade_preserves_old_record_on_interruption(event, monkeypatch):
    path = event / "challenges" / "MISC-001" / "flags.json"
    start = {"request_id": "start-v1", "expected_revision": 0, "client": "manual"}
    original_reply = challenges.change(event, "MISC-001", "begin", start)
    legacy = storage.read_record(path, 2)
    legacy["schema_version"] = 1
    storage.write_record(path, legacy)
    before = path.read_bytes()
    backup = path.with_name("flags.v1.backup.json")
    assert challenges.change(event, "MISC-001", "begin", start) == original_reply
    assert not backup.exists()
    checkpoint = {"request_id": "new", "expected_revision": 1, "client": "manual", "attempt_id": "A001",
                  "kind": "observation", "summary": "A new finding."}

    def interrupted(*args):
        raise OSError("interrupted record replacement")

    with monkeypatch.context() as patch:
        patch.setattr(challenges, "write_record", interrupted)
        with pytest.raises(OSError):
            challenges.change(event, "MISC-001", "checkpoint", checkpoint)
    assert path.read_bytes() == backup.read_bytes() == before
    result = challenges.change(event, "MISC-001", "checkpoint", checkpoint)
    assert result == challenges.change(event, "MISC-001", "checkpoint", checkpoint)
    assert storage.read_record(path, 2)["revision"] == 2
    assert backup.read_bytes() == before


def test_finish_reuses_sections_after_interruption_and_retries_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "profile"))
    root = tmp_path / "event"
    root.mkdir()
    events.initialize(root, {
        "name": "Many paper tasks", "source": {"label": "Fixture", "text": "Synthetic tasks."},
        "rules": {"private_reporting": "allowed"},
        "challenges": [{"id": f"MISC-{i:03d}", "title": "Duplicate title", "statement": "Read the paper."}
                       for i in range(1, 61)],
    })
    original_write = reports.atomic_write
    writes = []

    def interrupt_after_two(path, data):
        if path.parent.name == "sections":
            if len(writes) == 2:
                raise OSError("simulated failure")
            writes.append(path)
        original_write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(reports, "atomic_write", interrupt_after_two)
        with pytest.raises(OSError):
            reports.finish(root)
    prior = {path: path.stat().st_mtime_ns for path in writes}
    state = storage.read_record(root / ".ctf" / "finish.json", 1)
    assert not state["snapshots"]
    assert not (root / "walkthrough.md").exists()

    def profile_unavailable(*args):
        raise OSError("simulated profile failure")

    with monkeypatch.context() as patch:
        patch.setattr(reports, "sync_aggregates", profile_unavailable)
        finished = reports.finish(root)
    assert finished["profile_sync"] == "pending"
    assert finished["cutoff"] == state["cutoff"]
    assert all(path.stat().st_mtime_ns == mtime for path, mtime in prior.items())
    path = root / "walkthrough.md"
    assert path.read_text().count("\n## MISC-") == 60
    report_mtime = path.stat().st_mtime_ns
    assert reports.finish(root)["profile_sync"] == "synced"
    assert path.stat().st_mtime_ns == report_mtime


def test_finish_refuses_active_writer_and_preserves_damaged_challenge(event):
    with storage.writer_lock(event / ".ctf"):
        with pytest.raises(storage.WorkspaceError) as error:
            reports.finish(event)
    assert error.value.code == "writer_busy"
    assert not (event / ".ctf" / "finish.json").exists()
    challenges.change(event, "MISC-001", "begin", {
        "request_id": "start", "expected_revision": 0, "client": "manual",
    })
    flags = event / "challenges" / "MISC-001" / "flags.json"
    flags.write_bytes(b"interrupted manual edit")
    result = reports.finish(event)
    assert result["incomplete"]
    assert b"Outcome **UNVERIFIED**" in (event / "walkthrough.md").read_bytes()
    assert flags.read_bytes() == b"interrupted manual edit"


def test_finish_preserves_snapshot_and_profile_when_live_record_is_lost(event):
    import sqlite3

    start = {"request_id": "first", "expected_revision": 0, "client": "manual"}
    challenges.change(event, "MISC-001", "begin", start)
    assert reports.finish(event)["snapshot_revision"] == 1
    original = storage.read_record(event / ".ctf" / "finish.json", 1)
    record = event / "challenges" / "MISC-001" / "flags.json"
    data = record.read_bytes()
    record.unlink()

    result = reports.finish(event)
    assert result["incomplete"] and result["snapshot_revision"] == 1
    assert b"UNVERIFIED" in (event / "walkthrough.md").read_bytes()
    assert storage.read_record(event / ".ctf" / "finish.json", 1) == original
    from ctf_agent.paths import profile_roots
    with sqlite3.connect(profile_roots()["data"] / "aggregates.sqlite3") as connection:
        assert connection.execute("SELECT outcome FROM contributions").fetchone() == ("UNSOLVED",)
    record.write_bytes(data)
    assert reports.finish(event)["snapshot_revision"] == 1


def test_same_profile_revision_with_different_contributions_conflicts(event):
    from ctf_agent import learning

    reports.finish(event)
    state = storage.read_record(event / ".ctf" / "finish.json", 1)
    snapshot = state["snapshots"][0]
    snapshot["rows"][0]["outcome"] = "SOLVED"
    with pytest.raises(storage.WorkspaceError) as error:
        learning.sync_aggregates(state["event_id"], snapshot)
    assert error.value.code == "profile_conflict"


def test_finish_preserves_existing_snapshot_edits(event):
    archive = event / ".ctf" / "walkthrough.v1.md"
    archive.write_text("Player notes")
    with pytest.raises(storage.WorkspaceError, match="contains edits"):
        reports.finish(event)
    assert archive.read_text() == "Player notes"


def test_finish_checks_all_originals_and_stales_prior_work(event):
    from ctf_agent import attachments

    challenges.change(event, "MISC-001", "begin", {
        "request_id": "start", "expected_revision": 0, "client": "manual",
    })
    challenges.change(event, "MISC-001", "candidate", {
        "request_id": "candidate", "expected_revision": 1, "client": "manual",
        "attempt_id": "A001", "value": "PRIVATE_SENTINEL",
    })
    inbox = event / "challenges" / "MISC-001" / "files"
    inbox.mkdir()
    for revision in (1, 2):
        (inbox / "item").write_text(str(revision))
        response = attachments.register(event, "MISC-001", {
            "request_id": f"file-{revision}", "expected_revision": revision, "name": "item",
        }, apply=True)
        if revision == 1:
            assert challenges.context(event, "MISC-001")["candidates"][0]["state"] == "STALE"
            original = event / ".ctf" / "attachments" / response["attachment"]["sha256"]
    original.unlink()
    assert reports.finish(event)["incomplete"]
    assert "Missing or damaged" in (event / "walkthrough.md").read_text()


def test_profile_rejects_private_text_in_snapshot_labels(event):
    from ctf_agent import learning

    reports.finish(event)
    state = storage.read_record(event / ".ctf" / "finish.json", 1)
    snapshot = state["snapshots"][0]
    snapshot["revision"] += 1
    snapshot["rows"][0]["category"] = "PRIVATE_SENTINEL"
    with pytest.raises(storage.WorkspaceError) as error:
        learning.sync_aggregates(state["event_id"], snapshot)
    assert error.value.code == "corrupt_data"


def test_finish_rejects_inconsistent_personal_credit(event):
    challenges.change(event, "MISC-001", "accept", {
        "request_id": "team", "expected_revision": 0, "client": "manual",
        "confirmed": True, "contribution": "TEAMMATE", "feedback": "Confirmed",
    })
    path = event / "challenges" / "MISC-001" / "flags.json"
    record = storage.read_record(path, 2)
    record["parts"][0]["confirmation"]["contribution"] = "SELF"
    storage.write_record(path, record)
    assert reports.finish(event)["incomplete"]
    assert "UNVERIFIED" in (event / "walkthrough.md").read_text()
