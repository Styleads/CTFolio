"""Plain terminal and JSON entry points for the offline helper."""

import argparse
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import attachments, challenges, doctor, environment, events, installation, reports, updates, workflow
from .models import string
from .paths import discover_event, inventory, profile_roots
from .storage import WorkspaceError, parse_json

ENVELOPE_SCHEMA = 1
MAX_INPUT_BYTES = 512 * 1024


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise WorkspaceError("invalid_arguments", "Invalid arguments. See ctf-agent --help.")


def common_flags(parser):
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="output a JSON envelope")
    parser.add_argument("--event", type=Path, default=argparse.SUPPRESS, help="use an explicit event root")


def arguments():
    parser = Parser(prog="ctf-agent", description="Offline CTfolio workspace helper")
    common_flags(parser)
    try:
        parser.add_argument("--version", action="version", version=version("ctfolio"))
    except PackageNotFoundError:
        pass
    commands = parser.add_subparsers(dest="command", required=True)
    descriptions = {
        "register": "preview or install selected client adapters",
        "repair": "preview or restore managed client adapters",
        "uninstall": "preview or remove unchanged managed adapters",
        "setup": "preview or save tool inventory and manage selected packages",
        "doctor": "diagnose registration and inventory without writes",
        "profile": "show local XDG roots and available inventory",
        "init": "initialize an event from a typed JSON proposal on stdin",
        "update": "preview or apply typed event changes",
        "attachments": "preview or register an attachment from the challenge inbox",
        "history": "read recent event audit metadata or a selected source revision",
        "triage": "rank available work and show blockers",
        "status": "summarize local progress and scores",
        "review": "read primary evidence or compare with earlier notes",
        "correct-result": "record a sourced correction to a confirmed result",
        "context": "read the current challenge context",
        "solve": "start an attempt using a JSON request on stdin",
        "resume": "read context or start a new client attempt with --begin",
        "checkpoint": "save a finding from a JSON request on stdin",
        "candidate": "store a private candidate from JSON on stdin",
        "reject": "record a player-confirmed rejection",
        "accept": "record a player-confirmed acceptance",
        "finish": "generate a private walkthrough",
    }
    for command, description in descriptions.items():
        child = commands.add_parser(command, help=description)
        common_flags(child)
        if command in ("register", "repair", "uninstall", "setup"):
            child.add_argument("--apply", action="store_true", help="apply the proposed changes")
        if command in ("update", "attachments"):
            child.add_argument("--apply", action="store_true", help="commit the proposed change")
        if command == "history":
            child.add_argument("--revision", type=int, help="show the selected private source and change details")
        if command == "register":
            child.add_argument("--client", action="append", choices=installation.CLIENTS)
        if command == "setup":
            child.add_argument("--refresh", action="store_true", help="bypass cached tool checks")
            child.add_argument("--tool", action="append", choices=environment.TOOLS)
            child.add_argument("--install", action="append", choices=environment.TOOLS)
            child.add_argument("--decline", action="append", choices=environment.TOOLS)
        if command in ("context", "solve", "resume", "checkpoint", "candidate", "reject", "accept", "attachments", "review", "correct-result"):
            child.add_argument("challenge_id", metavar="CHALLENGE_ID")
        if command == "review":
            child.add_argument("--compare", action="store_true")
            child.add_argument("--event-revision", type=int)
            child.add_argument("--challenge-revision", type=int)
        if command == "resume":
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--begin", action="store_true", help="start a new client attempt from JSON on stdin")
            mode.add_argument("--brief", action="store_true", help="show only a shareable status summary")
    return parser


def input_object():
    if sys.stdin.isatty():
        raise WorkspaceError("invalid_input", "Supply a JSON request on stdin.")
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise WorkspaceError("invalid_input", "The request exceeds the 512 KiB input limit.")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise WorkspaceError("invalid_input", "Expected UTF-8 JSON.") from None
    return parse_json(text, "invalid_input")


def run(args):
    explicit = getattr(args, "event", None)
    if args.command in ("register", "repair", "uninstall"):
        return installation.registration(args.command, getattr(args, "client", None) or (), args.apply)
    if args.command == "setup":
        return environment.setup(args)
    if args.command == "doctor":
        return doctor.diagnose(explicit)
    if args.command == "profile":
        tools, warnings = inventory()
        roots = {key: str(path) for key, path in profile_roots().items()}
        return {"roots": roots, "tools": tools}, warnings
    if args.command == "init":
        return events.initialize(explicit.resolve() if explicit is not None else Path.cwd(), input_object()), []
    root = discover_event(explicit)
    if args.command in ("triage", "status"):
        return workflow.overview(root, triage=args.command == "triage")
    if args.command == "finish":
        return reports.finish(root), []
    if args.command == "update":
        return updates.update(root, input_object(), args.apply), []
    if args.command == "history":
        return updates.history(root, args.revision), []
    challenge_id = events.resolve_challenge(events.load_event(root), string(args.challenge_id, "challenge selector", 200))
    if args.command == "review":
        return workflow.review(root, challenge_id, args.compare, args.event_revision, args.challenge_revision), []
    if args.command == "attachments":
        return attachments.register(root, challenge_id, input_object(), args.apply), []
    if args.command == "context" or (args.command == "resume" and not args.begin):
        result = challenges.context(root, challenge_id)
        if args.command == "resume" and args.brief:
            return {"outcome": result["outcome"], "candidate_count": result["candidate_count"]}, []
        result["tools"], warnings = inventory()
        return result, warnings
    operation = "begin" if args.command in ("solve", "resume") else args.command
    return challenges.change(root, challenge_id, "correct" if operation == "correct-result" else operation, input_object()), []


def print_plain(data, prefix=""):
    for key, value in data.items():
        label = key.replace("_", " ")
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=True)
        elif isinstance(value, str):
            value = json.dumps(value, ensure_ascii=True)[1:-1]
        elif value is None:
            value = "unknown"
        print(f"{prefix}{label}: {value}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    emit_json = "--json" in argv
    envelope = {"ok": False, "schema_version": ENVELOPE_SCHEMA, "data": None, "warnings": [], "error": None}
    try:
        args = arguments().parse_args(argv)
        emit_json = getattr(args, "json", False)
        envelope["data"], envelope["warnings"] = run(args)
        envelope["ok"] = True
    except WorkspaceError as exc:
        envelope["error"] = {"code": exc.code, "message": str(exc)}
    except OSError as exc:
        code = "access_denied" if isinstance(exc, PermissionError) else "io_error"
        envelope["error"] = {"code": code, "message": "The requested workspace operation could not access storage."}
    except (KeyError, TypeError, ValueError, IndexError):
        envelope["error"] = {"code": "corrupt_data", "message": "A stored record has an invalid structure."}
    if emit_json:
        print(json.dumps(envelope, ensure_ascii=True))
    elif envelope["ok"]:
        print_plain(envelope["data"])
        for warning in envelope["warnings"]:
            print(warning["message"], file=sys.stderr)
    else:
        error = envelope["error"]
        print(f"{error['code']}: {error['message']}", file=sys.stderr)
    return 0 if envelope["ok"] else 1
