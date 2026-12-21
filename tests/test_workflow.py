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
    marker.write_text('{"schema_version":3}')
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
    source = Path(__file__).resolve().parents[1] / "src/ctf_agent/resources/skills/ctf-update.md"
    description, body = source.read_text().split("\n", 1)
    for generated in (shared.parents[1] / "ctf-update/SKILL.md",
                      claude.parents[1] / "ctf-update/SKILL.md", opencode.with_name("ctf-update.md")):
        content = generated.read_text()
        assert json.dumps(description) in content and body in content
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


def event_change(key, revision, changes, *, message_id=None, text="Organizer clarified the synthetic example.", **extra):
    source = {"label": "Organizer", "text": text}
    if message_id is not None:
        source["message_id"] = message_id
    return {"request_id": key, "expected_revision": revision, "source": source, "changes": changes, **extra}


def test_reliable_event_updates_and_scoped_work(workspace):
    event, _, call = workspace
    fixture = json.loads(FIXTURE.with_name("paper-trail-phase3.json").read_text())
    assert call("init", payload=fixture)["ok"]
    other = event.parent / "Other Paper Trail"
    other.mkdir()
    assert call("init", cwd=other, payload=fixture)["ok"]
    marker = event / ".ctf" / "event.json"
    initial = marker.read_bytes()
    state = json.loads(initial)["current"]
    assert state["starts_at"] == "2026-12-26T03:30:00Z"
    assert state["ends_at"] == "2026-12-26T11:30:00Z"
    assert state["baseline"] == 300
    assert sum(item["points"] is None for item in state["challenges"]) == 3
    assert state["challenges"][0]["hints"][0]["cost"] == 50
    assert not json.loads(initial)["hint_purchases"]
    assert call("solve", "map-1", payload=request("start", 0))["ok"]
    assert call("checkpoint", CHALLENGE, payload=request(
        "observation", 1, attempt="A001", kind="observation", summary="Map labels copied from the first source.",
    ))["ok"]
    candidate = request("candidate", 2, attempt="A001", value="demo{SYNTHETIC_PHASE3_PRIVATE}")
    assert call("candidate", CHALLENGE, payload=candidate)["ok"]

    revised = event_change("update-1", 1, [{
        "kind": "challenge", "challenge_id": CHALLENGE,
        "set": {"title": "Map label", "statement": "Read the labels in the new order.", "points": 75},
    }], message_id="message-101")
    preview = call("update", payload=revised)
    assert preview["data"]["stale_challenges"] == [CHALLENGE] and not preview["data"]["applied"]
    assert marker.read_bytes() == initial
    committed = call("update", "--apply", payload=revised)
    assert committed["data"]["revision"] == 2
    assert call("update", "--apply", payload=revised) == committed
    assert call("update", "--apply", payload={**revised, "request_id": "new-import", "expected_revision": 2}) == committed
    call("update", "--apply", payload={**revised, "request_id": "mismatch",
                                       "source": {**revised["source"], "text": "Different text."}}, expect="source_conflict")
    local = call("context", "Where was this?")["data"]
    assert local["challenge"]["title"] == "Map label"
    assert local["checkpoint_stale"] and local["candidates"] == [{"id": "C1", "state": "STALE"}]
    assert "SYNTHETIC_PHASE3_PRIVATE" not in json.dumps(local)
    assert call("context", "map-1", cwd=other)["data"]["challenge"]["points"] == 100
    assert call("context", "map-1", cwd=other)["data"]["event_revision"] == 1
    outcome_request = request("accept-1", 3, attempt="A001", candidate_id="C1",
                              feedback="Manually checked.", confirmed=True)
    call("accept", CHALLENGE, payload=outcome_request, expect="stale_event_revision")
    call("accept", CHALLENGE, payload={**outcome_request, "expected_event_revision": 2}, expect="stale_candidate")
    renewed = {**candidate, "request_id": "renew", "expected_revision": 3, "expected_event_revision": 2,
               "revalidate_candidate_id": "C1"}
    assert call("candidate", CHALLENGE, payload=renewed)["data"]["candidate_id"] == "C2"

    correction = event_change("correct-points", 2, [{
        "kind": "challenge", "challenge_id": CHALLENGE, "set": {"points": 80},
    }], message_id="message-102", supersedes=2)
    assert call("update", "--apply", payload=correction)["data"]["stale_challenges"] == []
    entry = call("history", "--revision", "3")["data"]
    assert entry["source"]["message_id"] == "message-102" and entry["changes"][0]["before"] == 75
    assert entry["supersedes"] == 2
    call("update", "--apply", payload={**correction, "expected_revision": 3, "request_id": "outdated",
                                      "source": {**correction["source"], "message_id": "103"}}, expect="correction_scope")
    assert call("init", payload=fixture)["ok"]
    assert call("context", CHALLENGE)["data"]["challenge"]["points"] == 80


def test_hint_purchases_and_attachment_versions(workspace):
    event, _, call = workspace
    fixture = json.loads(FIXTURE.with_name("paper-trail-phase3.json").read_text())
    assert call("init", payload=fixture)["ok"]
    change = {"kind": "hint_purchase", "challenge_id": CHALLENGE, "hint_id": "H1",
              "receipt_id": "manual-1", "cost": 50, "confirmed": False}
    denied = event_change("denied", 1, [change])
    call("update", "--apply", payload=denied, expect="confirmation_required")
    purchase = event_change("purchase", 1, [{**change, "confirmed": True}])
    result = call("update", "--apply", payload=purchase)
    assert result["data"]["revision"] == 2
    assert call("update", "--apply", payload={**purchase, "request_id": "replay", "expected_revision": 2}) == result
    another = event_change("duplicate-hint", 2, [{**change, "confirmed": True, "receipt_id": "manual-2"}],
                           text="Second receipt for the same hint.")
    call("update", "--apply", payload=another, expect="duplicate_receipt")
    correction = event_change("correct-charge", 2, [{**change, "confirmed": True, "cost": 45}],
                              text="The posted cost was incorrect.", supersedes=2)
    assert call("update", "--apply", payload=correction)["data"]["revision"] == 3
    assert call("context", CHALLENGE)["data"]["hint_purchases"][0]["cost"] == 45
    assert call("history", "--revision", "2")["data"]["changes"][0]["after"]["cost"] == 50

    inbox = event / "challenges" / "STEG-001" / "files"
    inbox.mkdir(parents=True)
    name = "poster.txt"
    attachment = inbox / name
    attachment.write_text("poster version one")
    first = {"name": name, "request_id": "file-1", "expected_revision": 3}
    for unsafe in ("../escape", "/tmp/escape", "nested/file"):
        call("attachments", "STEG-001", "--apply", payload={**first, "name": unsafe}, expect="invalid_input")
    (inbox / "link.txt").symlink_to(attachment)
    call("attachments", "STEG-001", "--apply", payload={**first, "name": "link.txt"}, expect="unsafe_path")
    assert not (event / ".ctf" / "attachments").exists()
    assert not call("attachments", "STEG-001", payload=first)["data"]["applied"]
    assert not (event / ".ctf" / "attachments").exists()
    v1 = call("attachments", "STEG-001", "--apply", payload=first)["data"]
    assert v1["previous_bytes_unavailable"]
    assert v1["attachment"]["version"] == 1
    assert call("solve", "STEG-001", payload=request("poster-start", 0, expected_event_revision=4))["ok"]
    assert call("checkpoint", "STEG-001", payload=request(
        "poster-note", 1, attempt="A001", expected_event_revision=4, kind="observation", summary="Read version one.",
    ))["ok"]
    identical = call("attachments", "STEG-001", "--apply", payload={**first, "request_id": "identical", "expected_revision": 4})
    assert identical["data"]["revision"] == 4
    attachment.write_text("poster version two")
    v2 = call("attachments", "STEG-001", "--apply", payload={**first, "request_id": "file-2", "expected_revision": 4})
    assert v2["data"]["stale_challenges"] == ["STEG-001"]
    assert v2["data"]["attachment"]["version"] == 2
    assert call("context", "STEG-001")["data"]["checkpoint_stale"]
    blob = event / ".ctf" / "attachments" / v1["attachment"]["sha256"]
    assert blob.read_text() == "poster version one" and blob.stat().st_mode & 0o777 == 0o600
    assert call("finish")["ok"]
    assert "· STALE" in (event / "walkthrough.md").read_text()


def test_validation_scoped_rules_and_explicit_reclaim(workspace):
    event, fixture, call = workspace
    fixtures = [
        {**fixture, "starts_at": "2026-12-26T09:00:00"},
        {**fixture, "starts_at": "2026-12-26T09:00:00+05:30", "ends_at": "2026-12-26T08:00:00+05:30"},
        {**fixture, "challenges": [{**fixture["challenges"][0], "dependencies": [CHALLENGE]}]},
    ]
    for invalid in fixtures:
        call("init", payload=invalid, expect="invalid_input")
    assert not (event / ".ctf").exists()
    assert call("init", payload=fixture)["ok"]
    assert call("solve", CHALLENGE, payload=request("start", 0))["ok"]
    scoped = event_change("rules", 1, [
        {"kind": "rules", "set": {"ai_assistance": "prohibited"}},
        {"kind": "rules", "challenge_id": CHALLENGE, "set": {"ai_assistance": "allowed", "private_reporting": "prohibited"}},
        {"kind": "add_challenge", "challenge": {"id": "MISC-099", "title": "Where was this?"}},
    ])
    assert call("update", "--apply", payload=scoped)["ok"]
    call("context", "Where was this?", expect="ambiguous_challenge")
    assert call("context", CHALLENGE)["data"]["rules"]["ai_assistance"] == "prohibited"
    reclaim = call("resume", CHALLENGE, "--begin", payload=request(
        "reclaim", 1, expected_event_revision=2, reclaim_reason="Previous local session closed.",
    ))
    assert reclaim["data"]["attempt_id"] == "A002"
    assert call("context", CHALLENGE)["data"]["active_attempt"]["reclaims"] == "A001"
    call("checkpoint", CHALLENGE, payload=request(
        "old-attempt", 2, attempt="A001", expected_event_revision=2,
        kind="observation", summary="An old client attempted to write.",
    ), expect="attempt_conflict")
    assert call("finish")["ok"]
    report = (event / "walkthrough.md").read_text()
    assert "Private reporting is restricted for this challenge." in report
    assert "Check the demo map" not in report


def test_parallel_updates_remain_event_local(workspace):
    event, fixture, call = workspace
    other = event.parent / "Concurrent Event"
    other.mkdir()
    assert call("init", payload=fixture)["ok"]
    assert call("init", cwd=other, payload=fixture)["ok"]

    def update_name(item):
        folder, name = item
        payload = event_change("same-request", 1, [{"kind": "event", "set": {"name": name}}])
        return call("update", "--apply", cwd=folder, payload=payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update_name, ((event, "First Event"), (other, "Independent Event"))))
    assert all(result["data"]["revision"] == 2 for result in results)
    assert call("context", CHALLENGE)["data"]["event_name"] == "First Event"
    assert call("context", CHALLENGE, cwd=other)["data"]["event_name"] == "Independent Event"
    assert call("history")["data"]["updates"][0]["revision"] == 2
    assert len(call("history", cwd=other)["data"]["updates"]) == 1


def test_hint_limit_cannot_make_marker_unreadable(workspace):
    event, fixture, call = workspace
    fixture["challenges"][0]["hints"] = [{"id": f"H{i}"} for i in range(100)]
    assert call("init", payload=fixture)["ok"]
    marker = event / ".ctf" / "event.json"
    original = marker.read_bytes()
    offer = {"kind": "hint_offer", "challenge_id": CHALLENGE, "hint": {"id": "extra"}}
    payload = event_change("overflow", 1, [offer])
    call("update", "--apply", payload=payload, expect="invalid_input")
    call("update", payload=payload, expect="invalid_input")
    assert marker.read_bytes() == original
    assert call("context", CHALLENGE)["data"]["event_revision"] == 1


def test_platform_id_cannot_shadow_another_challenge(workspace):
    event, fixture, call = workspace
    fixture["challenges"][1]["platform_id"] = CHALLENGE
    call("init", payload=fixture, expect="ambiguous_challenge")
    assert not (event / ".ctf").exists()


def test_missing_stale_revision_blocks_confirmation(workspace):
    event, fixture, call = workspace
    assert call("init", payload=fixture)["ok"]
    assert call("solve", CHALLENGE, payload=request("start", 0))["ok"]
    assert call("candidate", CHALLENGE, payload=request("pending", 1, attempt="A001", value="sample"))["ok"]
    update = event_change("revision", 1, [
        {"kind": "challenge", "challenge_id": CHALLENGE, "set": {"statement": "Updated."}},
    ])
    assert call("update", "--apply", payload=update)["ok"]
    marker = event / ".ctf" / "event.json"
    damaged = json.loads(marker.read_bytes())
    damaged["work_revisions"].clear()
    marker.write_text(json.dumps(damaged))
    flags = event / "challenges" / CHALLENGE / "flags.json"
    before = flags.read_bytes()
    call("accept", CHALLENGE, payload=request(
        "accept", 2, attempt="A001", expected_event_revision=2, candidate_id="C1",
        feedback="Manual confirmation", confirmed=True,
    ), expect="corrupt_data")
    assert flags.read_bytes() == before


def test_initial_message_id_is_reserved(workspace):
    event, fixture, call = workspace
    fixture["source"]["message_id"] = "initial"
    assert call("init", payload=fixture)["ok"]
    change = event_change("rename", 1, [{"kind": "event", "set": {"name": "Different"}}],
                          message_id="initial")
    call("update", "--apply", payload=change, expect="source_conflict")
    assert call("history")["data"]["revision"] == 1
