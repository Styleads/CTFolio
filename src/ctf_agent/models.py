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
PART_ID = re.compile(r"P[1-9][0-9]{0,7}")
SUBMISSION_ID = re.compile(r"S[1-9][0-9]*")
CATEGORIES = {"crypto", "forensics", "misc", "osint", "pwn", "rev", "reverse", "steg", "web"}
CONTRIBUTIONS = ("SELF", "AI_ASSISTED", "TEAMMATE", "COLLABORATIVE", "UNKNOWN")
KINDS = ("observation", "failed_approach", "blocker", "next_step", "review")
BLOCKERS = ("MISSING_INPUT", "TOOL_UNAVAILABLE", "SCOPE_UNCLEAR", "CLIENT_RESTRICTION",
            "RATE_LIMIT", "NO_NEW_EVIDENCE", "CONTEXT_LIMIT", "HUMAN_REQUIRED")
RULE_VALUES = ("allowed", "prohibited", "conditional", "unknown")
RULE_NAMES = (
    "ai_assistance", "private_reporting", "autonomy", "external_sharing", "platform_access",
    "submission", "hint_use", "author_contact", "writeup_authorship", "disclosure",
    "publication_embargo",
)
CHALLENGE_FIELDS = (
    "title", "category", "statement", "points", "platform_id", "aliases", "flag_format",
    "attachments", "dependencies", "hints", "rules", "parts", "effort_minutes",
)
EVENT_FIELDS = ("name", "timezone", "timezone_text", "starts_at", "ends_at", "baseline", "flag_format", "scoring", "score_policy", "official_score", "score_adjustment", "reminder_minutes")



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


def source_spec(value):
    fields(value, ("label", "text"), ("message_id", "omissions"))
    source = {
        "label": string(value["label"], "source label", 200),
        "text": string(value["text"], "source text", 100_000),
    }
    if "message_id" in value:
        source["message_id"] = string(value["message_id"], "organizer message ID", 200)
    if "omissions" in value:
        source["omissions"] = text_list(value["omissions"], "source omission")
    return source


def rules_spec(value):
    fields(value, (), RULE_NAMES)
    rules = {}
    for name, rule in value.items():
        if isinstance(rule, str) and rule in RULE_VALUES:
            rules[name] = rule
        else:
            fields(rule, ("status", "conditions"))
            if rule["status"] not in RULE_VALUES:
                invalid("Unknown rule status.")
            rules[name] = {"status": rule["status"], "conditions": string(rule["conditions"], "conditions", 1000)}
    return rules


def rule_status(rule):
    return rule["status"] if isinstance(rule, dict) else rule


def nullable_text(value, name, limit=200):
    return None if value is None else string(value, name, limit)


def list_of(value, field, validate, limit=100):
    if not isinstance(value, list) or len(value) > limit:
        invalid(f"{field} must be a list of at most {limit} items.")
    return [validate(item) for item in value]


def text_list(value, name):
    return list_of(value, name, lambda item: string(item, name, 200))


def attachment_name(value):
    value = string(value, "attachment name", 240)
    if value in (".", "..") or "/" in value or "\\" in value or any(ord(char) < 32 for char in value):
        invalid("Attachment names must be plain filenames.")
    return value


def challenge_identifier(value):
    return identifier(value, "challenge ID", CHALLENGE_ID)


def hint_spec(value):
    fields(value, ("id",), ("title", "cost"))
    cost = value.get("cost")
    return {
        "id": identifier(value["id"], "hint ID", REQUEST_ID),
        "title": nullable_text(value.get("title"), "hint title"),
        "cost": None if cost is None else integer(cost, "hint cost"),
    }


def timestamp(value, name):
    try:
        date = datetime.fromisoformat(string(value, name, 64))
        if date.utcoffset() is None:
            invalid("Supply an explicit UTC offset for timestamps.")
        return date.astimezone(UTC).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        invalid("Invalid ISO 8601 timestamp.")


def part_spec(value):
    fields(value, ("id", "required"), ("points", "requires"))
    identifier(value["id"], "part ID", PART_ID)
    if type(value["required"]) is not bool:
        invalid("Part required must be true or false.")
    if value.get("points") is not None:
        integer(value["points"], "part points")
    if "requires" in value:
        list_of(value["requires"], "part prerequisites", lambda item: identifier(item, "part ID", PART_ID), limit=20)
    return dict(value)


def event_patch(value):
    fields(value, (), EVENT_FIELDS)
    result = dict(value)
    if "name" in value:
        result["name"] = string(value["name"], "name", 200)
    if value.get("timezone") is not None:
        try:
            ZoneInfo(string(value["timezone"], "timezone", 128))
        except (ValueError, ZoneInfoNotFoundError):
            invalid("timezone must identify an installed IANA time zone.")
    for key in ("timezone_text", "flag_format", "scoring"):
        if key in value:
            result[key] = nullable_text(value[key], key, 1000)
    if value.get("baseline") is not None:
        result["baseline"] = integer(value["baseline"], "baseline")
    for key in ("starts_at", "ends_at"):
        if value.get(key) is not None:
            result[key] = timestamp(value[key], key)
    if value.get("score_policy") not in (None, "current_value", "at_confirmation", "per_part"):
        invalid("Unknown scoring policy.")
    if value.get("official_score") is not None:
        score = fields(value["official_score"], ("value", "at", "source"), ("placement",))
        if type(score["value"]) is not int:
            invalid("Official score must be an integer.")
        if "placement" in score and integer(score["placement"], "placement") < 1:
            invalid("Official placement must be positive.")
        result["official_score"] = {**score, "at": timestamp(score["at"], "score timestamp"),
                                    "source": string(score["source"], "score source", 200)}
    if value.get("reminder_minutes") is not None:
        reminders = fields(value["reminder_minutes"], (), ("checkpoint", "reassess", "park"))
        for key, minutes in reminders.items():
            integer(minutes, key)
    if value.get("score_adjustment") is not None:
        adjustment = fields(value["score_adjustment"], ("bonuses", "penalties"))
        for key in adjustment:
            integer(adjustment[key], key)
    return result


def challenge_patch(value):
    fields(value, (), CHALLENGE_FIELDS)
    result = dict(value)
    for key, limit in (("title", 200), ("category", 64), ("statement", 8000), ("platform_id", 200), ("flag_format", 200)):
        if key in value:
            result[key] = string(value[key], key, limit) if key == "title" else nullable_text(value[key], key, limit)
    if value.get("points") is not None:
        result["points"] = integer(value["points"], "points")
    if "parts" in value:
        parts = list_of(value["parts"], "parts", part_spec, limit=20)
        if not any(part["required"] for part in parts) or len({part["id"] for part in parts}) != len(parts):
            invalid("Use unique part IDs and at least one required part.")
        earlier = set()
        for part in parts:
            if set(part.get("requires", ())) - earlier:
                invalid("Part prerequisites must refer to earlier parts in the proposal.")
            earlier.add(part["id"])
        result["parts"] = parts
    if value.get("effort_minutes") is not None:
        minutes = value["effort_minutes"]
        if type(minutes) is not list or len(minutes) != 2 or integer(minutes[0], "minimum minutes") > integer(minutes[1], "maximum minutes"):
            invalid("Supply an ascending effort range in minutes.")
    if "aliases" in value:
        result["aliases"] = text_list(value["aliases"], "alias")
    if "attachments" in value:
        result["attachments"] = list_of(value["attachments"], "expected attachments", attachment_name)
    if "dependencies" in value:
        result["dependencies"] = list_of(value["dependencies"], "dependencies", challenge_identifier)
    if "hints" in value:
        hints = list_of(value["hints"], "hint offers", hint_spec)
        if len({item["id"] for item in hints}) != len(hints):
            invalid("Hint IDs must be unique within a challenge.")
        result["hints"] = hints
    if "rules" in value:
        result["rules"] = rules_spec(value["rules"])
    return result


def challenge_spec(value):
    fields(value, ("id", "title"), CHALLENGE_FIELDS)
    patch = challenge_patch({key: item for key, item in value.items() if key != "id"})
    return {"id": challenge_identifier(value["id"]), "category": None, "statement": None, "points": None, **patch}


def proposal(value, *, extended=False):
    fields(value, ("name", "source", "challenges"), (*EVENT_FIELDS, "rules"))
    metadata = event_patch({key: item for key, item in value.items() if key in EVENT_FIELDS})
    rules = rules_spec(value.get("rules", {}))
    challenges = list_of(value["challenges"], "challenges", challenge_spec, limit=500 if extended else 100)
    if not challenges and not extended:
        invalid("Supply at least one challenge.")
    result = {
        "timezone": None, **metadata, "source": source_spec(value["source"]),
        "rules": {"ai_assistance": "unknown", "private_reporting": "unknown", **rules}, "challenges": challenges,
    }
    validate_event_state(result)
    return result


def validate_event_state(state):
    challenges = state["challenges"]
    ids = {entry["id"] for entry in challenges}
    platform_ids = [entry["platform_id"] for entry in challenges if entry.get("platform_id")]
    if len(ids) != len(challenges) or len(set(platform_ids)) != len(platform_ids):
        raise WorkspaceError("ambiguous_challenge", "Challenge IDs and platform IDs must be unique.")
    if any(entry.get("platform_id") in ids - {entry["id"]} for entry in challenges):
        raise WorkspaceError("ambiguous_challenge", "A platform ID matches another challenge's stable ID.")
    if state.get("starts_at") and state.get("ends_at"):
        start = datetime.fromisoformat(state["starts_at"])
        end = datetime.fromisoformat(state["ends_at"])
        if start > end:
            invalid("Event end must be at or after the start.")
    dependencies = {entry["id"]: set(entry.get("dependencies", ())) for entry in challenges}
    pending = set(ids)
    if any(required - ids for required in dependencies.values()):
        invalid("Challenge dependencies must name existing challenges.")
    while pending:
        available = {key for key in pending if not dependencies[key].intersection(pending)}
        if not available:
            invalid("Challenge dependencies must not form a cycle.")
        pending -= available


def mutation(operation, value):
    common = ("request_id", "expected_revision", "client")
    if operation == "begin":
        fields(value, common, ("expected_event_revision", "reclaim_reason"))
        if "reclaim_reason" in value:
            string(value["reclaim_reason"], "reclaim reason", 1000)
    elif operation == "checkpoint":
        fields(value, (*common, "attempt_id", "kind", "summary"), ("sources", "expected_event_revision", "work_state", "blocker_code", "label", "consulted_solution"))
        if value["kind"] not in KINDS:
            invalid("Unknown checkpoint kind.")
        string(value["summary"], "summary", 1600)
        sources = value.get("sources", [])
        if not isinstance(sources, list) or len(sources) > 8:
            invalid("Supply up to eight checkpoint sources.")
        for source in sources:
            string(source, "source reference", 200)
        if value.get("work_state") not in (None, "IN_PROGRESS", "WAITING_USER", "BLOCKED", "PARKED"):
            invalid("Unknown work state.")
        if value.get("blocker_code") not in (None, *BLOCKERS):
            invalid("Unknown blocker code.")
        if value.get("label") not in (None, "OBSERVED", "VERIFIED", "INFERRED", "HYPOTHESIS", "REJECTED"):
            invalid("Unknown evidence label.")
        if "consulted_solution" in value and type(value["consulted_solution"]) is not bool:
            invalid("consulted_solution must be true or false.")
        if value["kind"] == "review" and not sources:
            invalid("Cite primary evidence for a review.")
        value["sources"] = sources
    elif operation == "candidate":
        fields(value, (*common, "attempt_id", "value"), ("expected_event_revision", "revalidate_candidate_id", "part_id"))
        if "revalidate_candidate_id" in value:
            identifier(value["revalidate_candidate_id"], "candidate ID", CANDIDATE_ID)
        string(value["value"], "candidate value", 1000)
    else:
        optional = ("expected_event_revision", "part_id", "candidate_id", "attempt_id", "contribution", "value")
        required = (*common, "confirmed", "feedback")
        if operation == "correct":
            required += ("supersedes", "result", "source")
            identifier(fields(value, required, ("expected_event_revision",))["supersedes"], "submission ID", SUBMISSION_ID)
            if value["result"] not in ("ACCEPTED", "REJECTED", "VOID"):
                invalid("Unknown corrected result.")
            string(value["source"], "correction evidence", 1000)
        else:
            fields(value, required, optional)
            if "candidate_id" in value:
                identifier(value["candidate_id"], "candidate ID", CANDIDATE_ID)
            if value.get("contribution", "UNKNOWN") not in CONTRIBUTIONS:
                invalid("Unknown contribution.")
            if "value" in value:
                string(value["value"], "manual answer", 1000)
                if "candidate_id" in value:
                    invalid("Supply a candidate ID or a manual answer.")
            if operation == "reject" and "candidate_id" not in value:
                invalid("Rejection requires an explicit candidate ID.")
            if "candidate_id" not in value and "value" not in value and value.get("contribution") != "TEAMMATE":
                invalid("Supply a candidate, a manual answer, or teammate credit.")
        if value["confirmed"] is not True:
            raise WorkspaceError("confirmation_required", "Record only a player-confirmed submission result.")
        string(value["feedback"], "feedback", 1000)
    identifier(value["request_id"], "request ID", REQUEST_ID)
    integer(value["expected_revision"], "expected revision")
    if "expected_event_revision" in value:
        integer(value["expected_event_revision"], "expected event revision")
    identifier(value["client"], "client", CLIENT)
    if "part_id" in value and value["part_id"] != "WHOLE":
        identifier(value["part_id"], "part ID", PART_ID)
    if operation in ("checkpoint", "candidate") or "attempt_id" in value:
        identifier(value["attempt_id"], "attempt ID", ATTEMPT_ID)
    return value
