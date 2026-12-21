"""Build a deterministic private walkthrough without modifying edited reports."""

import hashlib
import string

from .challenges import effective_submissions, outcome, read_challenge
from .events import current, load_event, rules_for, work_revision
from .models import rule_status
from .storage import WorkspaceError, atomic_write, read_bytes, writer_lock

HEADER = b"<!-- CTfolio generated sha256="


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
    # Indented code treats organizer and checkpoint text as literal Markdown.
    return "\n".join(f"    {line}" for line in printable(value, multiline=True).split("\n"))


def render(event, records):
    title = inline(current(event)["name"])
    sections = [f"# {title} walkthrough", "Private event record", "## Challenges"]
    for challenge, record in records:
        challenge_id = challenge["id"]
        allowed = rules_for(event, challenge).get("private_reporting") == "allowed"
        detail = f"{inline(challenge['title'])} · {outcome(record)}" if allowed else "Private reporting restricted"
        sections.append(f"- [{challenge_id}](#{challenge_id.lower()}) · {detail}")
    for challenge, record in records:
        challenge_id = challenge["id"]
        if rules_for(event, challenge).get("private_reporting") != "allowed":
            sections.extend([f"## {challenge_id}", "Private reporting is restricted for this challenge."])
            continue
        sections.extend([
            f"## {challenge_id}",
            inline(challenge["title"]),
            f"Outcome **{outcome(record)}**",
            "### Statement",
            block(challenge["statement"] or "No statement was supplied."),
        ])
        if record["checkpoints"]:
            sections.append("### Checkpoints")
            for entry in record["checkpoints"]:
                stale = " · STALE" if entry.get("work_revision", 1) != work_revision(event, challenge_id) else ""
                sections.extend([f"{entry['id']} · {entry['attempt_id']}{stale}", block(entry["summary"])])
                if entry["sources"]:
                    sections.append(block("\n".join(entry["sources"])))
        results = [(part["id"], entry) for part in record["parts"] for entry in effective_submissions(part)]
        if results:
            sections.append("### Recorded outcomes")
            for part_id, entry in results:
                part_label = f"{part_id} · " if len(record["parts"]) > 1 or part_id != "P1" else ""
                candidate = entry["candidate_id"] or "Answer undisclosed"
                who = entry["attempt_id"] or entry.get("contribution", "UNKNOWN")
                sections.append(f"- {part_label}{candidate} · {entry['result']} ({who})")
    return ("\n\n".join(sections) + "\n").encode("utf-8")


def finish(root):
    load_event(root)
    with writer_lock(root / ".ctf"):
        event = load_event(root)
        if rule_status(current(event)["rules"]["private_reporting"]) != "allowed":
            raise WorkspaceError("action_denied", "Private reporting requires an explicit allowed rule.")
        records = [
            (entry, read_challenge(root, event, entry["id"]))
            for entry in current(event)["challenges"]
        ]
        body = render(event, records)
        rendered = HEADER + hashlib.sha256(body).hexdigest().encode("ascii") + b" -->\n\n" + body
        path = root / "walkthrough.md"
        try:
            previous = read_bytes(path)
        except FileNotFoundError:
            previous = None
        if previous is not None and previous != rendered:
            header, separator, original_body = previous.partition(b"\n\n")
            expected_header = HEADER + hashlib.sha256(original_body).hexdigest().encode("ascii") + b" -->"
            if not separator or header != expected_header:
                raise WorkspaceError("report_conflict", "walkthrough.md contains edits. Save it elsewhere before rebuilding.")
        if previous != rendered:
            atomic_write(path, rendered)
        return {"path": "walkthrough.md", "challenge_count": len(records)}
