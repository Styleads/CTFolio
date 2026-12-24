"""Read models for triage, status, and two-pass evidence review."""

from collections import Counter
from datetime import datetime

from .attachments import list_attachments
from .challenges import candidate_views, effective_submissions, outcome, read_challenge, read_live, work_state
from .events import current, find_challenge, load_event, rules_for, work_revision
from .finish_state import read_finish, require_live
from .models import rule_status, utc_now
from .paths import inventory
from .storage import WorkspaceError


def seconds_since(earlier, later):
    return int((datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds())


def earned_awards(challenge, record, policy):
    if policy == "per_part":
        if any(part["id"] == "WHOLE" and part["confirmation"] for part in record["parts"]):
            return [challenge.get("points")]
        return [part.get("points") for part in record["parts"] if part["confirmation"]]
    if outcome(record) != "SOLVED":
        return [None] if policy is None and outcome(record) == "PARTIAL" else []
    if policy == "current_value":
        return [challenge.get("points")]
    if policy == "at_confirmation":
        required = [part for part in record["parts"] if part["required"]]
        whole = next((part for part in record["parts"] if part["id"] == "WHOLE" and part["confirmation"]), None)
        submission_number = lambda entry: int(entry["submission_id"][1:])
        completion = []
        if all(part["confirmation"] for part in required):
            completion.append(max((part["confirmation"] for part in required), key=submission_number))
        if whole:
            completion.append(whole["confirmation"])
        first = min(completion, key=submission_number)
        return [next(
            entry.get("observed_points") for part in record["parts"] for entry in effective_submissions(part)
            if entry["id"] == first["submission_id"]
        )]
    return [None]


def score(event, items, now):
    state = current(event)
    policy = state.get("score_policy")
    awards = [(challenge["id"], earned_awards(challenge, record, policy)) for challenge, record in items]
    unknown = [challenge_id for challenge_id, values in awards if None in values]
    earned = sum(award for _, values in awards for award in values if award is not None)
    hints = sum(purchase["cost"] for purchase in event.get("hint_purchases", {}).values())
    baseline = state.get("baseline")
    adjustment = state.get("score_adjustment") or {"bonuses": 0, "penalties": 0}
    complete = baseline is not None and policy is not None and not unknown
    return {
        "official": state.get("official_score"),
        "local": {
            "value": baseline + earned - hints + adjustment["bonuses"] - adjustment["penalties"] if complete else None,
            "complete": complete, "at": now, "source": "local event ledger", "policy": policy,
            "baseline": baseline, "known_earned": earned, "hint_charges": hints,
            **adjustment, "unknown_awards": unknown,
        },
    }


def blockers(event, challenge, record, results):
    challenge_id = challenge["id"]
    reasons = []
    ai_rule = rules_for(event, challenge).get("ai_assistance")
    if ai_rule != "allowed":
        reasons.append({"code": "AI_RULE", "status": ai_rule})
    platform = event.get("platform", {})
    remote = challenge.get("platform_id")
    if remote in platform.get("unavailable", ()):
        reasons.append({"code": "PLATFORM_UNAVAILABLE"})
    if challenge["statement"] is None:
        observed = platform.get("observed", {}).get(remote)
        opened = remote in event.get("opened_details", ()) or (
            observed is not None and bool(observed.keys() & {"statement", "attachments"}))
        unopened = observed is not None and not opened
        reasons.append({"code": "DETAIL_NOT_FETCHED" if unopened else "MISSING_STATEMENT"})
    registered = {item["name"] for item in list_attachments(event, challenge_id)}
    missing = [name for name in challenge.get("attachments", ()) if name not in registered]
    if missing:
        reasons.append({"code": "MISSING_INPUT", "files": missing})
    unmet = [key for key in challenge.get("dependencies", ()) if results[key] != "SOLVED"]
    if unmet:
        reasons.append({"code": "DEPENDENCY", "challenges": unmet})
    state = work_state(record)
    if state in ("WAITING_USER", "BLOCKED", "PARKED"):
        reasons.append({"code": state, "reason": record["checkpoints"][-1].get("blocker_code")})
    return reasons


def overview(root, triage=False):
    event = load_event(root)
    state = current(event)
    finish = read_finish(root, event)
    items = [(challenge, read_live(root, event, challenge["id"], finish)) for challenge in state["challenges"]]
    results = {challenge["id"]: outcome(record) for challenge, record in items}
    now = utc_now()
    remaining = None if not state.get("ends_at") else max(0, seconds_since(now, state["ends_at"]))
    early = bool(state.get("starts_at") and seconds_since(now, state["starts_at"]) > 0)
    eligible, blocked, owners = [], [], []
    pending = personal = 0
    for challenge, record in items:
        challenge_id = challenge["id"]
        pending += sum(view["state"] == "FOUND" for view in candidate_views(record, work_revision(event, challenge_id)))
        if not finish and work_state(record) == "IN_PROGRESS":
            owners.append({"id": challenge_id, "client": record["attempts"][-1]["client"]})
        if results[challenge_id] == "SOLVED":
            personal += any((part["confirmation"] or {}).get("contribution") in (
                "SELF", "AI_ASSISTED", "COLLABORATIVE"
            ) for part in record["parts"])
            continue
        reasons = blockers(event, challenge, record, results)
        unopened = triage and any(reason["code"] == "DETAIL_NOT_FETCHED" for reason in reasons)
        if unopened:
            reasons = [reason for reason in reasons if reason["code"] != "DETAIL_NOT_FETCHED"]
            if any(rule_status(rules.get("platform_access", default)) != "allowed" for rules, default in (
                (state["rules"], None), (challenge.get("rules", {}), "allowed"),
            )):
                reasons.append({"code": "PLATFORM_RULE"})
        effort = challenge.get("effort_minutes")
        if finish:
            reasons.append({"code": "EVENT_FINISHED"})
        elif remaining == 0 or early:
            reasons.append({"code": "EVENT_CLOSED" if remaining == 0 else "EVENT_NOT_STARTED"})
        elif remaining is not None and effort and effort[0] * 60 > remaining:
            reasons.append({"code": "TIME_LIMIT"})
        if reasons:
            blocked.append({"id": challenge_id, "reasons": reasons})
        else:
            choice = {"id": challenge_id, "points": challenge.get("points"), "effort_minutes": effort,
                      "work_state": "READY" if not record["attempts"] else work_state(record)}
            if unopened:
                choice.update(detail_state="UNOPENED", detail_action=f"ctf-agent sync {challenge_id} --apply")
            eligible.append(choice)
    eligible.sort(key=lambda item: (
        item["effort_minutes"] is None, item["points"] is None, -(item["points"] or 0), item["id"]
    ))
    limits = 5
    data = {
        "event_revision": event["revision"], "seconds_left": 0 if finish else remaining,
        "cutoff": finish["cutoff"] if finish else None,
        "choices": eligible[:limits], "blocked": blocked[:limits], "blocked_count": len(blocked),
    }
    if triage:
        tools, warnings = inventory()
        return {**data, "tools": tools, "ranking": "Known effort first, then observed points"}, warnings
    counts = Counter(results.values())
    return {
        **data, "counts": {label: counts[label] for label in ("SOLVED", "PARTIAL", "UNSOLVED", "UNATTEMPTED")},
        "personal_completed": personal, "pending_confirmations": pending, "active_owners": owners[:limits],
        "score": score(event, items, now),
    }, []


def review(root, challenge_id, comparison=False, expected_event=None, expected_challenge=None, practice=False):
    event = load_event(root)
    challenge = find_challenge(event, challenge_id)
    if practice:
        require_live(root, event, practice=True)
        record = read_challenge(root, event, challenge_id, practice=True)
    else:
        record = read_live(root, event, challenge_id, read_finish(root, event))
    revision = work_revision(event, challenge_id)
    revisions = {"event_revision": event["revision"], "revision": record["revision"]}
    if comparison:
        if (expected_event, expected_challenge) != (event["revision"], record["revision"]):
            raise WorkspaceError("stale_revision", "Read the primary review again before comparing interpretations.")
        return {
            **revisions, "prior_interpretations": [
                {**entry, "stale": entry.get("work_revision", 1) != revision}
                for entry in record["checkpoints"][-10:]
            ],
        }
    submissions = sorted(
        ((part["id"], entry) for part in record["parts"] for entry in part["submissions"]),
        key=lambda item: int(item[1]["id"][1:]),
    )[-20:]
    return {
        **revisions, "id": challenge_id, "statement": challenge["statement"],
        "rules": rules_for(event, challenge), "attachments": list_attachments(event, challenge_id),
        "work_revision": revision,
        "submission_facts": [
            {key: value for key, value in entry.items()
             if key in ("id", "candidate_id", "result", "at", "supersedes", "work_revision")}
            | {"part_id": part_id}
            for part_id, entry in submissions
        ],
    }
