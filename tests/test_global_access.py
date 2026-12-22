import json
from argparse import Namespace
from pathlib import Path

import pytest

from ctf_agent import environment, installation


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for kind in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"XDG_{kind}_HOME", str(tmp_path / kind.lower()))
    for variable in ("CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(variable, raising=False)
    return tmp_path


def test_registration_upgrade_and_interrupted_repair(isolated, monkeypatch):
    companion = isolated / ".agents/skills/ctf-notes/SKILL.md"
    companion.parent.mkdir(parents=True)
    companion.write_bytes(b"Independent notes skill")
    installation.registration("register", ("codex",), True)
    changed = isolated / ".agents/skills/ctf-resume/SKILL.md"
    original = changed.read_bytes()
    existing_render = installation.render
    existing_write = installation.atomic_write

    def render(skill, client):
        rendered = existing_render(skill, client)
        return rendered + b"\nNew instruction.\n" if skill.name == "ctf-resume.md" else rendered

    def interrupt(target, content):
        if target == changed:
            raise OSError("simulated interruption")
        existing_write(target, content)

    monkeypatch.setattr(installation, "render", render)
    with monkeypatch.context() as patch:
        patch.setattr(installation, "atomic_write", interrupt)
        with pytest.raises(OSError):
            installation.registration("repair", apply=True)
    assert changed.read_bytes() == original
    assert companion.read_bytes() == b"Independent notes skill"
    installation.registration("repair", apply=True)
    assert changed.read_bytes() == original + b"\nNew instruction.\n"
    assert companion.read_bytes() == b"Independent notes skill"


def test_codex_companions_and_exact_collision(isolated):
    root = isolated / ".agents/skills"
    companions = [root / name / "SKILL.md" for name in ("notes", "ctf-notes", "ctf-solve")]
    for path in companions:
        path.parent.mkdir(parents=True)
        path.write_bytes(path.parent.name.encode())

    manifest = isolated / "data/ctf-agent/install-manifest.json"
    for operation in ("register", "register", "repair", "uninstall"):
        clients = ("codex",) if operation == "register" else ()
        result, warnings = installation.registration(operation, clients, apply=True)
        actions = {change["path"]: change["action"] for change in result["changes"]}
        if operation != "uninstall":
            assert actions[str(companions[-1])] == "conflict"
            assert [warning["code"] for warning in warnings] == ["adapter_conflict"]
        else:
            assert str(companions[-1]) not in actions
        assert str(companions[0]) not in actions and str(companions[1]) not in actions
        owned = json.loads(manifest.read_text())["files"]
        for path in companions:
            assert str(path) not in owned
            assert path.read_bytes() == path.parent.name.encode()


def test_preserves_unowned_files_and_duplicate_skills(isolated):
    duplicate = isolated / ".gemini/config/skills/ctf-resume/SKILL.md"
    duplicate.parent.mkdir(parents=True)
    duplicate.write_text("existing Antigravity skill")
    opencode = isolated / "config/opencode/commands/ctf-resume.md"
    opencode.parent.mkdir(parents=True)
    opencode.write_text("existing OpenCode command")
    _, warnings = installation.registration("register", ("antigravity", "opencode"), True)
    assert len(warnings) == 2
    assert not (isolated / ".agents/skills/ctf-resume/SKILL.md").exists()
    installation.registration("uninstall", apply=True)
    assert duplicate.read_text() == "existing Antigravity skill"
    assert opencode.read_text() == "existing OpenCode command"


def test_setup_scoped_package_plans_and_lazy_refresh(isolated, monkeypatch):
    verified = []
    transactions = []
    installed = set()
    monkeypatch.setattr(environment, "system", lambda: {"package_manager": "pacman"})
    monkeypatch.setattr(environment, "environment_id", lambda: "test-arch")

    def inspect(tool, previous, refresh):
        verified.append((tool, previous, refresh))
        return {"tool_id": tool, "status": "available" if tool in installed else "unavailable"}

    def install(packages):
        transactions.append(packages)
        installed.update(packages)
        return 0

    monkeypatch.setattr(environment, "inspect_tool", inspect)
    monkeypatch.setattr(environment, "install_packages", install)
    args = Namespace(tool=None, install=["jq"], decline=["git"], apply=False, refresh=False)
    result, _ = environment.setup(args)
    assert result["package_command"][-1:] == ["jq"]
    assert not transactions
    assert not (isolated / "state").exists()
    assert {entry[0] for entry in verified} == {"jq", "git"}
    args.apply = True
    result, warnings = environment.setup(args)
    assert transactions == [["jq"]] and not warnings
    path = isolated / "state/ctf-agent/tools.json"
    first = json.loads(path.read_text())
    assert first["environments"]["test-arch"]["decisions"]["git"]["decision"] == "decline"
    assert first["environments"]["test-arch"]["decisions"]["jq"]["status"] == "available"
    monkeypatch.setattr(environment, "environment_id", lambda: "second-environment")
    args.install, args.decline, args.tool = None, None, ["python"]
    environment.setup(args)
    assert set(json.loads(path.read_text())["environments"]) == {"test-arch", "second-environment"}


def test_probe_only_rechecks_stale_entries(monkeypatch):
    monkeypatch.setattr(environment.time, "time", lambda: 100_000)
    monkeypatch.setattr(environment.shutil, "which", lambda *args, **kwargs: "/usr/bin/python3")
    monkeypatch.setattr(environment, "trusted", lambda path: False)
    original = {"status": "available", "executable": "/usr/bin/python3", "verified_at": 99_000}
    original["signature"] = environment.executable_signature("/usr/bin/python3")
    assert environment.inspect_tool("python", original, False) is original
    assert environment.inspect_tool("python", original, True)["verified_at"] == 100_000
    original["verified_at"] = 1
    assert environment.inspect_tool("python", original, False)["verified_at"] == 100_000


def test_registration_ignores_unselected_client_config(isolated, monkeypatch):
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", "relative-config")
    installation.registration("register", ("codex",), True)
    path = isolated / ".agents/skills/ctf-resume/SKILL.md"
    assert path.is_file()
    installation.registration("uninstall", apply=True)
    assert not path.exists()


def test_setup_rejects_corrupt_decisions_before_package_transaction(isolated, monkeypatch):
    state = isolated / "state/ctf-agent"
    state.mkdir(parents=True)
    path = state / "tools.json"
    path.write_text(json.dumps({
        "schema_version": 1, "tools": [],
        "environments": {"test-arch": {"tools": [], "decisions": []}},
    }))
    original = path.read_bytes()
    monkeypatch.setattr(environment, "environment_id", lambda: "test-arch")
    monkeypatch.setattr(environment, "system", lambda: {"package_manager": "pacman"})
    monkeypatch.setattr(environment, "install_packages", lambda packages: pytest.fail("unexpected package transaction"))
    args = Namespace(tool=None, install=["jq"], decline=None, apply=True, refresh=False)
    with pytest.raises(environment.WorkspaceError, match="Invalid saved package decisions"):
        environment.setup(args)
    assert path.read_bytes() == original


def test_non_arch_inventory_without_package_manager(isolated, monkeypatch):
    monkeypatch.setattr(environment, "system", lambda: {"package_manager": None})
    monkeypatch.setattr(environment, "inspect_tool", lambda tool, *_: {"tool_id": tool, "status": "unavailable"})
    monkeypatch.setattr(environment, "install_packages", lambda packages: pytest.fail("unexpected package transaction"))
    args = Namespace(tool=["jq"], install=None, decline=None, apply=True, refresh=False)
    result, warnings = environment.setup(args)
    assert not warnings and result["suggestions"] == []
    assert environment.inventory()[0] == [{"tool_id": "jq", "status": "unavailable"}]

    args.install = ["jq"]
    for args.apply in (False, True):
        result, warnings = environment.setup(args)
        assert warnings[0]["code"] == "package_manager_unavailable"
        assert result["package_command"] is None and result["package_source"] is None
