"""Build a deterministic private walkthrough without modifying edited reports."""

import hashlib
import string

from .challenges import outcome, read_challenge
from .events import load_event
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
    title = inline(event["import"]["name"])
    sections = [f"# {title} walkthrough", "Private event record", "## Challenges"]
    for challenge, record in records:
        challenge_id = challenge["id"]
        sections.append(f"- [{challenge_id}](#{challenge_id.lower()}) · {inline(challenge['title'])} · {outcome(record)}")
    for challenge, record in records:
        challenge_id = challenge["id"]
        sections.extend([
            f"## {challenge_id}",
            inline(challenge["title"]),
            f"Outcome **{outcome(record)}**",
            "### Statement",
            block(challenge["statement"]),
        ])
        if record["checkpoints"]:
            sections.append("### Checkpoints")
            for entry in record["checkpoints"]:
                sections.extend([f"{entry['id']} · {entry['attempt_id']}", block(entry["summary"])])
                if entry["sources"]:
                    sections.append(block("\n".join(entry["sources"])))
        submissions = record["parts"][0]["submissions"]
        if submissions:
            sections.append("### Recorded outcomes")
            sections.extend(
                f"- {entry['candidate_id']} · {entry['result']} ({entry['attempt_id']})"
                for entry in submissions
            )
    return ("\n\n".join(sections) + "\n").encode("utf-8")


def finish(root):
    load_event(root)
    with writer_lock(root / ".ctf"):
        event = load_event(root)
        if event["import"]["rules"]["private_reporting"] != "allowed":
            raise WorkspaceError("action_denied", "Private reporting requires an explicit allowed rule.")
        records = [
            (entry, read_challenge(root, event, entry["id"]))
            for entry in event["import"]["challenges"]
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
