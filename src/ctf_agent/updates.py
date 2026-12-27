"""Typed event changes and the append-only event audit."""

import hashlib
import json
from copy import deepcopy
from datetime import datetime

from .events import backup_legacy, current, find_challenge, load_event, upgrade_record
from .finish_state import require_live
from .models import (
    REQUEST_ID, challenge_identifier, challenge_patch, challenge_spec, event_patch, fields,
    hint_spec, identifier, integer, invalid, list_of, rules_spec, source_spec, utc_now,
    proposal,
)
from .storage import WorkspaceError, write_record, writer_lock


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def source_fingerprint(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def envelope(raw, required, optional=()):
    fields(raw, ("request_id", "expected_revision", *required), optional)
    identifier(raw["request_id"], "request ID", REQUEST_ID)
    integer(raw["expected_revision"], "expected event revision")
    return raw


def event_update(raw):
    envelope(raw, ("source", "changes"), ("supersedes",))
    changes = list_of(raw["changes"], "changes", normalize_change, limit=50)
    if not changes:
        invalid("Supply at least one event change.")
    supersedes = raw.get("supersedes")
    return {
        **raw, "source": source_spec(raw["source"]), "changes": changes,
        "supersedes": None if supersedes is None else integer(supersedes, "superseded revision"),
    }


def normalize_change(change):
    if type(change) is not dict:
        invalid("Expected a change object.")
    kind = change.get("kind")
    if kind == "event":
        fields(change, ("kind", "set"))
        return {"kind": kind, "set": nonempty(event_patch(change["set"]))}
    if kind == "rules":
        fields(change, ("kind", "set"), ("challenge_id",))
        selected = change.get("challenge_id")
        return {
            "kind": kind, "challenge_id": None if selected is None else challenge_identifier(selected),
            "set": nonempty(rules_spec(change["set"])),
        }
    if kind == "add_challenge":
        fields(change, ("kind", "challenge"))
        return {"kind": kind, "challenge": challenge_spec(change["challenge"])}
    if kind == "challenge":
        fields(change, ("kind", "challenge_id", "set"))
        patch = nonempty(challenge_patch(change["set"]))
        if "parts" in patch:
            invalid("Part definitions are fixed when the challenge is added.")
        if "rules" in patch or "hints" in patch:
            invalid("Use scoped rules and hint_offer changes for existing challenges.")
        return {"kind": kind, "challenge_id": challenge_identifier(change["challenge_id"]), "set": patch}
    if kind == "hint_offer":
        fields(change, ("kind", "challenge_id", "hint"))
        return {"kind": kind, "challenge_id": challenge_identifier(change["challenge_id"]), "hint": hint_spec(change["hint"])}
    if kind == "hint_purchase":
        fields(change, ("kind", "challenge_id", "hint_id", "receipt_id", "cost", "confirmed"))
        if change["confirmed"] is not True:
            raise WorkspaceError("confirmation_required", "Record only a player-confirmed hint purchase.")
        return {
            "kind": kind, "challenge_id": challenge_identifier(change["challenge_id"]),
            "hint_id": identifier(change["hint_id"], "hint ID", REQUEST_ID),
            "receipt_id": identifier(change["receipt_id"], "hint receipt ID", REQUEST_ID),
            "cost": integer(change["cost"], "confirmed hint cost"),
            "confirmed": True,
        }
    invalid("Unknown event change kind.")


def nonempty(patch):
    if not patch:
        invalid("A change must specify at least one field.")
    return patch


def record_patch(target, patch, prefix):
    differences = []
    for key, after in patch.items():
        before = target.get(key)
        target[key] = after
        differences.append({"scope": f"{prefix}/{key}", "before": before, "after": after})
    return differences


def update_challenge(challenge, patch):
    identifier = challenge["id"]
    previous_title = challenge["title"]
    renamed = patch.get("title", previous_title) != previous_title
    if renamed or "aliases" in patch:
        aliases = [*challenge.get("aliases", ()), *patch.get("aliases", ())]
        if renamed:
            aliases.append(previous_title)
        patch = {**patch, "aliases": list(dict.fromkeys(aliases))}
        if len(patch["aliases"]) > 100:
            invalid("A challenge can contain at most 100 aliases.")
    return record_patch(challenge, patch, identifier)


def apply_changes(event, raw):
    state = event["current"]
    differences = []
    stale = set()
    all_stale = False
    for change in raw["changes"]:
        kind = change["kind"]
        selected = change.get("challenge_id")
        challenge = find_challenge(event, selected) if selected else None
        if kind == "event":
            new_score = change["set"].get("official_score")
            old_score = state.get("official_score")
            if old_score and new_score and raw["supersedes"] is None:
                if datetime.fromisoformat(new_score["at"]) < datetime.fromisoformat(old_score["at"]):
                    invalid("An older official score cannot replace the current observation.")
            differences.extend(record_patch(state, change["set"], "event"))
            all_stale |= any(
                item["scope"] == "event/flag_format" and item["before"] != item["after"] for item in differences
            )
        elif kind == "rules":
            target = challenge if challenge is not None else state
            deltas = record_patch(target.setdefault("rules", {}), change["set"], f"{selected or 'event'}/rules")
            differences.extend(deltas)
            if any(item["before"] != item["after"] for item in deltas):
                if selected is None:
                    all_stale = True
                else:
                    stale.add(selected)
        elif kind == "add_challenge":
            added = change["challenge"]
            if any(entry["id"] == added["id"] for entry in state["challenges"]):
                raise WorkspaceError("ambiguous_challenge", "That challenge ID already exists. Use a challenge update.")
            state["challenges"].append(deepcopy(added))
            differences.append({"scope": f"{added['id']}/identity", "before": None, "after": added})
        elif kind == "challenge":
            prior = challenge.get("platform_id")
            if prior in event.get("platform", {}).get("observed", {}) and change["set"].get("platform_id", prior) != prior:
                invalid("A linked challenge's platform ID is fixed.")
            deltas = update_challenge(challenge, change["set"])
            differences.extend(deltas)
            if any(
                item["before"] != item["after"] and item["scope"].rsplit("/", 1)[1] in ("statement", "flag_format", "dependencies", "attachments")
                for item in deltas
            ):
                stale.add(selected)
        elif kind == "hint_offer":
            hint = change["hint"]
            offers = challenge.setdefault("hints", [])
            old = next((entry for entry in offers if entry["id"] == hint["id"]), None)
            if old is not None:
                offers[offers.index(old)] = hint
            else:
                offers.append(hint)
            differences.append({"scope": f"{selected}/hints/{hint['id']}", "before": old, "after": hint})
        elif kind == "hint_purchase":
            receipt_id = change["receipt_id"]
            old = event["hint_purchases"].get(receipt_id)
            if not any(entry["id"] == change["hint_id"] for entry in challenge.get("hints", ())):
                raise WorkspaceError("unknown_hint", "Record an offer for this hint before recording its purchase.")
            purchase = {key: change[key] for key in ("challenge_id", "hint_id", "receipt_id", "cost")}
            if old is None and any(
                entry["challenge_id"] == selected and entry["hint_id"] == purchase["hint_id"]
                for entry in event["hint_purchases"].values()
            ):
                raise WorkspaceError("duplicate_receipt", "A purchase already exists for this hint offer.")
            if old is not None:
                if old == purchase:
                    raise WorkspaceError("duplicate_receipt", "This purchase receipt is already recorded.")
                if raw["supersedes"] is None or any(old[key] != purchase[key] for key in ("challenge_id", "hint_id")):
                    raise WorkspaceError("receipt_conflict", "This receipt requires a correction to the original purchase.")
            differences.extend(record_patch(event["hint_purchases"], {receipt_id: purchase}, f"{selected}/purchases"))
    # Validate the assembled projection against the same limits used on reopen.
    proposal(state, extended=event["schema_version"] in (3, 4))
    scopes = [item["scope"] for item in differences]
    if len(scopes) != len(set(scopes)):
        invalid("An update cannot change the same field or receipt twice.")
    if raw["supersedes"] is not None:
        previous = next((entry for entry in event["updates"] if entry["revision"] == raw["supersedes"]), None)
        if not previous or not previous.get("source") or not set(scopes) <= set(previous["scopes"]):
            raise WorkspaceError("correction_scope", "Select an earlier organizer revision covering these fields.")
        for scope in scopes:
            latest = next(entry for entry in reversed(event["updates"]) if scope in entry["scopes"])
            if latest["revision"] != previous["revision"]:
                raise WorkspaceError("correction_scope", "Correct the latest revision for each affected field.")
    if all_stale:
        stale.update(entry["id"] for entry in state["challenges"])
    return differences, sorted(stale)


def request_receipt(event, raw, request_digest):
    for entry in event["updates"]:
        if entry["request_id"] != raw["request_id"]:
            continue
        if entry["request_digest"] != request_digest:
            raise WorkspaceError("request_conflict", "Request ID already belongs to a different event change.")
        return entry["response"]
    return None


def check_revision(event, expected):
    if event["revision"] != expected:
        raise WorkspaceError("stale_revision", "Event changed. Refresh context before writing.")


def commit(root, original, event, receipt, persist):
    event["revision"] += 1
    event["updates"].append(receipt)
    for challenge_id in receipt["response"]["stale_challenges"]:
        event["work_revisions"][challenge_id] = event["revision"]
    if persist:
        if original["schema_version"] == 1:
            backup_legacy(root)
        write_record(root / ".ctf" / "event.json", event)
    return receipt["response"]


def update(root, raw, apply=False, official_correction=False):
    payload = event_update(raw)
    request_digest = digest(["update", payload])

    def perform():
        original = load_event(root)
        event = deepcopy(upgrade_record(original))
        replay = request_receipt(event, payload, request_digest)
        if replay is not None:
            return replay
        source = payload["source"]
        if source.get("message_id") and source["message_id"] == event["import"]["source"].get("message_id"):
            raise WorkspaceError("source_conflict", "This message identifies the initial import. Use a new correction source.")
        normalized = " ".join(source["text"].split())
        content_digest = digest([payload["changes"], payload["supersedes"]])
        scope = change_scope(payload["changes"])
        for entry in event["updates"]:
            earlier = entry.get("source")
            if not earlier:
                continue
            if source.get("message_id"):
                match = earlier.get("message_id") == source["message_id"]
            else:
                match = (
                    not earlier.get("message_id")
                    and " ".join(earlier["text"].split()) == normalized
                    and entry["change_scope"] == scope
                )
            if match:
                if entry["change_digest"] != content_digest or " ".join(earlier["text"].split()) != normalized:
                    raise WorkspaceError("source_conflict", "This organizer source already has a different interpretation. Use a new correction source.")
                return entry["response"]
        require_live(root, event, correction=official_correction)
        if official_correction and not payload["source"].get("message_id"):
            invalid("An official correction requires its organizer message ID.")
        check_revision(event, payload["expected_revision"])
        differences, stale = apply_changes(event, payload)
        revision = event["revision"] + 1
        response = {
            "event_id": event["event_id"], "revision": revision, "source_id": f"SRC-{revision:04d}",
            "stale_challenges": stale, "changes": differences,
            "supersedes": payload["supersedes"], "applied": apply,
        }
        receipt = {
            "revision": revision, "request_id": payload["request_id"], "request_digest": request_digest,
            "change_digest": content_digest, "change_scope": scope,
            "source": source, "source_digest": source_fingerprint(source["text"]), "at": utc_now(),
            "scopes": [item["scope"] for item in differences], "response": response,
        }
        return commit(root, original, event, receipt, apply)

    if not apply:
        return perform()
    load_event(root)
    with writer_lock(root / ".ctf"):
        return perform()


def change_scope(changes):
    scope = []
    for change in changes:
        kind = change["kind"]
        selected = change.get("challenge_id") or change.get("challenge", {}).get("id") or "event"
        key = list(sorted(change["set"])) if "set" in change else change.get("hint_id", change.get("hint", {}).get("id"))
        scope.append(digest([kind, selected, key]))
    return sorted(scope)


def history(root, source_revision=None):
    event = load_event(root)
    if source_revision == 1:
        source = event["import"]["source"]
        return {"revision": 1, "source_id": "SRC-0001", "source": source, "source_digest": source_fingerprint(source["text"])}
    entries = event.get("updates", [])
    if source_revision is not None:
        for entry in entries:
            if entry["revision"] == source_revision:
                return {**entry["response"], "at": entry["at"], "source": entry.get("source"),
                        "source_digest": entry.get("source_digest")}
        raise WorkspaceError("unknown_revision", "No event update has this revision.")
    state = current(event)
    return {
        "event_id": event["event_id"], "revision": event["revision"],
        "event": {key: state[key] for key in ("name", "timezone", "starts_at", "ends_at", "baseline") if key in state},
        "challenge_ids": [challenge["id"] for challenge in state["challenges"]],
        "updates": [
            {"revision": entry["revision"], "at": entry["at"], "scopes": entry["scopes"],
             "source_id": entry["response"].get("source_id")}
            for entry in entries[-20:]
        ],
    }
