import argparse
import re
from pathlib import Path

from ctf_agent.cli import arguments

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
COMMANDS_DOC = ROOT / "docs" / "commands.md"
SKILLS_DIR = ROOT / "src" / "ctf_agent" / "resources" / "skills"
COMMON_OPTS = {"-h", "--help", "--json", "--event"}


def section(text, heading):
    pattern = rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, text, flags=re.MULTILINE | re.DOTALL)
    assert match, f"Missing section '## {heading}'"
    return match.group(1)


def cli_table_rows(body):
    rows = {}
    for line in body.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        match = re.fullmatch(r"`([a-z0-9-]+)`", cells[0])
        if match:
            rows[match.group(1)] = cells[2]
    return rows


def test_skill_names_documented_in_readme_and_commands_doc():
    skills = sorted(path.stem for path in SKILLS_DIR.glob("ctf-*.md"))
    assert len(skills) == 17
    readme_text = section(README.read_text(encoding="utf-8"), "Client commands")
    chat_text = section(COMMANDS_DOC.read_text(encoding="utf-8"), "Chat commands (17 skills)")
    for skill in skills:
        assert f"`{skill}`" in readme_text, f"{skill} missing from README.md Client commands"
        assert f"`{skill}`" in chat_text, f"{skill} missing from docs/commands.md Chat commands"


def test_cli_subcommands_and_flags_documented():
    parser = arguments()
    docs = COMMANDS_DOC.read_text(encoding="utf-8")
    cli_section = section(docs, "CLI subcommands (27)")
    rows = cli_table_rows(cli_section)

    global_opts = [
        opt
        for action in parser._actions
        if not isinstance(action, argparse._SubParsersAction)
        for opt in action.option_strings
        if opt != "-h"
    ]
    for opt in global_opts:
        assert re.search(rf"{re.escape(opt)}(?![A-Za-z0-9-])", cli_section), (
            f"Global option {opt} missing from CLI subcommands section"
        )

    subparsers = next(
        action.choices
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    assert set(rows) == set(subparsers), (
        f"CLI table mismatch: extra={sorted(set(rows) - set(subparsers))}, "
        f"missing={sorted(set(subparsers) - set(rows))}"
    )

    for name, sub in subparsers.items():
        row_flags = rows[name]
        opts = [
            opt
            for action in sub._actions
            for opt in action.option_strings
            if opt not in COMMON_OPTS
        ]
        for opt in opts:
            assert re.search(rf"{re.escape(opt)}(?![A-Za-z0-9-])", row_flags), (
                f"Flag {opt} missing from docs/commands.md row for '{name}'"
            )
        if name == "export":
            assert re.search(r"--event(?![A-Za-z0-9-])", row_flags), (
                "Flag --event missing from docs/commands.md row for 'export'"
            )
