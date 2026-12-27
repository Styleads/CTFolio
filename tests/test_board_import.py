import json

import pytest

from ctf_agent import board_import, cli, events, updates
from ctf_agent.storage import WorkspaceError


def proposal(challenges=()):
    return {
        "name": "Local Snapshot Event",
        "source": {"label": "Rules", "text": "Offline import allowed."},
        "rules": {"private_reporting": "allowed"},
        "challenges": list(challenges),
    }


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = tmp_path / "event"
    root.mkdir()
    return root, tmp_path


def test_init_from_json_and_csv_including_large_schema_3(ws):
    root, tmp = ws
    board = tmp / "board.json"
    board.write_text(json.dumps({
        "challenges": [
            {"id": "c-1", "title": "Unknown Points", "category": "misc", "extra_secret": "drop-me"},
            {"id": "c-2", "name": "Zero Points", "category": "web", "points": 0, "description": "Zero is valid."},
        ],
    }))
    res, warnings = board_import.init_from_file(root, proposal(), board)
    assert res["imported_rows"] == 2
    assert res["ignored_fields"] == ["extra_secret"]
    assert warnings and warnings[0]["code"] == "ignored_fields"
    ev = events.load_event(root)
    assert ev["schema_version"] == 2
    assert events.find_challenge(ev, "MISC-001")["points"] is None
    assert events.find_challenge(ev, "WEB-001")["points"] == 0
    assert "drop-me" not in (root / ".ctf/event.json").read_text()

    # >100 rows from CSV upgrades cleanly to schema 3.
    large_root = tmp / "large"
    large_root.mkdir()
    large_csv = tmp / "large.csv"
    lines = ["id,title,category,points"] + [f"row-{i},Task {i},misc,{i}" for i in range(1, 106)]
    large_csv.write_text("\n".join(lines), encoding="utf-8")
    res_large, _ = board_import.init_from_file(large_root, proposal(), large_csv)
    assert res_large["imported_rows"] == 105
    assert events.load_event(large_root)["schema_version"] == 3


def test_csv_bom_repeat_import_alias_and_staleness(ws):
    root, tmp = ws
    events.initialize(root, proposal([
        {"id": "FORENSICS-001", "title": "Old Name", "category": "forensics",
         "statement": "Original statement.", "points": 100, "platform_id": "src-1"},
    ]))
    snap = tmp / "board.csv"
    snap.write_text(
        "\ufeffid,title,category,points,statement,attachments,secret_col\n"
        "src-1,Old Name,forensics,100,Original statement.,a.bin;b.bin,canary-ignore\n"
        "src-2,New Task,crypto,,,\n",
        encoding="utf-8",
    )
    # Preview leaves event unchanged.
    preview, warnings = board_import.import_board(root, snap, apply=False)
    assert preview["applied"] is False
    assert preview["updated"] == ["FORENSICS-001"]
    assert preview["added"] == ["CRYPTO-001"]
    assert preview["ignored_fields"] == ["secret_col"]
    assert warnings[0]["code"] == "ignored_fields"
    assert events.load_event(root)["revision"] == 1

    # Apply commits changes and marks FORENSICS-001 stale due to attachments change.
    applied, _ = board_import.import_board(root, snap, apply=True)
    assert applied["applied"] is True
    assert "FORENSICS-001" in applied["stale_challenges"]
    assert "canary-ignore" not in (root / ".ctf/event.json").read_text()
    ev = events.load_event(root)
    rev_after_apply = ev["revision"]
    assert events.find_challenge(ev, "FORENSICS-001")["attachments"] == ["a.bin", "b.bin"]
    assert events.find_challenge(ev, "CRYPTO-001")["points"] is None

    # Repeat identical import produces zero new revision.
    repeat, _ = board_import.import_board(root, snap, apply=True)
    assert repeat["revision"] == rev_after_apply
    assert repeat["changes"] == []
    assert set(repeat["unchanged"]) == {"FORENSICS-001", "CRYPTO-001"}

    # Rename preserves alias, and empty CSV cells do not clobber existing statement/points.
    snap2 = tmp / "board2.csv"
    snap2.write_text(
        "id,title,points,statement\n"
        "src-1,Renamed Task,,\n",
        encoding="utf-8",
    )
    res2, _ = board_import.import_board(root, snap2, apply=True)
    assert res2["updated"] == ["FORENSICS-001"]
    task = events.find_challenge(events.load_event(root), "FORENSICS-001")
    assert task["title"] == "Renamed Task"
    assert "Old Name" in task["aliases"]
    assert task["points"] == 100
    assert task["statement"] == "Original statement."


def test_ambiguity_preview_and_explicit_mapping(ws):
    root, tmp = ws
    events.initialize(root, proposal([
        {"id": "MISC-001", "title": "Shared Title", "category": "misc", "points": 50},
    ]))
    snap = tmp / "ambig.json"
    snap.write_text(json.dumps([
        {"title": "Shared Title", "category": "misc", "points": 75},
        {"id": "custom-9", "title": "Shared Title", "category": "misc", "points": 80},
    ]))
    preview, _ = board_import.import_board(root, snap, apply=False)
    assert len(preview["ambiguous"]) == 2
    assert {item["reason"] for item in preview["ambiguous"]} == {"missing_source_id", "candidate_match"}

    with pytest.raises(WorkspaceError) as exc:
        board_import.import_board(root, snap, apply=True)
    assert exc.value.code == "ambiguous_challenge"

    res, _ = board_import.import_board(
        root, snap, apply=True, mappings=["row:1=MISC-001", "custom-9=NEW"],
    )
    assert res["updated"] == ["MISC-001"]
    assert res["added"] == ["MISC-002"]
    ev = events.load_event(root)
    assert events.find_challenge(ev, "MISC-001")["points"] == 75
    assert events.find_challenge(ev, "MISC-002")["platform_id"] == "custom-9"


def test_security_and_validation_rejections(ws):
    root, tmp = ws
    events.initialize(root, proposal([{"id": "MISC-001", "title": "One", "category": "misc"}]))

    # Symlink rejected.
    target = tmp / "real.json"
    target.write_text("[]")
    link = tmp / "link.json"
    link.symlink_to(target)
    with pytest.raises(WorkspaceError) as exc:
        board_import.load_snapshot(link)
    assert exc.value.code == "unsafe_path"

    # Oversized rejected.
    huge = tmp / "huge.json"
    huge.write_bytes(b" " * (board_import.MAX_BOARD_BYTES + 10))
    with pytest.raises(WorkspaceError) as exc:
        board_import.load_snapshot(huge)
    assert exc.value.code == "invalid_input"

    # Duplicate source IDs rejected.
    dup = tmp / "dup.json"
    dup.write_text(json.dumps([
        {"id": "s1", "title": "A"},
        {"id": "s1", "title": "B"},
    ]))
    with pytest.raises(WorkspaceError) as exc:
        board_import.load_snapshot(dup)
    assert exc.value.code == "invalid_input"

    # Path traversal attachment rejected.
    bad_att = tmp / "att.json"
    bad_att.write_text(json.dumps([{"id": "s1", "title": "A", "attachments": ["../evil.bin"]}]))
    with pytest.raises(WorkspaceError) as exc:
        board_import.load_snapshot(bad_att)
    assert exc.value.code == "invalid_input"

    # Missing source ID rejected on init --board-file.
    no_id = tmp / "noid.json"
    no_id.write_text(json.dumps([{"title": "No ID"}]))
    init_dir = tmp / "init-bad"
    init_dir.mkdir()
    with pytest.raises(WorkspaceError) as exc:
        board_import.init_from_file(init_dir, proposal(), no_id)
    assert exc.value.code == "invalid_input"


def test_cli_init_board_file_and_board_import(ws, monkeypatch):
    root, tmp = ws
    snap = tmp / "snapshot.json"
    snap.write_text(json.dumps([{"id": "k1", "title": "First", "category": "rev", "points": 120}]))
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli, "input_object", lambda: proposal())

    res, _ = cli.run(cli.arguments().parse_args(["init", "--board-file", str(snap)]))
    assert res["imported_rows"] == 1
    assert res["challenge_ids"] == ["REV-001"]

    snap.write_text(json.dumps([{"id": "k1", "title": "First", "category": "rev", "points": 90}]))
    imp, _ = cli.run(cli.arguments().parse_args(["board-import", str(snap), "--apply"]))
    assert imp["updated"] == ["REV-001"]
    assert events.find_challenge(events.load_event(root), "REV-001")["points"] == 90

    with pytest.raises(WorkspaceError) as exc:
        cli.run(cli.arguments().parse_args([
            "init", "--board-file", str(snap), "--provider", "rctf", "--url", "https://rctf.example",
        ]))
    assert exc.value.code == "invalid_arguments"
