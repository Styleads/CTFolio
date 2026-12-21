"""Validation for the typed event and helper write requests."""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .storage import WorkspaceError

CHALLENGE_ID = re.compile(r"[A-Z][A-Z0-9]{0,19}-[0-9]{3,8}")
CLIENT = re.compile(r"[a-z][a-z0-9-]{0,31}")
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
ATTEMPT_ID = re.compile(r"A[0-9]{3,}")
CANDIDATE_ID = re.compile(r"C[1-9][0-9]*")
KINDS = ("observation", "failed_approach", "blocker", "next_step")
RULE_VALUES = ("allowed", "prohibited", "conditional", "unknown")


def invalid(message):
    raise WorkspaceError("invalid_input", message)


def fields(value, required, optional=()):
    if type(value) is not dict:
        invalid("Expected a JSON object.")
    if not set(required) <= value.keys() or value.keys() - set(required) - set(optional):
        invalid("Missing or unexpected fields. Check the command schema.")
    return value


def string(value, name, limit=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        invalid(f"{name} must be nonempty text of at most {limit} characters without NUL.")
    return value


def identifier(value, name, pattern):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        invalid(f"Invalid {name}.")
    return value


def integer(value, name):
    if type(value) is not int or value < 0:
        invalid(f"{name} must be a nonnegative integer.")
    return value


def utc_now():
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def proposal(value):
    fields(value, ("name", "source", "challenges"), ("timezone", "rules"))
    zone = value.get("timezone")
    if zone is not None:
        string(zone, "timezone", 128)
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            invalid("timezone must identify an installed IANA time zone.")
    source = fields(value["source"], ("label", "text"))
    rules = fields(value.get("rules", {}), (), ("ai_assistance", "private_reporting"))
    if any(status not in RULE_VALUES for status in rules.values()):
        invalid("Rule states must be allowed, prohibited, conditional or unknown.")
    if not isinstance(value["challenges"], list) or not 1 <= len(value["challenges"]) <= 100:
        invalid("Supply between 1 and 100 challenges.")
    challenges = [challenge_spec(entry) for entry in value["challenges"]]
    if len({entry["id"] for entry in challenges}) != len(challenges):
        raise WorkspaceError("ambiguous_challenge", "Challenge IDs must be unique.")
    return {
        "name": string(value["name"], "name", 200),
        "timezone": zone,
        "source": {
            "label": string(source["label"], "source label", 200),
            "text": string(source["text"], "source text", 100_000),
        },
        "rules": {key: rules.get(key, "unknown") for key in ("ai_assistance", "private_reporting")},
        "challenges": challenges,
    }


def challenge_spec(value):
    fields(value, ("id", "title", "category", "statement"), ("points",))
    points = value.get("points")
    return {
        "id": identifier(value["id"], "challenge ID", CHALLENGE_ID),
        "title": string(value["title"], "title", 200),
        "category": string(value["category"], "category", 64),
        "statement": string(value["statement"], "statement", 8000),
        "points": None if points is None else integer(points, "points"),
    }


def mutation(operation, value):
    common = ("request_id", "expected_revision", "client")
    if operation == "begin":
        fields(value, common)
    elif operation == "checkpoint":
        fields(value, (*common, "attempt_id", "kind", "summary"), ("sources",))
        if value["kind"] not in KINDS:
            invalid("Unknown checkpoint kind.")
        string(value["summary"], "summary", 1600)
        sources = value.get("sources", [])
        if not isinstance(sources, list) or len(sources) > 8:
            invalid("Supply up to eight checkpoint sources.")
        for source in sources:
            string(source, "source reference", 200)
        value["sources"] = sources
    elif operation == "candidate":
        fields(value, (*common, "attempt_id", "value"))
        string(value["value"], "candidate value", 1000)
    else:
        fields(value, (*common, "attempt_id", "candidate_id", "confirmed", "feedback"))
        identifier(value["candidate_id"], "candidate ID", CANDIDATE_ID)
        if value["confirmed"] is not True:
            raise WorkspaceError("confirmation_required", "Record only a player-confirmed submission result.")
        string(value["feedback"], "feedback", 1000)
    identifier(value["request_id"], "request ID", REQUEST_ID)
    integer(value["expected_revision"], "expected revision")
    identifier(value["client"], "client", CLIENT)
    if operation != "begin":
        identifier(value["attempt_id"], "attempt ID", ATTEMPT_ID)
    return value
