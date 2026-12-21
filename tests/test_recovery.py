import os
from pathlib import Path

import pytest

from ctf_agent import challenges, events, reports, storage


@pytest.fixture
def event(tmp_path):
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
    reports.finish(event)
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
            reports.finish(event)
    assert path.read_bytes() == original
    reports.finish(event)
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
