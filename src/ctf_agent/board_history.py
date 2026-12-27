"""Private board observations and per-profile acknowledgments."""

from . import events, providers, updates
from .models import challenge_patch
from .paths import profile_roots
from .storage import WorkspaceError, ensure_directory, read_record, write_record, writer_lock


def validate(tracking, *, provider=None):
    if tracking.get("schema_version") != 1:
        raise WorkspaceError("unsupported_schema", "Use a compatible CTFolio version for board history.")
    for key, row in tracking["snapshot"].items():
        if not providers.valid_remote_id(key, provider=provider) or type(row["visible"]) is not bool:
            raise ValueError
        fields = {name: row[name] for name in ("title", "points") if name in row}
        if (fields or row["visible"]) and len(fields) != 2:
            raise ValueError
        if fields:
            challenge_patch(fields)


def validate_changes(rows, ids, *, provider=None):
    if not isinstance(rows, list):
        raise ValueError
    for row in rows:
        if (row["kind"] not in ("new", "unlocked", "returned", "unavailable", "renamed", "points")
                or not providers.valid_remote_id(row["platform_id"], provider=provider)
                or (row["id"] != row["platform_id"] and row["id"] not in ids)):
            raise ValueError
        challenge_patch({"title": row["title"], "points": row["points"]})
        if row["previous_title"] is not None:
            challenge_patch({"title": row["previous_title"], "points": row["previous_points"]})


def observe(original, event, board, changes, *, baseline=False, partial=False):
    platform = original.get("platform", {})
    absent = set(platform.get("unavailable", ()))
    previous = original.get("board_tracking", {}).get("snapshot")
    if previous is None:
        previous = {key: {"title": row["title"], "points": row["points"], "visible": key not in absent}
                    for key, row in platform.get("observed", {}).items()
                    if "title" in row and "points" in row}
    snapshot = dict(previous)
    identities = {row.get("platform_id"): row["id"] for row in events.current(event)["challenges"]}
    identities.update({row["challenge"]["platform_id"]: row["challenge"]["id"]
                       for row in changes if row["kind"] == "add_challenge"})
    transitions = []
    # An empty board after discovery has ambiguous visibility on CTFd.
    keys = board.keys() if partial or not board else board.keys() | previous.keys()
    for key in sorted(keys, key=providers.remote_sort_key):
        old = previous.get(key, {})
        row = board.get(key)
        new = ({"title": row["title"], "points": row["points"], "visible": True} if row is not None
               else {**old, "visible": False})
        snapshot[key] = new
        kinds = []
        if new["visible"]:
            if not old.get("visible"):
                kinds.append("new" if not old else "returned" if "title" in old else "unlocked")
            if "title" in old:
                if old["title"] != new["title"]:
                    kinds.append("renamed")
                if old["points"] != new["points"]:
                    kinds.append("points")
        elif old.get("visible"):
            kinds.append("unavailable")
        for kind in kinds:
            transitions.append({"kind": kind, "id": identities.get(key, key), "platform_id": key,
                                "title": new.get("title"), "points": new.get("points"),
                                "previous_title": old.get("title"), "previous_points": old.get("points")})
    if snapshot != previous or "board_tracking" in original:
        event["board_tracking"] = {"schema_version": 1, "snapshot": snapshot}
    return [] if baseline else transitions


def cursor_path(root, event):
    # The canonical workspace path keeps acknowledgments separate in restored copies.
    identity = updates.digest([str(root), event["event_id"]])
    return profile_roots()["state"] / "board-cursors" / (identity + ".json")


def cursor(path, *, writing=False):
    try:
        ensure_directory(path.parent.parent)
        ensure_directory(path.parent)
        value = read_record(path, 1)["token"]
        if not isinstance(value, str):
            raise ValueError
        return value
    except FileNotFoundError:
        return None
    except WorkspaceError as exc:
        if writing and exc.code == "unsupported_schema":
            raise
        return None
    except (OSError, KeyError, ValueError):
        # A damaged cursor favors showing earlier changes again.
        return None


def batches(event):
    return [(entry["request_id"], entry["revision"], entry["response"]["board_changes"])
            for entry in event.get("updates", ()) if entry["response"].get("board_changes")]


def unread(root, event):
    acknowledged = cursor(cursor_path(root, event))
    history = batches(event)
    boundary = next((rev for token, rev, _ in history if acknowledged == token), 0)
    pending = [(token, rev, rows) for token, rev, rows in history if rev > boundary]
    return {"changes": [{**row, "revision": rev} for _, rev, rows in pending for row in rows],
            "ack_token": pending[-1][0] if pending else None}


def acknowledge(root, event, token):
    path = cursor_path(root, event)
    revisions = {key: rev for key, rev, _ in batches(event)}
    if token not in revisions:
        raise WorkspaceError("invalid_acknowledgment", "Use a token displayed by sync --changes for this event.")
    path.parent.parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ensure_directory(path.parent.parent, create=True)
    ensure_directory(path.parent, create=True)
    with writer_lock(path.parent):
        if revisions.get(cursor(path, writing=True), 0) < revisions[token]:
            write_record(path, {"schema_version": 1, "token": token})
    return {"acknowledged_through": revisions[token]}
