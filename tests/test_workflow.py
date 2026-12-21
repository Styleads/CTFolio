import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "paper-trail.json"
CHALLENGE = "OSINT-001"


@pytest.fixture
def workspace(tmp_path):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("CLAUDE_CONFIG_DIR", None)
    env.pop("OPENCODE_CONFIG_DIR", None)
    env.pop("CODEX_HOME", None)
    launcher = env.get("CTFOLIO_TEST_LAUNCHER")
    if launcher:
        command = [launcher]
    else:
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        command = [sys.executable, "-m", "ctf_agent"]
    for variable in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        location = tmp_path / variable
        location.mkdir()
        env[variable] = str(location)
    state = Path(env["XDG_STATE_HOME"]) / "ctf-agent"
    state.mkdir()
    (state / "tools.json").write_text(json.dumps({
        "schema_version": 1,
        "tools": [{"tool_id": "document-reader", "status": "available", "extra": "omit-me"}],
    }))
    event = tmp_path / "Paper Trail"
    event.mkdir()
    fixture = json.loads(FIXTURE.read_text())

    def call(*args, cwd=event, payload=None, expect=None, raw=None):
        if raw is None:
            raw = "" if payload is None else json.dumps(payload)
        proc = subprocess.run(
            [*command, *args, "--json"], cwd=cwd, env=env, input=raw,
            text=True, capture_output=True, timeout=15,
        )
        response = json.loads(proc.stdout)
        assert response["schema_version"] == 1
        assert proc.stderr == ""
        if expect is None:
            assert proc.returncode in (0, 1)
            assert response["ok"] == (proc.returncode == 0)
        else:
            assert proc.returncode == 1
            assert response["error"]["code"] == expect
        return response

    return event, fixture, call


def request(request_id, revision, *, client="codex", attempt=None, **data):
    result = {"request_id": request_id, "expected_revision": revision, "client": client, **data}
    if attempt is not None:
        result["attempt_id"] = attempt
    return result


def test_paper_trail_handoff_and_event_isolation(workspace):
    event, fixture, call = workspace
    initialized = call("init", payload=fixture)
    assert initialized["ok"]
    assert call("init", payload=fixture) == initialized
    marker = event / ".ctf" / "event.json"
    assert json.loads(marker.read_text())["import"]["source"] == fixture["source"]
    assert marker.stat().st_mode & 0o777 == 0o600

    other = event.parent / "Second Event"
    other.mkdir()
    call("init", cwd=other, payload={**fixture, "name": "Second Event"})
    initial = call("context", CHALLENGE)["data"]
    assert initial["revision"] == 0
    assert initial["outcome"] == "UNATTEMPTED"
    assert initial["tools"] == [{"tool_id": "document-reader", "status": "available"}]
    assert call("solve", CHALLENGE, payload=request("start", 0))["data"]["attempt_id"] == "A001"
    note = "Organizer says to read the label left to right. Saved café notes."
    saved = request("paper-note", 1, attempt="A001", kind="observation", summary=note, sources=["brief-v1"])
    assert call("checkpoint", CHALLENGE, payload=saved)["data"]["evidence_id"] == "E1"
    private_first = "  demo{SYNTHETIC_REJECTED_PRIVATE_SENTINEL}  "
    found = request("first-look", 2, attempt="A001", value=private_first)
    assert call("candidate", CHALLENGE, payload=found)["data"]["candidate_id"] == "C1"

    nested = event / "independent client cwd"
    nested.mkdir()
    # Each call launches a fresh process with no client history.
    resumed = call("resume", CHALLENGE, cwd=nested)["data"]
    assert resumed["latest_checkpoint"]["summary"] == note
    assert resumed["active_attempt"]["client"] == "codex"
    assert resumed["candidates"] == [{"id": "C1", "state": "FOUND"}]
    opened = call("resume", CHALLENGE, "--begin", cwd=nested, payload=request("handoff", 3, client="opencode"))
    assert opened["data"]["attempt_id"] == "A002"
    call("checkpoint", CHALLENGE, payload={**saved, "request_id": "old-client", "expected_revision": 4},
         expect="attempt_conflict")
    rejected = request("human-rejected", 4, client="opencode", attempt="A002", candidate_id="C1",
                       feedback="Organizer marked the first answer wrong.", confirmed=True)
    assert call("reject", CHALLENGE, payload=rejected)["data"]["state"] == "REJECTED"
    call("candidate", CHALLENGE, payload={**found, "request_id": "duplicate", "expected_revision": 5,
                                         "attempt_id": "A002", "client": "opencode"}, expect="duplicate_candidate")
    private_second = "demo{SYNTHETIC_ACCEPTED_PRIVATE_SENTINEL}"
    added = request("second-look", 5, client="opencode", attempt="A002", value=private_second)
    assert call("candidate", CHALLENGE, payload=added)["data"]["candidate_id"] == "C2"
    accepted = request("human-accepted", 6, client="opencode", attempt="A002", candidate_id="C2",
                       feedback="Organizer marked the second answer correct.", confirmed=True)
    call("accept", CHALLENGE, payload={**accepted, "confirmed": False}, expect="confirmation_required")
    result = call("accept", CHALLENGE, payload=accepted)
    assert result["data"]["state"] == "ACCEPTED"
    assert call("accept", CHALLENGE, payload=accepted) == result
    call("accept", CHALLENGE, payload={**accepted, "feedback": "different feedback"}, expect="request_conflict")
    call("reject", CHALLENGE, payload={**accepted, "request_id": "contradiction", "expected_revision": 7},
         expect="result_conflict")
    state = event / "challenges" / CHALLENGE / "flags.json"
    record = json.loads(state.read_text())
    assert state.stat().st_mode & 0o777 == 0o600
    assert [c["value"] for c in record["parts"][0]["candidates"]] == [private_first, private_second]
    assert len(record["parts"][0]["submissions"]) == 2

    other_context = call("context", CHALLENGE, cwd=nested, *("--event", str(other)))["data"]
    assert other_context["tools"] == initial["tools"]
    assert other_context["event_id"] != initial["event_id"]
    assert other_context["revision"] == 0
    assert other_context["candidates"] == []
    assert other_context["latest_checkpoint"] is None
    full_context = call("context", CHALLENGE)["data"]
    assert full_context["outcome"] == "SOLVED"
    assert full_context["latest_checkpoint"]["attempt_id"] == "A001"
    assert call("finish")["data"]["challenge_count"] == 5
    path = event / "walkthrough.md"
    generated = path.read_text()
    assert generated.count("\n## OSINT-001\n") == 1
    assert generated.count("Outcome **UNATTEMPTED**") == 4
    assert note in generated and "C1 · REJECTED" in generated and "C2 · ACCEPTED" in generated
    for view in (full_context, other_context, found["request_id"], result, generated):
        assert "PRIVATE_SENTINEL" not in str(view)
    before = path.stat().st_mtime_ns
    assert call("finish")["ok"]
    assert path.stat().st_mtime_ns == before
    path.write_text(generated + "\nPersonal notes\n")
    call("finish", expect="report_conflict")
    assert path.read_text().endswith("Personal notes\n")


def test_bad_imports_and_untrusted_paths(workspace):
    event, fixture, call = workspace
    call("init", raw='{"name":"duplicate","name":"key"}', expect="invalid_input")
    for challenge_id in ("../outside", "/TMP-001", "MISC-001/.."):
        entry = {**fixture["challenges"][0], "id": challenge_id}
        call("init", payload={**fixture, "challenges": [entry]}, expect="invalid_input")
    call("init", payload={**fixture, "challenges": [fixture["challenges"][0]] * 2}, expect="ambiguous_challenge")
    assert not (event / ".ctf").exists()
    call("context", CHALLENGE, expect="missing_context")
    assert call("init", payload=fixture)["ok"]
    call("init", payload={**fixture, "name": "Different"}, expect="event_exists")
    outside = event.parent / "outside"
    outside.mkdir()
    (event / "challenges").symlink_to(outside, target_is_directory=True)
    call("solve", CHALLENGE, payload=request("unsafe", 0), expect="unsafe_path")
    assert list(outside.iterdir()) == []


def test_newer_marker_unchanged_on_rejected_operations(workspace):
    event, fixture, call = workspace
    directory = event / ".ctf"
    directory.mkdir()
    marker = directory / "event.json"
    marker.write_text('{"schema_version":2}')
    original = marker.read_bytes()
    call("init", payload=fixture, expect="unsupported_schema")
    call("context", CHALLENGE, expect="unsupported_schema")
    call("solve", CHALLENGE, payload=request("start", 0), expect="unsupported_schema")
    call("finish", expect="unsupported_schema")
    assert marker.read_bytes() == original
    assert list(directory.iterdir()) == [marker]


def test_concurrent_accepts_and_late_write(workspace):
    _, fixture, call = workspace
    assert call("init", payload=fixture)["ok"]
    call("solve", CHALLENGE, payload=request("start", 0))
    call("candidate", CHALLENGE, payload=request("guess", 1, attempt="A001", value="demo{example}"))

    def accept(key):
        return call("accept", CHALLENGE, payload=request(
            key, 2, attempt="A001", candidate_id="C1", feedback="Confirmed by player.", confirmed=True,
        ))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(accept, ("accept-a", "accept-b")))
    assert sum(result["ok"] for result in results) == 1
    assert [result["error"]["code"] for result in results if not result["ok"]] == ["stale_revision"]
    assert call("context", CHALLENGE)["data"]["revision"] == 3


def test_private_report_requires_allowed_rule(workspace):
    event, fixture, call = workspace
    assert call("init", payload={**fixture, "rules": {"private_reporting": "unknown"}})["ok"]
    call("finish", expect="action_denied")
    assert not (event / "walkthrough.md").exists()


def test_strict_discovery(workspace):
    event, fixture, call = workspace
    assert call("init", payload=fixture)["ok"]
    nested = event / "nested"
    nested.mkdir()
    assert call("context", CHALLENGE, cwd=nested)["ok"]
    call("context", CHALLENGE, "--event", str(nested), expect="missing_context")
    (nested / ".ctf").mkdir()
    (nested / ".ctf" / "event.json").write_text("broken")
    call("context", CHALLENGE, cwd=nested, expect="corrupt_data")
    call("solve", CHALLENGE, cwd=nested, payload=request("blocked", 0), expect="corrupt_data")
    assert not (event / "challenges").exists()


def test_global_registration_and_inventory(workspace):
    event, fixture, call = workspace
    roots = call("profile")["data"]["roots"]
    manifest = Path(roots["data"]) / "install-manifest.json"
    home = event.parent / "HOME"
    config = event.parent / "XDG_CONFIG_HOME"
    shared = home / ".agents" / "skills" / "ctf-resume" / "SKILL.md"
    claude = home / ".claude" / "skills" / "ctf-resume" / "SKILL.md"
    opencode = config / "opencode" / "commands" / "ctf-resume.md"
    assert call("register", "--client", "codex")["ok"]
    assert not shared.exists() and not manifest.exists()
    assert call("register", "--client", "codex", "--apply")["ok"]
    before = shared.stat().st_mtime_ns, manifest.stat().st_mtime_ns
    repeat = call("register", "--client", "codex", "--apply")
    assert {entry["action"] for entry in repeat["data"]["changes"]} == {"unchanged"}
    assert before == (shared.stat().st_mtime_ns, manifest.stat().st_mtime_ns)
    assert call("register", "--client", "antigravity", "--client", "claude", "--client", "opencode", "--apply")["ok"]
    assert shared.read_bytes() == claude.read_bytes()
    assert "$ARGUMENTS" in opencode.read_text()
    edited = shared.read_text() + "\nUser addition\n"
    shared.write_text(edited)
    assert call("doctor")["warnings"][0]["code"] == "adapter_conflict"
    opencode.unlink()
    assert call("repair", "--apply")["ok"] and opencode.exists()
    assert shared.read_text() == edited
    assert call("uninstall")["ok"] and opencode.exists()
    assert call("uninstall", "--apply")["ok"]
    assert shared.read_text() == edited
    assert not opencode.exists() and not claude.exists()

    state = Path(roots["state"]) / "tools.json"
    before_state = state.read_bytes()
    preview = call("setup", "--tool", "python")
    assert preview["ok"] and state.read_bytes() == before_state
    assert call("setup", "--tool", "python", "--apply")["ok"]
    assert call("init", payload=fixture)["ok"]
    second = event.parent / "Other Event"
    second.mkdir()
    assert call("init", cwd=second, payload={**fixture, "name": "Other Event"})["ok"]
    assert call("context", CHALLENGE)["data"]["tools"] == call("context", CHALLENGE, cwd=second)["data"]["tools"]
    brief = call("resume", CHALLENGE, "--brief")["data"]
    assert brief == {"outcome": "UNATTEMPTED", "candidate_count": 0}
