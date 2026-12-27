"""Plain terminal and JSON entry points for the offline helper."""

import argparse
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import (
    attachments, board_import, challenges, doctor, environment, events, installation, learning,
    providers, reports, sync, updates, workflow,
)
from .finish_state import read_finish
from .models import string
from .paths import discover_event, inventory, profile_roots
from .storage import WorkspaceError, parse_json, writer_lock

ENVELOPE_SCHEMA = 1
MAX_INPUT_BYTES = 512 * 1024


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, _message):
        raise WorkspaceError("invalid_arguments", "Invalid arguments. See ctf-agent --help.")


def common_flags(parser, command=None):
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="output a JSON envelope")
    if command == "export":
        parser.add_argument("--event", dest="export_event", type=Path, nargs="?", const=True,
                            metavar="ROOT", help="export the current event or an explicit root")
        return
    if command == "import":
        return
    parser.add_argument("--event", type=Path, default=argparse.SUPPRESS, help="use an explicit event root")


def arguments():
    parser = Parser(prog="ctf-agent", description="Offline CTFolio workspace helper")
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
        "finish": "snapshot event results and generate a private walkthrough",
        "export": "preview or write a portable profile or event",
        "import": "validate and preview or restore a CTFolio bundle",
        "learn": "review local proposals or search approved lessons",
        "sync": "preview or apply optional platform workspace updates",
        "watch": "refresh a linked platform board in the foreground",
        "board-import": "preview or import a local JSON or CSV board snapshot",
    }
    for command, description in descriptions.items():
        child = commands.add_parser(command, help=description)
        common_flags(child, command)
        if command in ("init", "sync"):
            child.add_argument("--token-file", type=Path)
            child.add_argument("--storage-origin", action="append", default=[])
            child.add_argument("--no-files", action="store_true")
            child.add_argument("--provider", choices=providers.SUPPORTED_PROVIDERS)
            child.add_argument("--competition", metavar="ID")
        if command == "init":
            child.add_argument("--ctfd", metavar="URL")
            child.add_argument("--url", metavar="URL")
            child.add_argument("--board-file", type=Path, metavar="PATH")
        if command == "board-import":
            child.add_argument("path", type=Path, metavar="PATH")
            child.add_argument("--format", choices=("json", "csv"))
            child.add_argument("--apply", action="store_true")
            child.add_argument("--map", action="append", default=[], metavar="SOURCE=LOCAL")
            child.add_argument("--label", metavar="TEXT")
            child.add_argument("--message-id", metavar="ID")
        if command == "sync":
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--status", action="store_true")
            mode.add_argument("--changes", action="store_true")
            mode.add_argument("--ack", metavar="TOKEN")
            mode.add_argument("--connect", metavar="URL")
            mode.add_argument("--disconnect", action="store_true")
            mode.add_argument("--full", action="store_true")
            child.add_argument("selectors", nargs="*", metavar="SELECTOR")
            child.add_argument("--category", action="append", default=[], metavar="CATEGORY")
            child.add_argument("--incomplete", action="store_true")
            child.add_argument("--apply", action="store_true")
            child.add_argument("--map", action="append", default=[])
            child.add_argument("--resolve", choices=("keep-local", "use-remote"))
        if command == "watch":
            child.add_argument("--interval", type=int, default=60)
        if command in ("status", "triage", "context", "resume", "finish"):
            child.add_argument("--offline", action="store_true")
        if command in ("finish", "accept"):
            child.add_argument("--refresh", action="store_true")
        if command in ("export", "import"):
            child.add_argument("path", type=Path, nargs="?" if command == "export" else None, help="bundle file path")
            child.add_argument("--apply", action="store_true")
        if command == "export":
            for option in ("flags", "files", "text"):
                child.add_argument("--include-" + option, action="store_true")
        if command == "import":
            child.add_argument("--into", type=Path)
            child.add_argument("--trust-lessons", action="store_true")
        if command in ("register", "repair", "uninstall", "setup"):
            child.add_argument("--apply", action="store_true", help="apply the proposed changes")
        if command in ("update", "attachments"):
            child.add_argument("--apply", action="store_true", help="commit the proposed change")
        if command == "finish":
            child.add_argument("--draft", action="store_true", help="build a report without recording a cutoff")
            child.add_argument("--redacted", action="store_true")
            child.add_argument("--include-answers", action="store_true")
        if command == "update":
            child.add_argument("--official-correction", action="store_true")
        if command == "learn":
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--search", nargs="?", const="")
            mode.add_argument("--apply", action="store_true", help="record a reviewed lesson decision from stdin")
        if command in ("resume", "context", "checkpoint", "candidate", "accept", "reject", "correct-result", "review"):
            child.add_argument("--practice", action="store_true")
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
    if args.command in ("export", "import"):
        from .bundles import transfer
        if args.command == "export":
            if explicit is not None and args.export_event is not None:
                raise WorkspaceError("invalid_arguments", "Select only one event root.")
            args.event = explicit or args.export_event
            if args.path is None:
                # In `export --event FILE`, argparse consumes FILE as the optional root.
                if not isinstance(args.export_event, Path):
                    raise WorkspaceError("invalid_arguments", "Supply a new bundle path.")
                args.path, args.event = args.export_event, True
        if args.command == "import" and explicit is not None:
            raise WorkspaceError("invalid_arguments", "Use --into for event imports.")
        return transfer(args)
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
        root = explicit.resolve() if explicit is not None else Path.cwd()
        raw = input_object()
        has_conn_opts = bool(args.token_file or args.storage_origin or args.no_files or args.competition)
        if args.board_file:
            if args.ctfd or args.provider or args.url or has_conn_opts:
                raise WorkspaceError("invalid_arguments", "--board-file cannot be combined with live platform options.")
            return board_import.init_from_file(root, raw, args.board_file)
        if args.ctfd:
            if args.url or (args.provider and args.provider != "ctfd"):
                raise WorkspaceError("invalid_arguments", "Use either --ctfd URL or --provider PROVIDER --url URL.")
            return sync.init(root, raw, args)
        if args.provider or args.url:
            if not (args.provider and args.url):
                raise WorkspaceError("invalid_arguments", "Specify both --provider and --url.")
            return sync.init(root, raw, args)
        if has_conn_opts:
            raise WorkspaceError("invalid_arguments", "Connection options require --ctfd or --provider and --url.")
        return events.initialize(root, raw), []
    if args.command == "learn" and args.search is not None:
        return {"lessons": learning.search(args.search)}, []
    root = discover_event(explicit)
    if args.command == "board-import":
        return board_import.import_board(
            root, args.path, fmt=args.format, apply=args.apply,
            mappings=args.map, label=args.label, message_id=args.message_id,
        )
    if args.command == "sync":
        if ((args.selectors or args.category or args.incomplete)
                and (args.status or args.connect or args.disconnect or args.full)
                or not args.connect and (args.token_file or args.storage_origin or args.map or args.provider or args.competition)
                or args.resolve and (len(args.selectors) != 1 or args.category or args.incomplete or args.full)):
            raise WorkspaceError("invalid_arguments", "Choose a single sync operation and its applicable options.")
        return sync.command(root, args)
    if args.command == "watch":
        return sync.watch(root, args.interval, lambda data, warnings: emit_watch(args, data, warnings))
    if args.command == "learn":
        if not args.apply:
            event = events.load_event(root)
            state = read_finish(root, event)
            if not state or not state["snapshots"]:
                raise WorkspaceError("finish_pending", "Finish the event before reviewing lessons.")
            return learning.decide(root, event, state["snapshots"][-1], None, []), []
        raw = input_object()
        if not isinstance(raw, dict):
            raise WorkspaceError("invalid_input", "Supply a lesson decision object.")
        events.load_event(root)
        with writer_lock(root / ".ctf"):
            event = events.load_event(root)
            state = read_finish(root, event)
            if not state or not state["snapshots"]:
                raise WorkspaceError("finish_pending", "Finish the event before reviewing lessons.")
            snapshot = state["snapshots"][-1]
            answers = []
            if raw.get("decision") == "approve":
                if snapshot["event_revision"] != event["revision"]:
                    raise WorkspaceError("stale_revision", "Rerun finish after organizer corrections before approval.")
                for item in events.current(event)["challenges"]:
                    key = item["id"]
                    live = challenges.read_challenge(root, event, key)
                    if snapshot["challenge_revisions"].get(key) != live["revision"]:
                        raise WorkspaceError("stale_record", "Restore missing records and rerun finish before approval.")
                    practice = challenges.read_challenge(root, event, key, practice=True)
                    for record in (live, practice):
                        answers.extend(entry["value"] for entry in challenges.entries(record, "candidates"))
            return learning.decide(root, event, snapshot, raw, answers), []
    if args.command in ("triage", "status"):
        notices = [] if args.offline else sync.automatic(root)
        data, warnings = workflow.overview(root, triage=args.command == "triage")
        connection = sync.status(root, events.load_event(root))
        if connection["linked"]:
            data["platform"] = connection
        return data, notices + warnings
    if args.command == "finish":
        if args.refresh and args.offline:
            raise WorkspaceError("invalid_arguments", "Choose --refresh or --offline.")
        notices = []
        if args.refresh:
            _, notices = sync.refresh(root, apply=True)
        return reports.finish(root, draft=args.draft, redacted=args.redacted, include_answers=args.include_answers), notices
    if args.command == "update":
        return updates.update(root, input_object(), args.apply, args.official_correction), []
    if args.command == "history":
        return updates.history(root, args.revision), []
    notices = []
    if (args.command in ("context", "resume") and not args.offline and not args.practice
            and not getattr(args, "brief", False) and not getattr(args, "begin", False)):
        notices = sync.automatic(root, args.challenge_id)
    challenge_id = events.resolve_challenge(events.load_event(root), string(args.challenge_id, "challenge selector", 200))
    if args.command == "review":
        return workflow.review(root, challenge_id, args.compare, args.event_revision, args.challenge_revision, args.practice), []
    if args.command == "attachments":
        return attachments.register(root, challenge_id, input_object(), args.apply), []
    if args.command == "context" or (args.command == "resume" and not args.begin and not args.practice) or (args.command == "resume" and args.brief):
        result = challenges.context(root, challenge_id, args.practice)
        if args.command == "resume" and args.brief:
            return {"outcome": result["outcome"], "candidate_count": result["candidate_count"]}, []
        result["tools"], warnings = inventory()
        return result, notices + warnings
    operation = "begin" if args.command in ("solve", "resume") else args.command
    result = challenges.change(root, challenge_id, "correct" if operation == "correct-result" else operation,
                               input_object(), getattr(args, "practice", False))
    notices = []
    if operation == "accept" and args.refresh and not args.practice:
        try:
            data, notices = sync.refresh(root, apply=True)
            result["platform_refresh"] = data
        except WorkspaceError as exc:
            notices.append(sync.warning(exc.code, str(exc)))
        except OSError:
            notices.append(sync.warning("platform_storage", "CTFd refresh could not access local storage."))
    return result, notices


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


def emit_watch(args, data, warnings):
    if getattr(args, "json", False):
        print(json.dumps({"ok": True, "schema_version": ENVELOPE_SCHEMA, "data": data,
                          "warnings": warnings, "error": None}, ensure_ascii=True), flush=True)
    else:
        headings = {"watching": "Watching the board", "waiting": "Waiting to refresh the board",
                    "recovered": "Board refresh recovered"}
        if data.get("status") in headings:
            interval = f" every {data['interval']} seconds" if "interval" in data else ""
            print(headings[data["status"]] + interval + ".")
        for item in data.get("board_changes", ()):
            title = json.dumps(item["title"], ensure_ascii=True)
            if item["kind"] == "renamed":
                title = f'{json.dumps(item["previous_title"], ensure_ascii=True)} → {title}'
            points = "unknown" if item["points"] is None else f"{item['points']} pts"
            if item["kind"] == "points":
                prev_points = "unknown" if item["previous_points"] is None else str(item["previous_points"])
                points = f"{prev_points} → {points}"
            print(f'{item["kind"].upper():12} {item["id"]}  {title}  {points}')
        for item in warnings:
            print(item["message"], file=sys.stderr)
        sys.stdout.flush()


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
