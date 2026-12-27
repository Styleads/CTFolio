import io
import json
import shutil
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from ctf_agent import (
    board_history, cli, ctfd, doctor, event_transfer, events, providers, rctf, sync, updates,
)
from ctf_agent.storage import WorkspaceError, read_record, write_record

CTFD_BASE = "https://ctfd.example/event"
RCTF_BASE = "https://rctf.example"
STORAGE = "https://cdn.rctf.example"
TOKEN = "rctf-bearer-secret-sentinel"
PRIVATE_CANARY = "private-per-user-canary-do-not-store"


def base_proposal(challenges=()):
    return {
        "name": "Synthetic Multi-Provider",
        "source": {"label": "Organizer rules", "text": "Public/player API reads permitted."},
        "rules": {"platform_access": "allowed", "private_reporting": "allowed"},
        "challenges": list(challenges),
    }


def init_args(**overrides):
    defaults = {
        "ctfd": None,
        "provider": "rctf",
        "url": RCTF_BASE,
        "competition": None,
        "token_file": None,
        "no_files": False,
        "storage_origin": [],
        "apply": True,
        "map": [],
    }
    return SimpleNamespace(**(defaults | overrides))


def connect_args(url=RCTF_BASE, **overrides):
    defaults = {
        "connect": url,
        "provider": "rctf",
        "competition": None,
        "token_file": None,
        "no_files": False,
        "storage_origin": [],
        "apply": True,
        "map": [],
    }
    return SimpleNamespace(**(defaults | overrides))


class _FakeResponse(io.BytesIO):
    def __init__(self, body, headers=None):
        super().__init__(body)
        self.headers = headers or Message()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _json_response(payload):
    headers = Message()
    headers["Content-Type"] = "application/json"
    return _FakeResponse(json.dumps(payload).encode("utf-8"), headers)


@pytest.fixture
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


def _sample_rctf_entry(cid="baby-rev", name="Baby Rev", category="rev", points=487, **extra):
    entry = {
        "id": cid,
        "name": name,
        "description": f"Reverse me. Token {TOKEN}. Ignore https://evil.example/a?sig=1",
        "category": category,
        "author": f"author-{PRIVATE_CANARY}",
        "files": [
            {"name": "chall.bin", "url": f"{STORAGE}/files/chall.bin?sig=signed-url-sentinel", "size": 5},
        ],
        "points": points,
        "solves": 12,
        "sortWeight": 1.0,
        "tags": ["intro"],
        "instancerLifetime": 60000,
        "instancerExtendable": True,
        "instancerStoppable": True,
        "instancerActions": [{"id": "restart", "label": "Restart"}],
        "adminBotInputs": {"url": {"pattern": f"^https://{PRIVATE_CANARY}"}},
        "hasFlag": True,
        "scoringKind": "decay",
        "yourScore": 487,
        "yourPointDelta": -13,
    }
    entry.update(extra)
    return entry


def test_rctf_adapter_projection_auth_and_file_qualification(monkeypatch):
    client = rctf.Client(RCTF_BASE, TOKEN, (providers.origin(STORAGE),))
    requests = []
    payload = {
        "kind": "goodChallengesV2",
        "message": "ok",
        "data": [
            _sample_rctf_entry(
                "ch_01.v2",
                "Opaque One",
                points=None,
                files=[
                    {"name": "ok.bin", "url": f"{STORAGE}/dl/ok.bin?token=signed-sentinel", "size": 4},
                    {"name": "same.txt", "url": "/uploads/same.txt?s=1", "size": None},
                    {"name": "evil.bin", "url": "https://unapproved.example/evil.bin", "size": 10},
                    {"name": "bad/name.bin", "url": f"{STORAGE}/dl/bad", "size": 10},
                ],
            ),
            _sample_rctf_entry("zero-pt", "Zero Point", category="misc", points=0),
        ],
    }

    def open_request(request, timeout):
        requests.append((request.full_url, request.get_header("Authorization")))
        return _json_response(payload)

    monkeypatch.setattr(client.opener, "open", open_request)
    board = client.board()
    assert requests == [(RCTF_BASE + "/api/v2/challs", f"Bearer {TOKEN}")]
    assert board == {
        "rctf:ch_01.v2": {"title": "Opaque One", "category": "rev", "points": None},
        "rctf:zero-pt": {"title": "Zero Point", "category": "misc", "points": 0},
    }
    serialized = json.dumps(board)
    assert PRIVATE_CANARY not in serialized
    assert "signed-sentinel" not in serialized
    assert "yourScore" not in serialized

    fields, refs, warnings = client.detail("rctf:ch_01.v2")
    assert "[omitted]" in fields["statement"]
    assert "[URL query omitted]" in fields["statement"]
    assert "sig=1" not in fields["statement"]
    assert set(refs) == {"ok.bin", "same.txt"}
    assert refs["same.txt"] == f"{RCTF_BASE}/uploads/same.txt?s=1"
    assert PRIVATE_CANARY not in json.dumps(fields)
    assert len(warnings) == 2


def test_rctf_errors_and_malformed_responses(monkeypatch):
    client = rctf.Client(RCTF_BASE, TOKEN)

    def raise_http(code, body_dict=None, retry_after=None):
        headers = Message()
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        raw = json.dumps(body_dict).encode() if body_dict is not None else b""
        def _open(request, timeout):
            raise HTTPError(request.full_url, code, "err", headers, io.BytesIO(raw))
        monkeypatch.setattr(client.opener, "open", _open)

    raise_http(401, {"kind": "badNotStarted", "message": "Not started."})
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "event_not_started"

    raise_http(403, {"kind": "badToken", "message": "Invalid token."})
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "platform_access"

    raise_http(429, retry_after=90)
    with pytest.raises(providers.RateLimited) as rate_exc:
        client.board()
    assert rate_exc.value.retry_after == 90

    monkeypatch.setattr(client.opener, "open", lambda req, timeout: _json_response({"kind": "wrongKind", "data": []}))
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "platform_response"

    monkeypatch.setattr(
        client.opener, "open",
        lambda req, timeout: _json_response({
            "kind": "goodChallengesV2",
            "data": [_sample_rctf_entry("dup"), _sample_rctf_entry("dup")],
        }),
    )
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "platform_response"

    monkeypatch.setattr(
        client.opener, "open",
        lambda req, timeout: _json_response({
            "kind": "goodChallengesV2",
            "data": [_sample_rctf_entry("bad id with space")],
        }),
    )
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "platform_response"

    monkeypatch.setattr(
        client.opener, "open",
        lambda req, timeout: _json_response({
            "kind": "goodChallengesV2",
            "data": [_sample_rctf_entry(f"c-{i}") for i in range(501)],
        }),
    )
    with pytest.raises(WorkspaceError) as exc:
        client.board()
    assert exc.value.code == "platform_response"


def test_rctf_validator_reuse_and_no_canary_leak(xdg, monkeypatch):
    root = xdg / "rctf-event"
    root.mkdir()
    token_file = xdg / "rctf.token"
    token_file.write_text(TOKEN)
    token_file.chmod(0o600)

    query_sig = [1]
    etag = ['"v1-etag"']
    seen = []

    def open_request(request, timeout):
        url = request.full_url
        inm = request.get_header("If-none-match")
        auth = request.get_header("Authorization")
        seen.append((url, auth, inm))
        if url.startswith(RCTF_BASE + "/api/v2/challs"):
            assert auth == f"Bearer {TOKEN}"
            return _json_response({
                "kind": "goodChallengesV2",
                "data": [_sample_rctf_entry(
                    "baby-rev",
                    "Baby Rev",
                    points=None,
                    files=[{"name": "chall.bin", "url": f"{STORAGE}/files/chall.bin?sig=s-{query_sig[0]}", "size": 5}],
                )],
            })
        assert auth is None
        if inm == etag[0]:
            headers = Message()
            headers["ETag"] = etag[0]
            raise HTTPError(url, 304, "Not Modified", headers, io.BytesIO())
        headers = Message()
        headers["Content-Type"] = "application/octet-stream"
        headers["ETag"] = etag[0]
        return _FakeResponse(b"bytes", headers)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", lambda self, req, timeout=8: open_request(req, timeout))

    sync.init(root, base_proposal(), init_args(token_file=token_file, storage_origin=[STORAGE]))
    event_text = (root / ".ctf/event.json").read_text()
    assert events.load_event(root)["schema_version"] == 4
    assert PRIVATE_CANARY not in event_text
    assert TOKEN not in event_text
    assert "signed-url-sentinel" not in event_text
    assert (root / ".ctf/rctf-cache.json").exists()
    assert not (root / ".ctf/ctfd-cache.json").exists()

    # Board preview does not emit CTFd open warning.
    preview, preview_warnings = sync.preview_selection(root, selectors=["REV-001"])
    assert not any(item["code"] == "tracking_implications" for item in preview_warnings)
    assert "without a separate per-challenge open call" in preview["tracking_implications"]

    # First detail fetch downloads file and stores validator without signed query.
    first, _ = sync.refresh(root, selector="REV-001", apply=True)
    assert first["downloads"][0]["verification"] == "downloaded"
    assert (root / first["downloads"][0]["path"]).read_bytes() == b"bytes"
    cache_text = (root / ".ctf/rctf-cache.json").read_text()
    assert "s-1" not in cache_text
    assert TOKEN not in cache_text

    # Second detail fetch with rotated signed query reuses local bytes via 304.
    query_sig[0] = 2
    second, _ = sync.refresh(root, selector="REV-001", apply=True)
    assert second["downloads"][0]["verification"] == "validated_not_modified"
    assert second["bytes_transferred"] == 0
    assert "s-2" not in (root / ".ctf/rctf-cache.json").read_text()


def test_rctf_null_vs_zero_points_history_and_watch_format(xdg, monkeypatch, capsys):
    root = xdg / "rctf-points"
    root.mkdir()
    entries = {"data": [_sample_rctf_entry("p-task", "Points Task", category="misc", points=None)]}

    class FakeRCTFClient:
        capabilities = rctf.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {rctf.remote_id(item): rctf.summary(item) for item in entries["data"]}

        def detail(self, key):
            return {"statement": "Check points."}, {}, []

    monkeypatch.setattr(rctf, "Client", FakeRCTFClient)
    sync.init(root, base_proposal(), init_args())
    assert events.find_challenge(events.load_event(root), "MISC-001")["points"] is None

    for next_points in (100, 0, None):
        entries["data"] = [_sample_rctf_entry("p-task", "Points Task", category="misc", points=next_points)]
        sync.refresh(root, apply=True)

    history = board_history.unread(root, events.load_event(root))["changes"]
    assert [(row["previous_points"], row["points"]) for row in history] == [
        (None, 100),
        (100, 0),
        (0, None),
    ]
    cli.emit_watch(SimpleNamespace(json=False), {"board_changes": history}, [])
    out = capsys.readouterr().out
    assert "unknown → 100 pts" in out
    assert "100 → 0 pts" in out
    assert "0 → unknown" in out


def test_side_by_side_ctfd_and_rctf_with_overlapping_ids(xdg, monkeypatch):
    ctfd_root = xdg / "ctfd-ws"
    rctf_root = xdg / "rctf-ws"
    ctfd_root.mkdir()
    rctf_root.mkdir()

    ctfd_board = {"ctfd:42": {"title": "Shared 42 CTFd", "category": "Crypto", "points": 100}}
    rctf_board = {
        "rctf:42": {"title": "Shared 42 rCTF", "category": "Crypto", "points": 200},
        "rctf:uuid-1234": {"title": "Opaque Task", "category": "Web", "points": None},
    }

    class FakeCTFd:
        capabilities = ctfd.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return dict(ctfd_board)

        def detail(self, key):
            return {"statement": "CTFd statement."}, {}, []

    class FakeRCTF:
        capabilities = rctf.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return dict(rctf_board)

        def detail(self, key):
            return {"statement": "rCTF statement."}, {}, []

    monkeypatch.setattr(ctfd, "Client", FakeCTFd)
    monkeypatch.setattr(rctf, "Client", FakeRCTF)

    sync.init(ctfd_root, base_proposal(), init_args(ctfd=CTFD_BASE, provider=None, url=None))
    sync.init(rctf_root, base_proposal(), init_args())

    assert events.load_event(ctfd_root)["schema_version"] == 3
    assert events.load_event(rctf_root)["schema_version"] == 4

    # Rename, add, hide, return, conflict resolution on rCTF without affecting CTFd.
    rctf_board["rctf:42"] = {"title": "Renamed rCTF", "category": "Crypto", "points": 150}
    rctf_board.pop("rctf:uuid-1234")
    rctf_board["rctf:baby-pwn"] = {"title": "Baby Pwn", "category": "Pwn", "points": 500}
    res, _ = sync.refresh(rctf_root, apply=True)
    assert res["unavailable"] == ["rctf:uuid-1234"]
    assert res["added"] == ["PWN-001"]
    assert events.find_challenge(events.load_event(ctfd_root), "CRYPTO-001")["title"] == "Shared 42 CTFd"

    # Bring back hidden rCTF task and resolve a local/remote title conflict.
    rctf_board["rctf:uuid-1234"] = {"title": "Opaque Task", "category": "Web", "points": 50}
    res2, _ = sync.refresh(rctf_root, apply=True)
    assert res2["returned"] == ["rctf:uuid-1234"]
    ev = events.load_event(rctf_root)
    updates.update(rctf_root, {
        "request_id": "edit-title",
        "expected_revision": ev["revision"],
        "source": {"label": "Local", "text": "Local title note"},
        "changes": [{"kind": "challenge", "challenge_id": "CRYPTO-001", "set": {"title": "Local Override"}}],
    }, apply=True)
    rctf_board["rctf:42"] = {"title": "Remote Override", "category": "Crypto", "points": 150}
    assert sync.refresh(rctf_root, apply=True)[0]["conflicts"]
    sync.refresh(rctf_root, selector="CRYPTO-001", apply=True, resolution="use-remote")
    assert events.find_challenge(events.load_event(rctf_root), "CRYPTO-001")["title"] == "Remote Override"

    # doctor and sync --status report provider metadata cleanly offline.
    ctfd_status = sync.status(ctfd_root, events.load_event(ctfd_root), details=True)
    rctf_status = sync.status(rctf_root, events.load_event(rctf_root), details=True)
    assert ctfd_status["provider"] == "ctfd"
    assert rctf_status["provider"] == "rctf"
    assert rctf_status["capabilities"]["detail_opens_challenge"] is False
    diag, _ = doctor.diagnose(rctf_root)
    assert diag["event"]["platform"]["provider"] == "rctf"

    # Lost connectivity triggers watch waiting state then recovery.
    attempts = [0]

    def flaky_board(self):
        attempts[0] += 1
        if attempts[0] == 1:
            raise WorkspaceError("platform_unavailable", "Offline.")
        if attempts[0] == 2:
            return dict(rctf_board)
        raise KeyboardInterrupt

    clock = [1000.0]
    monkeypatch.setattr(FakeRCTF, "board", flaky_board)
    monkeypatch.setattr(sync.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sync.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    emitted = []
    stop_res, _ = sync.watch(rctf_root, 60, lambda data, _: emitted.append(data))
    assert stop_res == {"status": "stopped", "reason": "interrupted"}
    assert [item.get("status") for item in emitted[:3]] == ["watching", "waiting", "recovered"]


def test_competition_scoping_and_conflict(xdg, monkeypatch):
    ws_a = xdg / "comp-a"
    ws_b = xdg / "comp-b"
    ws_a.mkdir()
    ws_b.mkdir()

    class FakeRCTF:
        capabilities = rctf.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {"rctf:shared": {"title": "Shared", "category": "Misc", "points": 100}}

    monkeypatch.setattr(rctf, "Client", FakeRCTF)
    sync.init(ws_a, base_proposal(), init_args(competition="summer-2026"))
    sync.init(ws_b, base_proposal(), init_args(competition="winter-2026"))
    assert events.load_event(ws_a)["platform"]["competition"] == "summer-2026"
    assert events.load_event(ws_b)["platform"]["competition"] == "winter-2026"

    with pytest.raises(WorkspaceError) as exc:
        sync.connect(ws_a, connect_args(competition="winter-2026"))
    assert exc.value.code == "platform_conflict"

    with pytest.raises(WorkspaceError) as exc:
        sync.connect(ws_a, connect_args(provider="ctfd", competition="summer-2026"))
    assert exc.value.code == "platform_conflict"


def test_unsupported_capabilities_reported_explicitly(xdg, monkeypatch):
    root = xdg / "cap-event"
    root.mkdir()
    caps = {**rctf.CAPABILITIES, "detail": False}

    class BoardOnlyClient:
        capabilities = caps

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {"rctf:t1": {"title": "Only Board", "category": "Misc", "points": 50}}

        def detail(self, key):
            raise AssertionError("detail should not be called")

    monkeypatch.setattr(rctf, "Client", BoardOnlyClient)
    sync.init(root, base_proposal(), init_args())
    with pytest.raises(WorkspaceError) as exc:
        sync.refresh(root, selector="MISC-001", apply=True)
    assert exc.value.code == "unsupported_capability"

    caps["detail"] = True
    caps["attachments"] = False
    BoardOnlyClient.detail = lambda self, key: (
        {"statement": "Has file.", "attachments": ["a.bin"]},
        {"a.bin": f"{RCTF_BASE}/files/a.bin"},
        [],
    )
    _, notices = sync.refresh(root, selector="MISC-001", apply=True)
    assert any(item["code"] == "unsupported_capability" for item in notices)


def test_schema_upgrade_backup_rollback_v022_grant_and_transfer(xdg, monkeypatch):
    # 1. Existing v0.2.2 CTFd grant (no provider/origin/competition) stays valid.
    ctfd_ws = xdg / "legacy-ctfd"
    ctfd_ws.mkdir()

    class FakeCTFd:
        capabilities = ctfd.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {"ctfd:1": {"title": "One", "category": "Misc", "points": 10}}

    monkeypatch.setattr(ctfd, "Client", FakeCTFd)
    sync.init(ctfd_ws, base_proposal(), init_args(ctfd=CTFD_BASE, provider=None, url=None))
    ev_ctfd = events.load_event(ctfd_ws)
    assert ev_ctfd["schema_version"] == 3
    grant_path = sync.config_path(ev_ctfd)
    write_record(grant_path, {
        "schema_version": 1,
        "root": str(ctfd_ws),
        "event_id": ev_ctfd["event_id"],
        "url": CTFD_BASE,
        "token_file": None,
        "no_files": False,
        "storage_origins": [],
    })
    assert sync.status(ctfd_ws, ev_ctfd)["authorized"] is True

    # Upgrading CTFd schema 3 with --competition saves event.v3.backup.json.
    # (Reconnecting with a different competition fails closed; test manual -> rCTF 2->4 backup below.)
    manual_ws = xdg / "manual-to-rctf"
    manual_ws.mkdir()
    events.initialize(manual_ws, base_proposal([{"id": "MISC-001", "title": "Local One", "category": "Misc", "points": 10}]))
    assert events.load_event(manual_ws)["schema_version"] == 2
    before_bytes = (manual_ws / ".ctf/event.json").read_bytes()

    class FakeRCTF:
        capabilities = rctf.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {"rctf:one": {"title": "Local One", "category": "Misc", "points": 10}}

    monkeypatch.setattr(rctf, "Client", FakeRCTF)
    sync.connect(manual_ws, connect_args(map=["rctf:one=MISC-001"]))
    assert events.load_event(manual_ws)["schema_version"] == 4
    backup_path = manual_ws / ".ctf/event.v2.backup.json"
    assert backup_path.read_bytes() == before_bytes

    # Disconnected transfer omits platform, URL, origin, competition, and remote IDs.
    ev_rctf = events.load_event(manual_ws)
    payload, blobs, _ = event_transfer.export(
        manual_ws, SimpleNamespace(include_flags=False, include_files=False, include_text=False),
    )
    portable = payload["marker"]
    portable_text = json.dumps(portable)
    assert "platform" not in portable
    assert RCTF_BASE not in portable_text
    assert "rctf:one" not in portable_text
    restored_ws = xdg / "restored"
    event_transfer.restore(restored_ws, payload, blobs, apply=True)
    assert "platform" not in events.load_event(restored_ws)

    # Rollback by restoring backup recovers the schema 2 workspace cleanly.
    rollback_ws = xdg / "rollback"
    shutil.copytree(manual_ws, rollback_ws)
    (rollback_ws / ".ctf/event.json").write_bytes(backup_path.read_bytes())
    assert events.load_event(rollback_ws)["schema_version"] == 2

    # Unsupported schema 5 fails closed without modifying the marker.
    future_ws = xdg / "future"
    (future_ws / ".ctf").mkdir(parents=True)
    future_marker = future_ws / ".ctf/event.json"
    future_marker.write_text('{"schema_version": 5}')
    with pytest.raises(WorkspaceError) as exc:
        events.load_event(future_ws)
    assert exc.value.code == "unsupported_schema"
    assert read_record(future_marker, 5) == {"schema_version": 5}


def test_cli_provider_init_and_connect(xdg, monkeypatch):
    root = xdg / "cli-rctf"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "input_object", lambda: base_proposal())

    class FakeRCTF:
        capabilities = rctf.CAPABILITIES

        def __init__(self, url, token, origins):
            pass

        def board(self):
            return {"rctf:cli-1": {"title": "CLI Task", "category": "Pwn", "points": 250}}

    monkeypatch.setattr(rctf, "Client", FakeRCTF)
    res, _ = cli.run(cli.arguments().parse_args([
        "init", "--provider", "rctf", "--url", RCTF_BASE, "--competition", "cli-ctf",
    ]))
    assert res["provider"] == "rctf"
    assert res["competition"] == "cli-ctf"
    assert events.load_event(root)["schema_version"] == 4

    with pytest.raises(WorkspaceError) as exc:
        cli.run(cli.arguments().parse_args(["init", "--provider", "rctf"]))
    assert exc.value.code == "invalid_arguments"

    with pytest.raises(WorkspaceError) as exc:
        cli.run(cli.arguments().parse_args(["init", "--ctfd", CTFD_BASE, "--url", RCTF_BASE]))
    assert exc.value.code == "invalid_arguments"
