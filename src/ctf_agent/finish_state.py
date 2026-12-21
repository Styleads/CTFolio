"""Event cutoff state shared by writers and finalization."""

from datetime import datetime

from .storage import WorkspaceError, read_record


def read_finish(root, event):
    try:
        state = read_record(root / ".ctf" / "finish.json", 1)
    except FileNotFoundError:
        return None
    try:
        if (state["event_id"] != event["event_id"] or not isinstance(state["snapshots"], list)
                or datetime.fromisoformat(state["cutoff"]).utcoffset() is None):
            raise ValueError
        for number, snapshot in enumerate(state["snapshots"], 1):
            if (snapshot["revision"] != number or snapshot["cutoff"] != state["cutoff"]
                    or type(snapshot["event_revision"]) is not int or snapshot["event_revision"] > event["revision"]
                    or not isinstance(snapshot["challenge_revisions"], dict)
                    or any(revision is not None and (type(revision) is not int or revision < 0)
                           for revision in snapshot["challenge_revisions"].values())
                    or not isinstance(snapshot["input"], str)
                    or datetime.fromisoformat(snapshot["recorded_at"]).utcoffset() is None
                    or not isinstance(snapshot["rows"], list) or not isinstance(snapshot["proposals"], list)
                    or not isinstance(snapshot["score"], dict)):
                raise ValueError
    except (KeyError, ValueError, TypeError):
        raise WorkspaceError("corrupt_data", "Invalid event finish state.") from None
    return state


def require_live(root, event, *, correction=False, practice=False):
    state = read_finish(root, event)
    if practice and not state:
        raise WorkspaceError("event_open", "Finish the event before starting a separate practice attempt.")
    if state and not (practice or correction):
        raise WorkspaceError("event_finished", "The event has a cutoff. Use practice for new work.")
    if state and correction and not state["snapshots"]:
        raise WorkspaceError("finish_pending", "Complete the initial snapshot before applying corrections.")
