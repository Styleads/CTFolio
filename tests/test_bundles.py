import hashlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from ctf_agent import bundles, challenges, doctor, event_transfer, events, profile_transfer, reports, storage
from ctf_agent.paths import profile_roots


@pytest.fixture
def sample(tmp_path, monkeypatch):
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(key, str(tmp_path / key))
    for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "original"
    root.mkdir()
    events.initialize(root, {
        "name": "Sample", "source": {"label": "brief", "text": "sample"},
        "rules": {"private_reporting": "allowed"},
        "challenges": [{"id": "MISC-001", "title": "Sample", "statement": "A note"}],
    })
    return root


def options(root, **kw):
    defaults = dict(event=root, include_files=False, include_text=False, include_flags=False,
                    apply=True, command="export", path=root.parent / "event.ctfolio")
    return SimpleNamespace(**(defaults | kw))


def malformed(path, entry, copies=1, version=1):
    member = {"path": "profile.json", "size": 2, "sha256": hashlib.sha256(b"{}").hexdigest(), **entry}
    header = bundles.encode({"type": "profile", "schema_version": version, "members": [member] * copies})
    path.write_bytes(bundles.MAGIC + len(header).to_bytes(4, "big") + header + b"{}" * min(2, copies))


@pytest.mark.parametrize("entry,copies", [
    ({"path": "../outside"}, 1), ({"path": "/absolute"}, 1), ({"path": "AGENTS.md"}, 1),
    ({"path": "x\\file"}, 1), ({"path": "profile.json\x00"}, 1), ({"type": "symlink"}, 1),
    ({"size": -1}, 1), ({"size": 1 << 40}, 1), ({"sha256": "bad"}, 1), ({}, 2), ({}, 514),
])
def test_hostile_bundle_never_touches_profile(sample, entry, copies):
    path = sample.parent / "bad"
    malformed(path, entry, copies)
    with pytest.raises(storage.WorkspaceError):
        bundles.transfer(options(sample, command="import", path=path, into=None, trust_lessons=False))
    assert not profile_roots()["data"].exists()
    assert not (sample.parent / "outside").exists()


def test_unknown_and_linked_bundles(sample):
    path = sample.parent / "future"
    malformed(path, {}, version=2)
    with pytest.raises(storage.WorkspaceError) as error:
        bundles.unpack(path)
    assert error.value.code == "unsupported_schema"
    link = sample.parent / "link"
    link.symlink_to(path)
    with pytest.raises(storage.WorkspaceError) as error:
        bundles.unpack(link)
    assert error.value.code == "unsafe_path"


def test_event_stage_is_discarded_on_interruption(sample, monkeypatch):
    args = options(sample)
    with storage.writer_lock(sample / ".ctf"):
        with pytest.raises(storage.WorkspaceError) as error:
            bundles.transfer(args)
        assert error.value.code == "writer_busy"
        assert any(w["code"] == "writer_busy" for w in doctor.diagnose(sample)[1])
    assert not args.path.exists()
    bundles.transfer(args)
    _, payload, blobs = bundles.unpack(args.path)
    target = sample.parent / "restored"

    def interrupt(*args):
        raise OSError("simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(event_transfer.os, "rename", interrupt)
        with pytest.raises(OSError):
            event_transfer.restore(target, payload, blobs, True)
    assert not target.exists() and not list(sample.parent.glob(".ctfolio-*"))
    _, payload, blobs = bundles.unpack(args.path)
    payload["live"]["MISC-001"]["challenge_id"] = "../other"
    with pytest.raises(storage.WorkspaceError):
        event_transfer.restore(target, payload, blobs, True)
    assert not target.exists()
    assert not profile_roots()["data"].exists()


def test_omitted_candidate_cannot_be_confirmed(sample):
    base = {"client": "local", "expected_revision": 0, "request_id": "start"}
    challenges.change(sample, "MISC-001", "begin", base)
    challenges.change(sample, "MISC-001", "candidate", {
        **base, "expected_revision": 1, "request_id": "note", "attempt_id": "A001", "value": "SECRET_SUNSET",
    })
    payload, blobs, _ = event_transfer.export(sample, options(sample))
    target = sample.parent / "restored"
    event_transfer.restore(target, payload, blobs, True)
    assert challenges.context(target, "MISC-001")["candidates"][0]["state"] == "OMITTED"
    with pytest.raises(storage.WorkspaceError) as error:
        challenges.change(target, "MISC-001", "accept", {
            **base, "client": "transfer", "request_id": "answer", "expected_revision": 2,
            "candidate_id": "C1", "attempt_id": "A001", "confirmed": True, "feedback": "Confirmed",
        })
    assert error.value.code == "omitted_candidate"


def test_profile_backup_merge_and_recovery(sample, monkeypatch):
    reports.finish(sample)
    original = profile_transfer.export()
    root = profile_roots()["data"]
    monkeypatch.setenv("XDG_DATA_HOME", str(sample.parent / "second"))
    second = sample.parent / "event2"
    second.mkdir()
    events.initialize(second, events.current(events.load_event(sample)))
    reports.finish(second)
    incoming = profile_transfer.export()
    incoming["preferences"] = {"schema_version": 1, "reminder_minutes": {"park": 30}}
    monkeypatch.setenv("XDG_DATA_HOME", str(root.parent))
    before = (root / "aggregates.sqlite3").read_bytes()

    def full(*args, **kwargs):
        raise OSError("simulated low disk space")

    with monkeypatch.context() as patch:
        patch.setattr(profile_transfer, "write_record", full)
        with pytest.raises(OSError):
            profile_transfer.restore(incoming, False, True)
    assert (root / "aggregates.sqlite3").read_bytes() == before
    result = profile_transfer.restore(incoming, False, True)
    backup = Path(result["backup"]) / "aggregates.sqlite3"
    with sqlite3.connect(backup) as db:
        assert db.execute("select event_id from event_totals").fetchall() == [(next(iter(original["events"])),)]
    assert len(profile_transfer.export()["events"]) == 2
    assert profile_transfer.export()["preferences"] == incoming["preferences"]
    assert profile_transfer.restore(incoming, False, True)["new_events"] == 0
    incoming["preferences"]["reminder_minutes"]["park"] = 90
    assert profile_transfer.restore(incoming, False, False)["conflicts"] == ["preferences"]
    with pytest.raises(storage.WorkspaceError, match="conflicts"):
        profile_transfer.restore(incoming, False, True)
    assert profile_transfer.export()["preferences"]["reminder_minutes"]["park"] == 30


def test_interrupted_profile_retry_and_newer_database(sample, monkeypatch):
    reports.finish(sample)
    data = profile_transfer.export()
    data["preferences"] = {"schema_version": 1, "reminder_minutes": {"park": 8}}
    monkeypatch.setenv("XDG_DATA_HOME", str(sample.parent / "fresh"))
    root = profile_roots()["data"]

    def interrupt(*args, **kwargs):
        raise PermissionError("read only")

    with monkeypatch.context() as patch:
        patch.setattr(profile_transfer, "atomic_write", interrupt)
        with pytest.raises(storage.WorkspaceError, match="Retry the same bundle"):
            profile_transfer.restore(data, False, True)
    assert list(root.glob("import-*/profile.json"))
    assert profile_transfer.restore(data, False, True)["new_events"] == 0
    assert profile_transfer.export() == data
    path = root / "aggregates.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    before = path.read_bytes()
    with pytest.raises(storage.WorkspaceError) as error:
        profile_transfer.restore(data, False, True)
    assert error.value.code == "unsupported_schema" and path.read_bytes() == before


def test_partial_restore_preserves_parts_and_practice(sample):
    from ctf_agent import updates, workflow

    updates.update(sample, {
        "request_id": "add", "expected_revision": 1, "source": {"label": "brief", "text": "more"},
        "changes": [{"kind": "event", "set": {"baseline": 10, "score_policy": "per_part"}},
                    {"kind": "add_challenge", "challenge": {
                        "id": "MISC-002", "title": "Two", "statement": "Test",
                        "parts": [{"id": "P1", "required": True, "points": 20},
                                  {"id": "P2", "required": True, "points": 10}],
                        "hints": [{"id": "PRIVATE_HINT", "cost": 5}],
                    }},
                    {"kind": "hint_purchase", "challenge_id": "MISC-002", "hint_id": "PRIVATE_HINT",
                     "receipt_id": "PRIVATE_RECEIPT", "confirmed": True, "cost": 5}],
    }, apply=True)
    base = {"expected_event_revision": 2, "client": "local", "expected_revision": 0, "request_id": "start"}
    challenges.change(sample, "MISC-002", "begin", base)
    challenges.change(sample, "MISC-002", "accept", {
        **base, "request_id": "one", "expected_revision": 1, "value": "PRIVATE_FIRST", "part_id": "P1",
        "attempt_id": "A001", "confirmed": True, "feedback": "Accepted", "contribution": "SELF",
    })
    challenges.change(sample, "MISC-002", "checkpoint", {
        **base, "request_id": "two", "expected_revision": 2, "attempt_id": "A001",
        "kind": "next_step", "summary": "Review evidence.",
    })
    args = options(sample, include_flags=True, include_text=True)
    bundles.transfer(args)
    assert b"PRIVATE_RECEIPT" not in args.path.read_bytes()
    target = sample.parent / "resumed"
    event_transfer.restore(target, *bundles.unpack(args.path)[1:], True)
    context = challenges.context(target, "MISC-002")
    assert context["outcome"] == "PARTIAL" and context["latest_checkpoint"]["id"] == "E1"
    assert context["latest_checkpoint"]["summary"] == "Review evidence."
    assert context["parts"][0]["confirmed"]
    assert workflow.overview(target)[0]["score"]["local"]["value"] == 25
    reports.finish(target)
    challenges.change(target, "MISC-002", "begin", base, practice=True)
    args = options(target, path=sample.parent / "finished.ctfolio")
    bundles.transfer(args)
    assert b"PRIVATE_" not in args.path.read_bytes()
    closed = sample.parent / "closed"
    event_transfer.restore(closed, *bundles.unpack(args.path)[1:], True)
    assert challenges.context(closed, "MISC-002", practice=True)["revision"] == 1
    assert reports.finish(closed)["snapshot_revision"] == 1
    assert workflow.overview(closed)[0]["score"]["local"]["value"] == 25


def test_doctor_previews_legacy_migrations_without_writes(sample):
    marker = sample / ".ctf" / "event.json"
    current = events.load_event(sample)
    legacy = {key: current[key] for key in ("event_id", "revision", "created_at", "import")}
    storage.write_record(marker, {**legacy, "schema_version": 1})
    challenges.change(sample, "MISC-001", "begin", {
        "request_id": "begin", "expected_revision": 0, "client": "local",
    })
    flags = sample / "challenges" / "MISC-001" / "flags.json"
    storage.write_record(flags, {**storage.read_record(flags, 2), "schema_version": 1})
    before = {p: p.read_bytes() for p in sample.rglob("*") if p.is_file()}
    preview = doctor.diagnose(sample)[0]["event"]["migrations"]
    assert [item["backup_bytes"] for item in preview] == [len(before[marker]), len(before[flags])]
    assert {p: p.read_bytes() for p in sample.rglob("*") if p.is_file()} == before
    bundles.transfer(options(sample))
    assert marker.read_bytes() == before[marker] and flags.read_bytes() == before[flags]
