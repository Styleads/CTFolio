"""Finalize private reports with reusable sections and immutable event snapshots."""

import hashlib
import os
import re
import string
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from .attachments import list_attachments
from .challenges import candidate_views, effective_submissions, outcome, paths, read_challenge, read_live
from .events import current, load_event, rules_for, work_revision
from .finish_state import read_finish
from .learning import sync_aggregates
from .models import CATEGORIES, rule_status, utc_now
from .storage import WorkspaceError, atomic_write, ensure_directory, read_bytes, read_record, regular_fd, sync_directory, write_record, writer_lock
from .updates import digest
from .workflow import score

HEADER = b"<!-- CTfolio generated sha256="
TEMPLATE = 1
PERSONAL = {"SELF", "AI_ASSISTED", "COLLABORATIVE"}
CREDIT = PERSONAL | {"TEAMMATE", "UNKNOWN"}
OUTCOMES = ("SOLVED", "PARTIAL", "UNSOLVED", "UNATTEMPTED", "UNVERIFIED")


def printable(value, *, multiline):
    return "".join(
        char if char.isprintable() or (multiline and char in "\n\t") else f"\\u{ord(char):04x}"
        for char in value
    )


def inline(value):
    return "".join(
        f"\\{char}" if char in string.punctuation else char
        for char in printable(value, multiline=False)
    )


def block(value):
    return "\n".join(f"    {line}" for line in printable(value, multiline=True).split("\n"))


def generated(body):
    return HEADER + hashlib.sha256(body).hexdigest().encode("ascii") + b" -->\n\n" + body


def previous_report(path):
    try:
        previous = read_bytes(path)
    except FileNotFoundError:
        return None
    _, separator, body = previous.partition(b"\n\n")
    if not separator or previous != generated(body):
        raise WorkspaceError("report_conflict", f"{path.name} contains edits. Preserve it separately before rebuilding.")
    return previous


def save_report(path, body, previous):
    rendered = generated(body)
    if rendered != previous:
        if previous_report(path) != previous:
            raise WorkspaceError("report_conflict", f"{path.name} changed during finalization.")
        atomic_write(path, rendered)


def category(challenge):
    name = (challenge.get("category") or "").lower()
    return name if name in CATEGORIES else "other"


def contribution(record):
    return sorted({
        credit if credit in CREDIT else "UNKNOWN"
        for part in record["parts"] if part["confirmation"]
        for credit in [part["confirmation"].get("contribution", "UNKNOWN")]
    })


def audit(root, event, challenge, record):
    challenge_id = challenge["id"]
    issues = []
    if record and any(item["state"] == "FOUND" for item in candidate_views(record, work_revision(event, challenge_id))):
        issues.append("Pending candidate confirmation")
    if not challenge["statement"]:
        issues.append("Missing statement")
    attachments = list_attachments(event, challenge_id)
    if set(challenge.get("attachments", ())) - {info["name"] for info in attachments}:
        issues.append("Expected attachments remain unregistered")
    versions = event.get("attachments", {}).get(challenge_id, {}).values()
    for version in (item for history in versions for item in history):
        sha = version["sha256"]
        try:
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise ValueError
            directory = root / ".ctf" / "attachments"
            ensure_directory(directory)
            with os.fdopen(regular_fd(directory / sha, os.O_RDONLY), "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                    raise ValueError
        except (ValueError, WorkspaceError, OSError):
            issues.append("Missing or damaged registered original")
            break
    return issues


def read_narrative(root, challenge_id):
    parent, directory, _ = paths(root, challenge_id)
    try:
        ensure_directory(parent)
        ensure_directory(directory)
        with os.fdopen(regular_fd(directory / "writeup.md", os.O_RDONLY), "rb") as stream:
            narrative = stream.read(256 * 1024 + 1)
        if len(narrative) > 256 * 1024:
            return None, ["Player writeup exceeds 256 KiB"]
        return narrative.decode("utf-8"), []
    except FileNotFoundError:
        return None, []
    except (WorkspaceError, OSError, UnicodeError):
        return None, ["Player writeup could not be read"]


def section(challenge, record, issues, narrative, work, include_answers, restricted_authorship):
    lines = [f"## {challenge['id']}", inline(challenge["title"])]
    result = outcome(record) if record else "UNVERIFIED"
    lines.extend([f"Outcome **{result}**", "### Statement", block(challenge["statement"] or "No statement was supplied.")])
    if restricted_authorship:
        lines.append("Authorship is restricted. This section provides a private evidence outline. Review attribution and organizer rules before using it.")
    if narrative:
        lines.extend(["### Player writeup", block(narrative)])
    if issues:
        lines.extend(["### Open items", *[f"- {issue}" for issue in issues]])
    if record is None:
        return "\n\n".join(lines)
    if record["checkpoints"]:
        lines.append("### Attempt journal")
        for item in record["checkpoints"]:
            stale = " · STALE" if item.get("work_revision", 1) != work else ""
            label = item.get("label") or item["kind"]
            lines.extend([f"{item['id']} · {item['attempt_id']}{stale} · {inline(label)}", block(item["summary"])])
            if item["sources"]:
                lines.append(block("\n".join(item["sources"])))
    lines.append("### Parts")
    for part in record["parts"]:
        part_id = part["id"]
        confirmed = part["confirmation"]
        award = f" · observed award {part['points']}" if part.get("points") is not None else ""
        credit = ", " + inline(confirmed.get("contribution", "UNKNOWN")) if confirmed else ""
        lines.append(f"- {part_id} · {'confirmed' if confirmed else 'unconfirmed'}{credit}{award}")
        for item in effective_submissions(part):
            label = f"{part_id} · " if len(record["parts"]) > 1 or part_id != "P1" else ""
            candidate = item["candidate_id"] or "Answer undisclosed"
            who = item["attempt_id"] or item.get("contribution", "UNKNOWN")
            lines.append(f"- {label}{candidate} · {item['result']} ({who})")
        for item in part["submissions"]:
            if "supersedes" in item:
                lines.append(f"- {item['id']} revises {item['supersedes']} to {item['result']}.")
        if include_answers and confirmed and confirmed["candidate_id"] is not None:
            accepted = next(item["value"] for item in part["candidates"] if item["id"] == confirmed["candidate_id"])
            lines.extend([f"Accepted answer for {part_id}", block(accepted or "Answer omitted in transfer")])
    return "\n\n".join(lines)


def cache_section(directory, checksum, render):
    path = directory / f"{checksum}.md"
    try:
        cached = previous_report(path)
        if cached is not None:
            return cached.partition(b"\n\n")[2].decode("utf-8")
        content = render()
        atomic_write(path, generated(content.encode("utf-8")))
        return content
    except (UnicodeError, WorkspaceError):
        raise WorkspaceError("section_conflict", "A private cached section was edited or damaged.") from None


def collect(root, event, cache, include_answers, state):
    rows, sections, readable, revisions, proposals = [], [], [], {}, set()
    incomplete = False
    for challenge in current(event)["challenges"]:
        key = challenge["id"]
        rules = rules_for(event, challenge)
        record = None
        issues = []
        try:
            record = read_live(root, event, key, state)
            readable.append((challenge, record))
        except (WorkspaceError, OSError):
            issues.append("Challenge record unavailable. Check the original before relying on this report.")
            incomplete = True
        revisions[key] = record["revision"] if record else None
        if rules.get("private_reporting") != "allowed":
            sections.append(f"## {key}\n\nPrivate reporting is restricted for this challenge.")
            rows.append({"id": key, "restricted": True})
            continue
        issues.extend(audit(root, event, challenge, record))
        incomplete |= any(issue.startswith(("Missing", "Expected")) for issue in issues)
        narrative, writing_issues = read_narrative(root, key)
        issues.extend(writing_issues)
        incomplete |= bool(writing_issues)
        row = {
            "id": key, "title": challenge["title"], "category": category(challenge), "points": challenge["points"],
            "outcome": outcome(record) if record else "UNVERIFIED", "contribution": contribution(record) if record else [],
            "shareable": (
                rules.get("external_sharing") == "allowed"
                and rules.get("disclosure", "allowed") == "allowed"
                and "publication_embargo" not in rules
            ),
            "attempts": len(record["attempts"]) if record else 0,
        }
        rows.append(row)
        if record:
            if any(entry["result"] == "REJECTED" for part in record["parts"] for entry in effective_submissions(part)):
                proposals.add("separate-feedback")
            if len(record["attempts"]) > 1:
                proposals.add("checkpoint-handoff")
            if any(entry["kind"] == "blocker" for entry in record["checkpoints"]):
                proposals.add("record-blockers")
        work = work_revision(event, key)
        args = (challenge, record, issues, narrative, work, include_answers, rules.get("writeup_authorship") != "allowed")
        checksum = digest([TEMPLATE, args])
        sections.append(cache_section(cache, checksum, lambda: section(*args)) if cache else section(*args))
        row["section"] = checksum
    return rows, sections, readable, revisions, sorted(proposals), incomplete


def counts(rows):
    counts_by_outcome = Counter(row.get("outcome") for row in rows)
    return ", ".join(f"{counts_by_outcome[label]} {label.lower()}" for label in OUTCOMES if counts_by_outcome[label]) or "No included results"


def practice_sections(root, event):
    result, answers = [], []
    readable = True
    for challenge in current(event)["challenges"]:
        key = challenge["id"]
        allowed = rules_for(event, challenge).get("private_reporting") == "allowed"
        try:
            record = read_challenge(root, event, key, practice=True)
        except (WorkspaceError, OSError):
            readable = False
            if allowed:
                result.append(f"### {key} practice\n\nPractice record unavailable.")
            continue
        answers.extend(candidate["value"] for part in record["parts"] for candidate in part["candidates"])
        if not allowed or not record["revision"]:
            continue
        lines = [f"### {key} practice", f"Practice outcome **{outcome(record)}**"]
        if any(item.get("consulted_solution") for item in record["checkpoints"]):
            lines.append("Official solution consultation recorded.")
        for item in record["checkpoints"]:
            lines.extend([item["id"], block(item["summary"])])
        result.append("\n\n".join(lines))
    return result, answers, readable


def assemble(event, snapshot, sections, practice):
    state = current(event)
    rows = snapshot["rows"]
    scores = snapshot["score"]
    local = scores["local"]
    official = scores["official"]
    lines = [
        f"# {inline(state['name'])} walkthrough", "Private event record",
        f"Cutoff {snapshot['cutoff']}" if snapshot["cutoff"] else "Draft before event cutoff",
        f"Snapshot {snapshot['revision']}" if snapshot["revision"] else "Draft revision",
    ]
    if snapshot["incomplete"]:
        lines.append("**Incomplete report.** Review open items and unverified records.")
    lines.extend(snapshot["audit_notes"])
    if state.get("starts_at") or state.get("ends_at"):
        zone = state.get("timezone") or "UTC"
        dates = [
            datetime.fromisoformat(state[key]).astimezone(ZoneInfo(zone)).isoformat() if state.get(key) else "unknown"
            for key in ("starts_at", "ends_at")
        ]
        lines.append(f"Event dates {dates[0]} to {dates[1]} ({inline(zone)}).")
    if state.get("scoring"):
        lines.extend(["Scoring rules", block(state["scoring"])])
    lines.append("Rules recorded for the event")
    lines.extend(f"- {inline(name)} · {inline(rule_status(rule))}" for name, rule in state["rules"].items())
    lines.extend([
        f"Reportable team outcomes · {counts(rows)}",
        f"Personal completed contributions · {sum(row.get('outcome') == 'SOLVED' and bool(PERSONAL.intersection(row['contribution'])) for row in rows)}",
        f"Local score estimate · {local['value'] if local['value'] is not None else 'incomplete'}",
        f"Confirmed hint charges · {local['hint_charges'] if local['hint_charges'] is not None else 'restricted'}",
        f"Official score · {official['value']} ({official['at']}, {inline(official['source'])})" if official else "Official score · unknown",
        "## Challenges",
    ])
    if official and "placement" in official:
        lines.insert(-1, f"Official placement · {official['placement']}")
    for row in rows:
        key = row["id"]
        detail = "Private reporting restricted" if row.get("restricted") else (
            f"{inline(row['title'])} · {row['category']} · {row['points'] if row['points'] is not None else 'unknown'} points"
            f" · {row['outcome']} · {', '.join(row['contribution']) or 'no recorded credit'}"
        )
        lines.append(f"- [{key}](#{key.lower()}) · {detail}")
    lines.extend(sections)
    lines.extend(["## Retrospective", "Active and waiting time were not measured."])
    for name in sorted({row["category"] for row in rows if "category" in row}):
        group = [row for row in rows if row.get("category") == name]
        lines.append(f"- {name} · {counts(group)} · {sum(max(0, row['attempts'] - 1) for row in group)} attempt transitions")
    if snapshot["proposals"]:
        lines.append("Reusable observations are available for review with ctf-learn.")
    if practice:
        lines.extend(["## Post-event practice", *practice])
    return ("\n\n".join(lines) + "\n").encode("utf-8")


def redacted_body(rows):
    # All strings are from this template. Only counts cross the boundary.
    allowed = [row for row in rows if row.get("shareable")]
    return (
        "# Redacted event summary\n\nReview manually before sharing.\n\n"
        + (counts(allowed) if allowed else "No outcomes were included under the recorded sharing rules.")
        + "\n"
    ).encode("ascii")


def read_redacted(path, receipt_path):
    try:
        previous = read_bytes(path)
    except FileNotFoundError:
        return None
    try:
        recorded = read_record(receipt_path, 1)
    except FileNotFoundError:
        raise WorkspaceError("report_conflict", "An unmanaged redacted report already exists.") from None
    if hashlib.sha256(previous).hexdigest() not in recorded["digests"]:
        raise WorkspaceError("report_conflict", "The redacted report contains edits.")
    return previous


def save_redacted(path, receipt_path, body, previous):
    if body == previous:
        return
    if read_redacted(path, receipt_path) != previous:
        raise WorkspaceError("report_conflict", "The redacted report changed during finalization.")
    before_and_after = [body] if previous is None else [previous, body]
    # Persist both expected digests before the rename so interruption is retryable.
    write_record(receipt_path, {"schema_version": 1, "digests": [
        hashlib.sha256(content).hexdigest() for content in before_and_after
    ]})
    atomic_write(path, body)


def finish(root, *, draft=False, redacted=False, include_answers=False, restoring=False):
    load_event(root)
    with writer_lock(root / ".ctf", wait=False):
        event = load_event(root)
        if rule_status(current(event)["rules"]["private_reporting"]) != "allowed":
            raise WorkspaceError("action_denied", "Private reporting requires an explicit allowed rule.")
        path = root / "walkthrough.md"
        redacted_path = root / "walkthrough.redacted.md"
        previous = previous_report(path)
        redaction_receipt = root / ".ctf" / "redacted.json"
        previous_redacted = read_redacted(redacted_path, redaction_receipt) if redacted else None
        finish_path = root / ".ctf" / "finish.json"
        state = read_finish(root, event)
        if draft and state:
            raise WorkspaceError("event_finished", "The event already has a cutoff.")
        cache = None
        if not draft:
            cache = root / ".ctf" / "sections"
            ensure_directory(cache, create=True)
            sync_directory(cache.parent)
            if state is None:
                state = {"schema_version": 1, "event_id": event["event_id"], "cutoff": utc_now(), "snapshots": []}
                write_record(finish_path, state)
        prior = state["snapshots"][-1] if state and state["snapshots"] else None
        previous_revisions = prior["challenge_revisions"] if prior else {}
        rows, sections, readable, revisions, proposals, incomplete = collect(
            root, event, cache, include_answers, state,
        )
        cutoff = state["cutoff"] if state else None
        audit_notes = []
        try:
            folders = root / "challenges"
            ensure_directory(folders)
            if any(path.name not in revisions for path in folders.iterdir()):
                audit_notes.append("Unindexed material exists in the challenge directory.")
        except FileNotFoundError:
            pass
        except (WorkspaceError, OSError):
            audit_notes.append("Challenge directory could not be audited.")
        fingerprint = digest([event["revision"], revisions])
        degraded = any(previous_revisions.get(key) is not None and revision is None
                       for key, revision in revisions.items())
        if degraded:
            audit_notes.append("The previous snapshot remains authoritative until missing or older records are restored.")
        same = prior is not None and prior["input"] == fingerprint
        recorded_at = prior["recorded_at"] if same or degraded else utc_now()
        snapshot = {
            "revision": prior["revision"] if same or degraded else (len(state["snapshots"]) + 1 if state else None),
            "cutoff": cutoff, "recorded_at": recorded_at, "event_revision": event["revision"], "challenge_revisions": revisions,
            "input": fingerprint, "rows": rows, "proposals": proposals, "incomplete": incomplete or bool(audit_notes),
            "audit_notes": audit_notes,
            "score": score(event, readable, recorded_at),
        }
        if same and not restoring:
            snapshot["score"] = {**prior["score"], "local": dict(prior["score"]["local"])}
        local = snapshot["score"]["local"]
        if any(revision is None for revision in revisions.values()):
            local.update({"value": None, "complete": False})
        if any(row.get("restricted") for row in rows):
            local.update({"value": None, "complete": False, "known_earned": None,
                          "unknown_awards": [], "hint_charges": None})
        practice, practice_answers, practice_readable = practice_sections(root, event) if state else ([], [], True)
        body = assemble(event, snapshot, sections, practice)
        if state and (not same or restoring) and not degraded:
            # Keep a private copy of the initial output for each event snapshot.
            archive = root / ".ctf" / f"walkthrough.v{snapshot['revision']}.md"
            save_report(archive, assemble(event, snapshot, sections, []), previous_report(archive))
            if restoring:
                state["snapshots"].pop()
            state["snapshots"].append(snapshot)
            write_record(finish_path, state)
        save_report(path, body, previous)
        result = {"path": path.name, "challenge_count": len(rows), "cutoff": cutoff,
                  "snapshot_revision": snapshot["revision"], "incomplete": snapshot["incomplete"]}
        if redacted:
            safe = redacted_body(rows)
            known_answers = practice_answers + [
                candidate["value"] for _, record in readable for part in record["parts"] for candidate in part["candidates"]
            ]
            if not practice_readable or None in revisions.values():
                result["redaction_warning"] = "Some candidate records could not be checked. The redacted copy was left untouched."
            elif any(value.strip() and value.strip().encode() in safe for value in known_answers):
                result["redaction_warning"] = "A known candidate overlaps the redacted text. The redacted copy was left untouched."
            else:
                save_redacted(redacted_path, redaction_receipt, safe, previous_redacted)
                result["redacted_path"] = redacted_path.name
        if state and not restoring:
            try:
                sync_aggregates(event["event_id"], state["snapshots"][-1])
            except (WorkspaceError, OSError) as error:
                result["profile_sync"] = "pending"
                result["profile_warning"] = error.code if isinstance(error, WorkspaceError) else "io_error"
            else:
                result["profile_sync"] = "synced"
        return result
