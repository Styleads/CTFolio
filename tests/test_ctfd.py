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
    fake.tasks.update({"ctfd:42": task(), "ctfd:43": task("Other")})
    sync.init(root, source, args())
    fake.tasks["ctfd:42"] = task("Revised", 50)
    sync.refresh(root, selector="FORENSICS-001", apply=True, resolution="use-remote")
    fake.tasks["ctfd:42"] = task()
    sync.refresh(root, apply=True)
    rows = board_history.unread(root, events.load_event(root))["changes"]
    assert [row["kind"] for row in rows] == ["renamed", "points", "renamed", "points"]
    assert [row["points"] for row in rows] == [50, 50, 100, 100]
