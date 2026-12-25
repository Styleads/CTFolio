import json
from types import SimpleNamespace

import pytest

from ctf_agent import attachments, ctfd, event_transfer, events, reports, sync, updates
from ctf_agent.storage import WorkspaceError

BASE = "https://event.example/ctf"
PRIVATE = "private-token-sentinel"


def task(title="Paper trail", points=100):
    return {"title": title, "category": "Forensics", "points": points}


def args(**values):
    return SimpleNamespace(**({"ctfd": BASE, "connect": BASE, "token_file": None, "no_files": False,
                               "storage_origin": [], "apply": True, "map": []} | values))


@pytest.fixture
def linked(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "event"
    root.mkdir()
    source = {"name": "Synthetic", "source": {"label": "Test", "text": "Synthetic rules"},
              "rules": {"platform_access": "allowed", "private_reporting": "allowed"},
              "challenges": []}
    fake = SimpleNamespace(tasks={}, statement="Read the receipt.", content=b"first", calls=[])

    class Client:
        def __init__(self, url, token, origins):
            assert url == BASE
            fake.calls.append(("connect", token))

        def board(self):
            fake.calls.append(("board", None))
            return fake.tasks.copy()

        def detail(self, key):
            fake.calls.append(("detail", key))
            return {"statement": fake.statement, "attachments": ["receipt.txt"]}, {
                "receipt.txt": BASE + "/files/receipt.txt?token=signed-file-sentinel"}, []

        def get(self, reference, limit, *, attachment):
            assert attachment
            assert len(fake.content) <= limit
            return fake.content

    monkeypatch.setattr(ctfd, "Client", Client)
    return root, source, fake


def test_empty_board_growth_and_replacement_files(linked):
    root, source, fake = linked
    sync.init(root, source, args())
    assert events.current(events.load_event(root))["challenges"] == []
    assert not [call for call in fake.calls if call[0] == "detail"]
    fake.tasks.update({"ctfd:42": task(), "ctfd:43": task(), "ctfd:44": None})
    preview, _ = sync.refresh(root)
    assert preview["added"] == ["FORENSICS-001", "FORENSICS-002"]
    assert events.load_event(root)["revision"] == 1
    result, _ = sync.refresh(root, apply=True)
    assert result["added"] == preview["added"]
    assert result["locked"] == 1
    assert not sync.refresh(root, apply=True)[0]["changes"]
    key = result["added"][0]
    first, _ = sync.refresh(root, selector=key, apply=True)
    assert (root / first["downloads"][0]["path"]).read_bytes() == b"first"
    fake.statement = "Read the corrected receipt."
    fake.content = b"second"
    second, _ = sync.refresh(root, selector=key, apply=True)
    assert second["downloads"][0]["version"] == 2
    event = events.load_event(root)
    assert events.work_revision(event, key) == second["revision"]
    fake.tasks["ctfd:42"] = None
    assert sync.refresh(root, apply=True)[0]["unavailable"] == ["ctfd:42"]
    fake.tasks["ctfd:42"] = task("New title", 75)
    assert sync.refresh(root, apply=True)[0]["returned"] == ["ctfd:42"]
    event = events.load_event(root)
    assert events.find_challenge(event, key)["aliases"] == ["Paper trail"]
    assert len(attachments.list_attachments(event, key)) == 1
    assert "signed-file-sentinel" not in (root / ".ctf/event.json").read_text()


def test_mapping_conflicts_and_transfer(linked, tmp_path):
    root, source, fake = linked
    source["challenges"] = [{"id": "MISC-001", **task()}]
    events.initialize(root, source)
    fake.tasks["ctfd:42"] = task()
    assert sync.connect(root, args())[0]["conflicts"]
    sync.connect(root, args(map=["ctfd:42=MISC-001"]))
    assert (root / ".ctf/event.v2.backup.json").exists()
    event = events.load_event(root)
    updates.update(root, {"request_id": "manual-title", "expected_revision": event["revision"],
                         "source": {"label": "Organizer", "text": "Local title"},
                         "changes": [{"kind": "challenge", "challenge_id": "MISC-001",
                                      "set": {"title": "Local title"}}]}, apply=True)
    fake.tasks["ctfd:42"] = task("Remote title")
    assert sync.refresh(root, apply=True)[0]["conflicts"]
    event = events.load_event(root)
    assert events.find_challenge(event, "MISC-001")["title"] == "Local title"
    sync.refresh(root, selector="MISC-001", apply=True, resolution="use-remote")
    event = events.load_event(root)
    assert events.find_challenge(event, "MISC-001")["title"] == "Remote title"
    portable = event_transfer.portable_marker(event, False, False)
    assert "platform" not in portable
    assert BASE not in json.dumps(portable)
    copied = tmp_path / "copy"
    copied.mkdir()
    from shutil import copytree
    copytree(root / ".ctf", copied / ".ctf")
    before = len(fake.calls)
    assert sync.automatic(copied) == []
    assert len(fake.calls) == before
    reports.finish(root)
    with pytest.raises(WorkspaceError, match="cutoff"):
        sync.refresh(root, apply=True)


def test_private_token_and_large_board(linked, tmp_path):
    root, source, fake = linked
    token = tmp_path / "secret"
    token.write_text(PRIVATE)
    token.chmod(0o600)
    sync.init(root, source, args(token_file=token))
    fake.tasks.update({f"ctfd:{number}": task(str(number)) for number in range(1, 132)})
    refresh, _ = sync.refresh(root, apply=True)
    assert len(refresh["added"]) == 131
    event = events.load_event(root)
    assert event["revision"] == 4
    assert len(event_transfer.portable_marker(event, False, False)["current"]["challenges"]) == 131
    assert ("connect", PRIVATE) in fake.calls
    assert PRIVATE not in (root / ".ctf/event.json").read_text()
    token.chmod(0o644)
    with pytest.raises(WorkspaceError, match="owner-only"):
        sync.refresh(root)
    sync.disconnect(root, True)
    assert not sync.status(root, events.load_event(root))["authorized"]


def test_adapter_rejects_unsafe_files_and_paginates(monkeypatch):
    client = ctfd.Client(BASE, PRIVATE)
    payloads = iter([
        {"data": [{"id": 1, "name": "One", "category": "Misc", "value": 20}],
         "meta": {"pagination": {"page": 1, "pages": 2}}},
        {"data": [{"id": 2, "type": "hidden"}], "meta": {"pagination": {"page": 2, "pages": 2}}},
        {"data": {"id": 1, "description": f"{PRIVATE} https://event.example/files/x?token=secret",
                  "files": ["/ctf/files/ok.txt?token=another-secret", "https://other.example/secret",
                            "/ctf/files/%2e%2e/blocked", "/ctf/files/d%2Fx"]}},
    ])
    urls = []

    def response(url):
        urls.append(url)
        return next(payloads)

    monkeypatch.setattr(client, "response", response)
    assert client.board() == {"ctfd:1": {"title": "One", "category": "Misc", "points": 20}, "ctfd:2": None}
    assert urls[-1].endswith("?page=2")
    fields, references, warnings = client.detail("ctfd:1")
    assert fields["statement"] == "[omitted] [URL query omitted]"
    assert list(references) == ["ok.txt"]
    assert len(warnings) == 3


def test_watch_exits_on_cutoff(linked, monkeypatch):
    root, source, fake = linked
    fake.tasks["ctfd:42"] = task()
    sync.init(root, source, args())
    output = []
    monkeypatch.setattr(sync.time, "sleep", lambda _: reports.finish(root))
    result, warnings = sync.watch(root, 60, lambda data, _: output.append(data))
    assert output[0]["status"] == "watching"
    assert result == {"status": "stopped", "reason": "event_finished"}
    assert warnings == []


def test_download_redirect_strips_authorization(monkeypatch):
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError

    allowed = "https://assets.example"
    client = ctfd.Client(BASE, PRIVATE, (ctfd.origin(allowed),))
    requests = []

    class Response(BytesIO):
        headers = Message()

    def open_request(request, timeout):
        requests.append((request.full_url, request.get_header("Authorization")))
        if len(requests) == 1:
            headers = Message()
            headers["Location"] = f"{allowed}/receipt?signature=test"
            raise HTTPError(request.full_url, 302, "redirect", headers, BytesIO())
        response = Response(b"receipt")
        response.headers["Content-Type"] = "application/octet-stream"
        return response

    monkeypatch.setattr(client.opener, "open", open_request)
    assert client.get(BASE + "/files/receipt", 32, attachment=True) == b"receipt"
    assert requests == [(BASE + "/files/receipt", None), (allowed + "/receipt?signature=test", None)]
    requests.clear()
    client.storage_origins = ()
    with pytest.raises(WorkspaceError, match="unapproved"):
        client.get(BASE + "/files/receipt", 32, attachment=True)
    assert len(requests) == 1


def test_cli_auto_refresh_and_offline(linked, monkeypatch):
    from ctf_agent import cli

    root, source, fake = linked
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "input_object", lambda: source)
    now = [1000]
    monkeypatch.setattr(sync.time, "time", lambda: now[0])
    cli.run(cli.arguments().parse_args(["init", "--ctfd", BASE]))
    fake.tasks["ctfd:42"] = task()
    result, _ = cli.run(cli.arguments().parse_args(["status", "--offline"]))
    assert result["counts"]["UNATTEMPTED"] == 0
    now[0] += sync.BOARD_TTL
    result, _ = cli.run(cli.arguments().parse_args(["status"]))
    assert result["counts"]["UNATTEMPTED"] == 1
    assert not any(kind == "detail" for kind, _ in fake.calls)
    context, _ = cli.run(cli.arguments().parse_args(["context", "FORENSICS-001"]))
    assert (root / context["attachments"][0]["path"]).read_bytes() == b"first"
    total = len(fake.calls)
    cli.run(cli.arguments().parse_args(["context", "FORENSICS-001"]))
    assert len(fake.calls) == total


def test_rate_limit_defers_other_writers(linked, monkeypatch):
    root, source, fake = linked
    sync.init(root, source, args())
    monkeypatch.setattr(sync.time, "time", lambda: 1_000)

    def limited(self):
        raise ctfd.RateLimited(120)

    monkeypatch.setattr(ctfd.Client, "board", limited)
    with pytest.raises(ctfd.RateLimited):
        sync.refresh(root, apply=True)
    calls = len(fake.calls)
    with pytest.raises(ctfd.RateLimited) as error:
        sync.refresh(root, apply=True)
    assert error.value.retry_after == 120
    assert len(fake.calls) == calls
    assert events.load_event(root)["revision"] == 1


def test_authenticated_get_sets_json_content_type(monkeypatch):
    from email.message import Message
    from io import BytesIO

    client = ctfd.Client(BASE, PRIVATE)

    class Response(BytesIO):
        headers = Message()

    def open_request(request, timeout):
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"Token {PRIVATE}"
        assert request.get_header("Content-type") == "application/json"
        response = Response(b'{"success":true,"data":[]}')
        response.headers["Content-Type"] = "application/json"
        return response

    monkeypatch.setattr(client.opener, "open", open_request)
    assert client.board() == {}


def test_linked_identity_cannot_be_detached_by_manual_update(linked):
    root, source, fake = linked
    fake.tasks["ctfd:42"] = task()
    sync.init(root, source, args())
    marker = root / ".ctf/event.json"
    before = marker.read_bytes()
    with pytest.raises(WorkspaceError, match="platform ID"):
        updates.update(root, {"request_id": "detach", "expected_revision": 1,
                              "source": source["source"],
                              "changes": [{"kind": "challenge", "challenge_id": "FORENSICS-001",
                                           "set": {"platform_id": None}}]}, apply=True)
    assert marker.read_bytes() == before


def test_mixed_init_and_linked_copy(linked, tmp_path):
    from shutil import copytree

    root, source, fake = linked
    source["challenges"] = [{"id": "CUSTOM-001", "platform_id": "ctfd:42", "title": "Paper trail"}]
    fake.tasks["ctfd:42"] = task()
    sync.init(root, source, args())
    assert events.find_challenge(events.load_event(root), "CUSTOM-001")["points"] == 100
    other = tmp_path / "another"
    copytree(root, other)
    sync.connect(other, args())
    for workspace in (other, root):
        assert sync.status(workspace, events.load_event(workspace))["authorized"]


def test_mapping_replay_and_bad_backup(linked):
    root, source, fake = linked
    source["challenges"] = [{"id": "LOCAL-001", **task()}]
    events.initialize(root, source)
    fake.tasks["ctfd:42"] = task()
    backup = root / ".ctf/event.v2.backup.json"
    backup.write_bytes(b"wrong")
    with pytest.raises(WorkspaceError, match="backup"):
        sync.connect(root, args(map=["ctfd:42=LOCAL-001"]))
    backup.unlink()
    sync.connect(root, args(map=["ctfd:42=LOCAL-001"]))
    before = events.load_event(root)
    sync.connect(root, args(map=["ctfd:42=LOCAL-001"]))
    assert events.load_event(root) == before


def test_partial_pagination_does_not_hide_previous_tasks(monkeypatch):
    client = ctfd.Client(BASE)
    pages = iter([{"data": [], "meta": {"pagination": {"page": 1, "pages": 3}}},
                  {"data": []}])
    monkeypatch.setattr(client, "response", lambda url: next(pages))
    with pytest.raises(WorkspaceError, match="incomplete"):
        client.board()


def test_board_changes_cross_client_acknowledgment(linked, monkeypatch):
    from ctf_agent import cli

    root, source, fake = linked
    monkeypatch.chdir(root)

    def command(*arguments):
        return cli.run(cli.arguments().parse_args(arguments))[0]

    fake.tasks.update({"ctfd:42": task(), "ctfd:43": None})
    sync.init(root, source, args())
    fake.tasks.update({"ctfd:42": None, "ctfd:43": task(), "ctfd:44": task()})
    output = []

    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(sync.time, "sleep", interrupt)
    assert sync.watch(root, 60, lambda data, _: output.append(data))[0]["reason"] == "interrupted"
    assert {item["kind"] for item in output[1]["board_changes"]} == {"unavailable", "unlocked", "new"}
    shown = command("sync", "--changes")
    assert len(shown["changes"]) == 3
    assert command("status", "--offline")["platform"]["unread_count"] == 3
    assert command("triage", "--offline")["platform"]["unread_count"] == 3
    fake.tasks["ctfd:42"] = task("Corrected title", 75)
    command("sync", "--apply")
    before = events.load_event(root)["revision"]
    command("sync", "--apply")
    assert events.load_event(root)["revision"] == before
    token = shown["ack_token"]
    command("sync", "--ack", token)
    command("sync", "--ack", token)
    unread = command("sync", "--changes")["changes"]
    assert [item["kind"] for item in unread] == ["returned", "renamed", "points"]


def test_offline_doctor_and_unopened_triage(linked, monkeypatch):
    from ctf_agent import cli

    root, source, fake = linked
    source["rules"]["ai_assistance"] = "allowed"
    fake.tasks["ctfd:42"] = task()
    now = [2000]
    monkeypatch.setattr(sync.time, "time", lambda: now[0])
    monkeypatch.chdir(root)
    sync.init(root, source, args())

    def command(*arguments):
        return cli.run(cli.arguments().parse_args(arguments))[0]

    calls = list(fake.calls)
    choice = command("triage", "--offline")["choices"][0]
    assert choice["detail_state"] == "UNOPENED"
    assert fake.calls == calls
    fake.statement = None
    command("sync", choice["id"], "--apply", "--no-files")
    assert command("triage", "--offline")["blocked"][0]["reasons"][0]["code"] == "MISSING_STATEMENT"
    check = command("doctor")["event"]["platform"]["details"][choice["id"]]
    assert check["last_success"] == 2000
    assert check["downloads"] == "disabled"

    def failed_download(*args, **kwargs):
        raise WorkspaceError("platform_unavailable", "private-test-sentinel")

    monkeypatch.setattr(ctfd.Client, "get", failed_download)
    command("sync", choice["id"], "--apply")

    def failed_board(*args, **kwargs):
        raise WorkspaceError("platform_access", "private-test-sentinel")

    monkeypatch.setattr(ctfd.Client, "board", failed_board)
    now[0] += sync.BOARD_TTL
    with pytest.raises(WorkspaceError, match="private-test-sentinel"):
        command("sync", "--apply")
    platform = command("doctor")["event"]["platform"]
    assert platform["board"]["stale"]
    assert platform["board"]["outcome"] == "platform_access"
    assert platform["board"]["last_success"] == 2000
    assert platform["board"]["last_attempt"] == now[0]
    assert platform["details"][choice["id"]]["downloads"] == "partial"
    assert platform["details"][choice["id"]]["missing_files"] == ["receipt.txt"]
    assert "private-test-sentinel" not in json.dumps(platform)


def test_watch_waits_then_recovers_and_rejects_duplicate(linked, monkeypatch):
    from ctf_agent.storage import writer_lock

    root, source, fake = linked
    sync.init(root, source, args())
    original_board = ctfd.Client.board
    attempts = []

    def board(client):
        attempts.append(None)
        if len(attempts) <= 2:
            raise WorkspaceError("platform_unavailable", "Connection lost.")
        return original_board(client)

    monkeypatch.setattr(ctfd.Client, "board", board)
    now = [0]
    monkeypatch.setattr(sync.time, "monotonic", lambda: now[0])

    def advance(delay):
        if len(attempts) >= 3:
            raise KeyboardInterrupt
        now[0] += delay

    monkeypatch.setattr(sync.time, "sleep", advance)
    with writer_lock(root / ".ctf", name="ctfd-watch.lock"):
        with pytest.raises(WorkspaceError, match="writer is active"):
            sync.watch(root, 60, lambda *_: pytest.fail("Second watcher started."))
    output = []
    sync.watch(root, 60, lambda data, _: output.append(data["status"]))
    assert output == ["watching", "waiting", "recovered"]
    assert events.load_event(root)["revision"] == 1


def test_board_history_survives_interruption_and_stays_private(linked, monkeypatch):
    from ctf_agent import board_history
    from ctf_agent.storage import read_record, write_record

    root, source, fake = linked
    fake.tasks["ctfd:42"] = task("Private board title sentinel")
    sync.init(root, source, args())
    marker = root / ".ctf" / "event.json"
    legacy = read_record(marker, 3)
    legacy.pop("board_tracking")
    write_record(marker, legacy)
    sync.refresh(root, apply=True)
    assert events.load_event(root)["revision"] == 1
    fake.tasks["ctfd:42"] = task("New title")

    def fail(path, record):
        if path == marker:
            raise OSError("interrupted before replacement")
        write_record(path, record)

    with monkeypatch.context() as scoped:
        scoped.setattr(sync, "write_record", fail)
        with pytest.raises(OSError, match="interrupted"):
            sync.refresh(root, apply=True)
    assert not board_history.unread(root, events.load_event(root))["changes"]

    sync.refresh(root, apply=True)
    current = events.load_event(root)
    unread = board_history.unread(root, current)
    assert [item["kind"] for item in unread["changes"]] == ["renamed"]
    portable = json.dumps(event_transfer.portable_marker(current, False, False))
    assert "board_changes" not in portable
    assert "Private board title sentinel" not in portable
    other_profile = root.parent / "second-profile"
    board_history.acknowledge(root, current, unread["ack_token"])
    monkeypatch.setenv("XDG_STATE_HOME", str(other_profile))
    assert board_history.unread(root, current) == unread


def test_future_cache_preserved_on_refresh(linked):
    root, source, fake = linked
    sync.init(root, source, args())
    path = root / ".ctf" / "ctfd-cache.json"
    future = b'{"schema_version": 3}'
    path.write_bytes(future)
    fake.tasks["ctfd:42"] = task()
    with pytest.raises(WorkspaceError) as error:
        sync.refresh(root, apply=True)
    assert error.value.code == "unsupported_schema"
    assert path.read_bytes() == future
    assert events.load_event(root)["revision"] == 1


def test_resolution_tracks_only_selected_observation(linked):
    from ctf_agent import board_history

    root, source, fake = linked
    source["rules"]["ai_assistance"] = "allowed"
    fake.tasks.update({"ctfd:42": task(), "ctfd:43": task("Other")})
    sync.init(root, source, args())
    fake.tasks["ctfd:42"] = task("Revised", 50)
    sync.refresh(root, selector="FORENSICS-001", apply=True, resolution="use-remote")
    fake.tasks["ctfd:42"] = task()
    sync.refresh(root, apply=True)
    rows = board_history.unread(root, events.load_event(root))["changes"]
    assert [row["kind"] for row in rows] == ["renamed", "points", "renamed", "points"]
    assert [row["points"] for row in rows] == [50, 50, 100, 100]


def test_selective_preview_zero_open_and_filters(linked, monkeypatch):
    from ctf_agent import cli

    root, source, fake = linked
    source["challenges"] = [{"id": "LOCAL-001", "title": "Manual only", "category": "Forensics"}]
    fake.tasks.update({
        "ctfd:10": {"title": "Disk image", "category": "Forensics", "points": 100},
        "ctfd:11": {"title": "Memory dump", "category": "Forensics", "points": 200},
        "ctfd:12": {"title": "Login bug", "category": "Web", "points": 150},
        "ctfd:13": {"title": "Hidden later", "category": "Forensics", "points": 300},
    })
    monkeypatch.chdir(root)
    sync.init(root, source, args())
    fake.tasks["ctfd:13"] = None
    sync.refresh(root, apply=True)

    def command(*arguments):
        return cli.run(cli.arguments().parse_args(arguments))

    # Open ctfd:10 once so it is already opened with one known registered file.
    command("sync", "FORENSICS-001", "--apply")
    fake.calls.clear()

    # Single-ID preview MUST NOT call client.detail().
    single, single_warnings = command("sync", "FORENSICS-002")
    assert single["applied"] is False
    assert single["summary"]["will_open"] == 1
    assert single["summary"]["tasks_with_unknown_file_count"] == 1
    assert any(item["code"] == "tracking_implications" for item in single_warnings)
    assert not [call for call in fake.calls if call[0] == "detail"]

    # Multi-ID preview including unlinked, unavailable, and already-opened tasks.
    multi, multi_warnings = command("sync", "LOCAL-001", "FORENSICS-001", "FORENSICS-002", "FORENSICS-003")
    assert {item["id"] for item in multi["tasks"]} == {"FORENSICS-001", "FORENSICS-002"}
    assert {item["reason"] for item in multi["skipped"]} == {"unlinked", "unavailable"}
    assert multi["summary"]["will_open"] == 1
    assert multi["summary"]["already_opened"] == 1
    assert multi["summary"]["files_requiring_download_to_verify"] == ["FORENSICS-001/receipt.txt"]
    assert any(item["code"] == "verification_requires_download" for item in multi_warnings)
    assert not [call for call in fake.calls if call[0] == "detail"]

    # Category preview with --no-files skips download-verification disclosures.
    cat_preview, _ = command("sync", "--category", "forensics", "--no-files")
    assert cat_preview["downloads_disabled"] is True
    assert cat_preview["summary"]["files_requiring_download_to_verify"] == []
    assert {item["id"] for item in cat_preview["tasks"]} == {"FORENSICS-001", "FORENSICS-002"}
    assert not [call for call in fake.calls if call[0] == "detail"]

    # Unscoped --incomplete never selects unrelated unopened tasks.
    inc_preview, _ = command("sync", "--incomplete")
    assert inc_preview["tasks"] == []

    # Scoped --incomplete includes unopened tasks in that category while skipping complete/unlinked/unavailable ones.
    scoped_inc, _ = command("sync", "--category", "forensics", "--incomplete")
    assert [item["id"] for item in scoped_inc["tasks"]] == ["FORENSICS-002"]
    assert {item["id"]: item["reason"] for item in scoped_inc["skipped"]} == {
        "LOCAL-001": "unlinked", "FORENSICS-001": "complete", "FORENSICS-003": "unavailable",
    }

    # Unknown category and conflicting CLI flag combinations fail cleanly.
    with pytest.raises(WorkspaceError) as err:
        command("sync", "--category", "nonexistent")
    assert err.value.code == "unknown_category"
    with pytest.raises(WorkspaceError) as err:
        command("sync", "--category", "web", "--status")
    assert err.value.code == "invalid_arguments"
    with pytest.raises(WorkspaceError) as err:
        command("sync", "FORENSICS-001", "FORENSICS-002", "--apply", "--resolve", "use-remote")
    assert err.value.code == "invalid_arguments"


def test_http_validator_reuse_signed_urls_and_disclosure(tmp_path, monkeypatch):
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError

    from ctf_agent import cli
    from ctf_agent.storage import read_record

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "event"
    root.mkdir()
    token = tmp_path / "token"
    token.write_text(PRIVATE)
    token.chmod(0o600)
    source = {"name": "Validators", "source": {"label": "Test", "text": "Rules"},
              "rules": {"platform_access": "allowed", "private_reporting": "allowed"},
              "challenges": []}
    query_sig = [1]
    mode = {"etag": '"v1-etag"', "last_modified": "Wed, 21 Oct 2015 07:28:00 GMT", "body": b"immutable-bytes",
            "send_validators": True}
    seen_headers = []

    class Response(BytesIO):
        def __init__(self, data, headers):
            super().__init__(data)
            self.headers = headers

    def fake_open(self, request, timeout):
        url = request.full_url
        if "/api/v1/challenges/" in url:
            assert request.get_header("Authorization") == f"Token {PRIVATE}"
            payload = {
                "success": True,
                "data": {
                    "id": 7, "name": "Evidence", "category": "Forensics", "value": 100,
                    "description": f"Fetch it. {PRIVATE}",
                    "files": [f"/ctf/files/doc.bin?token=signed-sentinel-{query_sig[0]}"],
                },
            }
            headers = Message()
            headers["Content-Type"] = "application/json"
            return Response(json.dumps(payload).encode(), headers)
        if url.endswith("/api/v1/challenges"):
            payload = {"success": True, "data": [{"id": 7, "name": "Evidence", "category": "Forensics", "value": 100}]}
            headers = Message()
            headers["Content-Type"] = "application/json"
            return Response(json.dumps(payload).encode(), headers)
        # Attachment request: Authorization must never be attached.
        assert request.get_header("Authorization") is None
        seen_headers.append((request.get_header("If-none-match"), request.get_header("If-modified-since")))
        if (mode["send_validators"] and request.get_header("If-none-match") == mode["etag"]):
            headers = Message()
            headers["ETag"] = mode["etag"]
            headers["Last-Modified"] = mode["last_modified"]
            raise HTTPError(url, 304, "Not Modified", headers, BytesIO())
        headers = Message()
        headers["Content-Type"] = "application/octet-stream"
        headers["Content-Length"] = str(len(mode["body"]))
        if mode["send_validators"]:
            headers["ETag"] = mode["etag"]
            headers["Last-Modified"] = mode["last_modified"]
        return Response(mode["body"], headers)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", fake_open)
    monkeypatch.chdir(root)
    sync.init(root, source, args(token_file=token))

    # First sync downloads file and caches validator without signed query tokens.
    first, _ = sync.refresh(root, selector="FORENSICS-001", apply=True)
    assert first["downloads"][0]["verification"] == "downloaded"
    assert first["bytes_transferred"] == len(b"immutable-bytes")
    assert seen_headers[-1] == (None, None)

    cache_text = (root / ".ctf" / "ctfd-cache.json").read_text()
    event_text = (root / ".ctf" / "event.json").read_text()
    assert "signed-sentinel" not in cache_text
    assert "signed-sentinel" not in event_text
    assert PRIVATE not in cache_text
    assert PRIVATE not in event_text
    cached = read_record(root / ".ctf" / "ctfd-cache.json", 2)
    assert cached["validators"]["ctfd:7"]["doc.bin"]["path"] == "/ctf/files/doc.bin"
    assert cached["validators"]["ctfd:7"]["doc.bin"]["etag"] == '"v1-etag"'

    # Signed query token rotates; origin + path still match, so 304 reuses local bytes with 0 budget cost.
    query_sig[0] = 2
    rev_before = events.load_event(root)["revision"]
    preview, preview_warnings = cli.run(cli.arguments().parse_args(["sync", "FORENSICS-001"]))
    assert preview["summary"]["files_requiring_download_to_verify"] == []
    assert not any(item["code"] == "verification_requires_download" for item in preview_warnings)

    second, second_warnings = sync.refresh(root, selector="FORENSICS-001", apply=True)
    assert seen_headers[-1] == ('"v1-etag"', "Wed, 21 Oct 2015 07:28:00 GMT")
    assert second["downloads"][0]["verification"] == "validated_not_modified"
    assert second["downloads"][0]["reused"] is True
    assert second["bytes_transferred"] == 0
    assert events.load_event(root)["revision"] == rev_before
    assert not any(item["code"] == "verification_downloaded" for item in second_warnings)

    # Server stops sending validators: download is required to verify and disclosed, with no duplicate version.
    mode["send_validators"] = False
    query_sig[0] = 3
    third, third_warnings = sync.refresh(root, selector="FORENSICS-001", apply=True)
    assert third["downloads"][0]["verification"] == "downloaded_unchanged"
    assert third["downloads"][0]["reused"] is True
    assert third["bytes_transferred"] == len(b"immutable-bytes")
    assert events.load_event(root)["revision"] == rev_before
    assert any(item["code"] == "verification_downloaded" for item in third_warnings)
    assert len(attachments.list_attachments(events.load_event(root), "FORENSICS-001")) == 1
    # Validator cleared when server stopped supplying it.
    assert "ctfd:7" not in read_record(root / ".ctf" / "ctfd-cache.json", 2).get("validators", {})
    assert "signed-sentinel" not in (root / ".ctf" / "ctfd-cache.json").read_text()


def test_replacement_preserves_bytes_and_missing_or_corrupt_local_recovery(linked):
    root, source, fake = linked
    source["rules"]["ai_assistance"] = "allowed"
    fake.tasks.update({"ctfd:1": task("One"), "ctfd:2": task("Two")})
    sync.init(root, source, args())

    store = {"ctfd:1": b"alpha-v1", "ctfd:2": b"beta-v1"}
    etags = {"ctfd:1": '"a1"', "ctfd:2": '"b1"'}

    class ValidatorClient:
        def __init__(self, url, token, origins):
            pass

        def board(self):
            return fake.tasks.copy()

        def detail(self, key):
            return {"statement": "Read.", "attachments": ["data.bin"]}, {
                "data.bin": f"{BASE}/files/{key.split(':')[1]}/data.bin?token=sig"}, []

        def download(self, reference, limit, *, validator=None):
            key = "ctfd:" + reference.split("/files/")[1].split("/")[0]
            if validator and validator.get("etag") == etags[key]:
                return {"status": "not_modified", "bytes_read": 0, "validator": validator}
            content = store[key]
            return {"status": "downloaded", "content": content, "bytes_read": len(content),
                    "validator": {"origin": "https://event.example",
                                  "path": f"/ctf/files/{key.split(':')[1]}/data.bin",
                                  "etag": etags[key], "last_modified": None}}

    import ctf_agent.sync as sync_mod
    original_client = ctfd.Client
    ctfd.Client = ValidatorClient
    try:
        r1, _ = sync_mod.refresh(root, selector="FORENSICS-001", apply=True)
        r2, _ = sync_mod.refresh(root, selector="FORENSICS-002", apply=True)
        v1_path = root / r1["downloads"][0]["path"]
        beta_path = root / r2["downloads"][0]["path"]
        rev_two_before = events.work_revision(events.load_event(root), "FORENSICS-002")

        # Same-name replacement on FORENSICS-001 preserves v1 bytes and stales ONLY FORENSICS-001.
        store["ctfd:1"] = b"alpha-v2-longer"
        etags["ctfd:1"] = '"a2"'
        r1_v2, _ = sync_mod.refresh(root, selector="FORENSICS-001", apply=True)
        assert r1_v2["downloads"][0]["version"] == 2
        assert r1_v2["downloads"][0]["verification"] == "updated"
        assert v1_path.read_bytes() == b"alpha-v1"
        assert (root / r1_v2["downloads"][0]["path"]).read_bytes() == b"alpha-v2-longer"
        ev = events.load_event(root)
        assert events.work_revision(ev, "FORENSICS-001") == r1_v2["revision"]
        assert events.work_revision(ev, "FORENSICS-002") == rev_two_before

        # Missing local original bypasses 304 and recovers bytes without creating a duplicate version.
        beta_path.unlink()
        r2_rec, _ = sync_mod.refresh(root, selector="FORENSICS-002", apply=True)
        assert r2_rec["downloads"][0]["verification"] == "recovered"
        assert r2_rec["downloads"][0]["version"] == 1
        assert beta_path.read_bytes() == b"beta-v1"

        # Corrupted local original fails closed without overwriting damaged evidence.
        beta_path.write_bytes(b"corrupt")
        r2_bad, bad_warnings = sync_mod.refresh(root, selector="FORENSICS-002", apply=True)
        assert beta_path.read_bytes() == b"corrupt"
        assert any(item["code"] == "corrupt_attachment" for item in bad_warnings)
        assert r2_bad["missing_files"] == ["data.bin"]
    finally:
        ctfd.Client = original_client


def test_failed_stream_budget_enforcement(monkeypatch):
    from email.message import Message
    from io import BytesIO

    client = ctfd.Client(BASE)

    # Oversized Content-Length rejected before streaming any body bytes.
    read_called = []

    class DeclaredTooLarge(BytesIO):
        def __init__(self):
            super().__init__(b"x" * 100)
            self.headers = Message()
            self.headers["Content-Type"] = "application/octet-stream"
            self.headers["Content-Length"] = "100"

        def read1(self, n=-1):
            read_called.append(n)
            return super().read1(n)

    monkeypatch.setattr(client.opener, "open", lambda req, timeout: DeclaredTooLarge())
    with pytest.raises(ctfd.DownloadError) as err:
        client.download(BASE + "/files/big.bin", 10)
    assert err.value.code == "platform_size"
    assert err.value.bytes_read == 0
    assert read_called == []

    # Truncated stream reports exact bytes_read even on failure.
    class Truncated(BytesIO):
        def __init__(self):
            super().__init__(b"12345")
            self.headers = Message()
            self.headers["Content-Type"] = "application/octet-stream"
            self.headers["Content-Length"] = "20"

    monkeypatch.setattr(client.opener, "open", lambda req, timeout: Truncated())
    with pytest.raises(ctfd.DownloadError) as err:
        client.download(BASE + "/files/part.bin", 50)
    assert err.value.code == "platform_unavailable"
    assert err.value.bytes_read == 5

    # Stream exceeding limit without Content-Length tracks bytes_read including overflow chunk.
    class ExceedsLimit(BytesIO):
        def __init__(self):
            super().__init__(b"abcdefghijkl")
            self.headers = Message()
            self.headers["Content-Type"] = "application/octet-stream"

    monkeypatch.setattr(client.opener, "open", lambda req, timeout: ExceedsLimit())
    with pytest.raises(ctfd.DownloadError) as err:
        client.download(BASE + "/files/unknown.bin", 8)
    assert err.value.code == "platform_size"
    assert err.value.bytes_read == 9


def test_interrupted_mixed_batch_resume_and_offline_use(linked, monkeypatch):
    from ctf_agent import cli

    root, source, fake = linked
    source["rules"]["ai_assistance"] = "allowed"
    fake.tasks.update({
        "ctfd:1": {"title": "First", "category": "Forensics", "points": 100},
        "ctfd:2": {"title": "Second", "category": "Forensics", "points": 200},
        "ctfd:3": {"title": "Third", "category": "Forensics", "points": 300},
        "ctfd:4": {"title": "Fourth", "category": "Forensics", "points": 400},
    })
    monkeypatch.chdir(root)
    sync.init(root, source, args())

    phase = [1]
    detail_calls = []
    download_calls = []

    class BatchClient:
        def __init__(self, url, token, origins):
            pass

        def board(self):
            return fake.tasks.copy()

        def detail(self, key):
            detail_calls.append((phase[0], key))
            if phase[0] == 1 and key == "ctfd:3":
                raise ctfd.RateLimited(60)
            if key == "ctfd:2":
                return {"statement": "Two files.", "attachments": ["a.bin", "b.bin"]}, {
                    "a.bin": f"{BASE}/files/2/a.bin?sig=s1",
                    "b.bin": f"{BASE}/files/2/b.bin?sig=s2",
                }, []
            return {"statement": f"Task {key}.", "attachments": ["only.bin"]}, {
                "only.bin": f"{BASE}/files/{key.split(':')[1]}/only.bin?sig=s3"}, []

        def download(self, reference, limit, *, validator=None):
            download_calls.append((phase[0], reference.split("?")[0]))
            if phase[0] == 1 and reference.endswith("/2/b.bin?sig=s2"):
                raise ctfd.DownloadError("platform_unavailable", "Connection dropped.", bytes_read=12)
            path = reference.split("https://event.example")[1].split("?")[0]
            if validator and validator.get("path") == path:
                return {"status": "not_modified", "bytes_read": 0, "validator": validator}
            content = f"bytes:{path}".encode()
            return {"status": "downloaded", "content": content, "bytes_read": len(content),
                    "validator": {"origin": "https://event.example", "path": path,
                                  "etag": f'"{path}"', "last_modified": None}}

    monkeypatch.setattr(ctfd, "Client", BatchClient)
    now = [5000]
    monkeypatch.setattr(sync.time, "time", lambda: now[0])

    def command(*arguments):
        return cli.run(cli.arguments().parse_args(arguments))

    # Phase 1: task 1 ok, task 2 partial (1/2 files + 12 bytes charged), task 3 429, task 4 unreached.
    batch1, _ = command("sync", "--category", "Forensics", "--apply")
    statuses = {task["id"]: task["status"] for task in batch1["tasks"]}
    assert statuses == {
        "FORENSICS-001": "ok", "FORENSICS-002": "partial",
        "FORENSICS-003": "failed", "FORENSICS-004": "pending",
    }
    assert batch1["summary"]["bytes_transferred"] >= 12
    assert batch1["incomplete"] == ["FORENSICS-002", "FORENSICS-003", "FORENSICS-004"]
    assert batch1["retry_command"] == "ctf-agent sync --incomplete --apply"

    doc = command("doctor")[0]["event"]["platform"]
    assert doc["incomplete_tasks"] == ["FORENSICS-002", "FORENSICS-003", "FORENSICS-004"]
    assert doc["pending_batch"] == ["FORENSICS-002", "FORENSICS-003", "FORENSICS-004"]

    # Phase 2: simulate restart after rate-limit expires; retry only incomplete items.
    now[0] += 120
    phase[0] = 2
    preview_retry, _ = command("sync", "--incomplete")
    assert [item["id"] for item in preview_retry["tasks"]] == ["FORENSICS-002", "FORENSICS-003", "FORENSICS-004"]
    batch2, _ = command("sync", "--incomplete", "--apply")
    assert batch2["summary"]["ok"] == 3
    assert batch2["incomplete"] == []
    assert batch2["retry_command"] is None
    assert batch2["summary"]["reused_files"] == 1
    assert not any(key == "ctfd:1" for p, key in detail_calls if p == 2)
    assert command("doctor")[0]["event"]["platform"]["pending_batch"] == []

    # Verify offline use after restart.
    assert command("status", "--offline")[0]["counts"]["UNATTEMPTED"] == 4
    assert command("triage", "--offline")[0]["choices"]
    ctx, _ = command("context", "FORENSICS-002", "--offline")
    assert len(ctx["attachments"]) == 2
    assert all(item["version"] == 1 for item in ctx["attachments"])


def test_redirect_validator_subpath_and_redaction(tmp_path, monkeypatch):
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "event"
    root.mkdir()
    allowed = "https://cdn.example"
    token = tmp_path / "token"
    token.write_text(PRIVATE)
    token.chmod(0o600)
    source = {"name": "Redirect", "source": {"label": "Test", "text": "Rules"},
              "rules": {"platform_access": "allowed", "private_reporting": "allowed"},
              "challenges": []}
    requests = []

    class Response(BytesIO):
        def __init__(self, data, headers):
            super().__init__(data)
            self.headers = headers

    def fake_open(self, request, timeout):
        url = request.full_url
        requests.append((url, request.get_header("Authorization"), request.get_header("If-none-match")))
        if url.endswith("/api/v1/challenges"):
            headers = Message()
            headers["Content-Type"] = "application/json"
            return Response(json.dumps({"success": True, "data": [
                {"id": 9, "name": "Blob", "category": "Misc", "value": 50}
            ]}).encode(), headers)
        if "/api/v1/challenges/9" in url:
            headers = Message()
            headers["Content-Type"] = "application/json"
            return Response(json.dumps({"success": True, "data": {
                "id": 9, "name": "Blob", "category": "Misc", "value": 50,
                "description": f"Note {PRIVATE}",
                "files": ["/ctf/files/blob.bin?sig=ctfd-query-sentinel"],
            }}).encode(), headers)
        if url.startswith(BASE + "/files/"):
            assert request.get_header("Authorization") is None
            assert request.get_header("If-none-match") is None
            headers = Message()
            headers["Location"] = f"{allowed}/bucket/blob.bin?X-Amz-Signature=cdn-query-sentinel"
            raise HTTPError(url, 302, "Found", headers, BytesIO())
        if url.startswith(allowed + "/bucket/blob.bin"):
            assert request.get_header("Authorization") is None
            if request.get_header("If-none-match") == '"cdn-etag"':
                headers = Message()
                headers["ETag"] = '"cdn-etag"'
                raise HTTPError(url, 304, "Not Modified", headers, BytesIO())
            headers = Message()
            headers["Content-Type"] = "application/octet-stream"
            headers["ETag"] = '"cdn-etag"'
            return Response(b"cdn-bytes", headers)
        raise AssertionError(url)

    monkeypatch.setattr("urllib.request.OpenerDirector.open", fake_open)
    sync.init(root, source, args(token_file=token, storage_origin=[allowed]))
    first, _ = sync.refresh(root, selector="MISC-001", apply=True)
    assert (root / first["downloads"][0]["path"]).read_bytes() == b"cdn-bytes"

    second, _ = sync.refresh(root, selector="MISC-001", apply=True)
    assert second["downloads"][0]["verification"] == "validated_not_modified"
    assert requests[-1] == (f"{allowed}/bucket/blob.bin?X-Amz-Signature=cdn-query-sentinel", None, '"cdn-etag"')

    event_data = events.load_event(root)
    portable = json.dumps(event_transfer.portable_marker(event_data, False, False))
    for text in (
        (root / ".ctf" / "event.json").read_text(),
        (root / ".ctf" / "ctfd-cache.json").read_text(),
        json.dumps(sync.status(root, event_data, details=True)),
        portable,
    ):
        for sentinel in (PRIVATE, "ctfd-query-sentinel", "cdn-query-sentinel"):
            assert sentinel not in text


def test_review_regressions_full_preview_zero_budget_and_backoff(linked, monkeypatch):
    from ctf_agent import cli
    from ctf_agent.storage import read_record, write_record

    root, source, fake = linked
    source["rules"]["ai_assistance"] = "allowed"
    fake.tasks.update({"ctfd:1": {"title": "Existing", "category": "Forensics", "points": 100}})
    monkeypatch.chdir(root)
    sync.init(root, source, args())

    def command(*arguments):
        return cli.run(cli.arguments().parse_args(arguments))

    # 1. --full preview includes newly discovered (not-yet-committed) challenges without opening them.
    fake.tasks["ctfd:2"] = {"title": "Brand New", "category": "Web", "points": 250}
    full_preview, _ = command("sync", "--full")
    assert {item["platform_id"] for item in full_preview["tasks"]} == {"ctfd:1", "ctfd:2"}
    assert full_preview["summary"]["will_open"] == 2
    assert not [call for call in fake.calls if call[0] == "detail"]
    # Event marker remains unchanged after preview.
    assert len(events.current(events.load_event(root))["challenges"]) == 1

    # Commit the board change so both tasks exist locally.
    command("sync", "--apply")

    # 2. Metadata-only --no-files --incomplete skips already-opened tasks cleanly.
    command("sync", "FORENSICS-001", "--apply", "--no-files")
    inc_no_files, _ = command("sync", "--category", "Forensics", "--no-files", "--incomplete")
    assert inc_no_files["tasks"] == []
    assert inc_no_files["skipped"] == [{"id": "FORENSICS-001", "platform_id": "ctfd:1", "reason": "complete"}]

    # 3. Informational verification_downloaded warnings keep batch partial=False when all tasks succeed.
    class DownloadClient:
        def __init__(self, url, token, origins):
            pass

        def board(self):
            return fake.tasks.copy()

        def detail(self, key):
            return {"statement": "Read.", "attachments": ["f.bin"]}, {
                "f.bin": f"{BASE}/files/{key.split(':')[1]}/f.bin?sig=x"}, []

        def download(self, reference, limit, *, validator=None):
            if validator and validator.get("etag") == '"cached"' and reference.endswith("/1/f.bin?sig=x"):
                return {"status": "not_modified", "bytes_read": 0, "validator": validator}
            if limit <= 0:
                raise ctfd.DownloadError("platform_size", "Budget exhausted.", bytes_read=0)
            body = b"hello"
            return {"status": "downloaded", "content": body, "bytes_read": len(body),
                    "validator": ({"origin": "https://event.example", "path": "/ctf/files/1/f.bin",
                                   "etag": '"cached"', "last_modified": None}
                                  if reference.endswith("/1/f.bin?sig=x") else None)}

    monkeypatch.setattr(ctfd, "Client", DownloadClient)
    command("sync", "FORENSICS-001", "--apply")
    command("sync", "WEB-001", "--apply")
    batch, batch_warnings = command("sync", "FORENSICS-001", "WEB-001", "--apply")
    assert batch["incomplete"] == []
    assert batch["partial"] is False
    assert any(item["code"] == "verification_downloaded" for item in batch_warnings)

    # 4. Zero remaining budget still validates cached files via 304, while rejecting uncached downloads.
    r_ok, _ = sync.refresh(root, selector="FORENSICS-001", apply=True, budget=[0])
    assert r_ok["downloads"][0]["verification"] == "validated_not_modified"
    r_blocked, blocked_warnings = sync.refresh(root, selector="WEB-001", apply=True, budget=[0])
    assert r_blocked["downloads"] == []
    assert any(item["code"] == "platform_size" for item in blocked_warnings)

    # 5. Local single-ID preview succeeds even during active rate-limit backoff.
    cache_path = root / ".ctf" / "ctfd-cache.json"
    saved = read_record(cache_path, 2)
    saved["retry"] = 9_999_999_999
    write_record(cache_path, saved)
    preview, _ = sync.refresh(root, selector="FORENSICS-001", apply=False)
    assert preview["applied"] is False
    assert preview["summary"]["selected"] == 1
