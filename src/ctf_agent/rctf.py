"""Participant-facing OtterSec rCTF v2 API transport and strict projection."""

import re
from urllib.parse import urljoin, urlsplit

from .models import attachment_name, challenge_spec
from .providers import HTTPClient, origin
from .storage import WorkspaceError, parse_json

PROVIDER = "rctf"
API = "/api/v2/challs"
ID = re.compile(r"rctf:[!-~]{1,180}")
UNSUPPORTED_STATEMENT = "rCTF did not supply a supported statement."
CAPABILITIES = {
    "board": True,
    "detail": True,
    "detail_opens_challenge": False,
    "attachments": True,
    "authenticated_board": True,
    "pagination": False,
    "hidden_placeholders": False,
    "per_challenge_detail_endpoint": False,
}


def remote_id(entry):
    if isinstance(entry, dict):
        value = entry.get("id")
        if isinstance(value, str):
            key = f"rctf:{value}"
            if ID.fullmatch(key):
                return key
    raise WorkspaceError("platform_response", "rCTF returned an invalid challenge ID.")


def summary(entry):
    try:
        if not isinstance(entry, dict):
            raise ValueError
        points = entry.get("points")
        if points is not None and (type(points) is not int or points < 0):
            raise ValueError
        fields = challenge_spec({
            "id": "RCTF-001",
            "title": entry["name"],
            "category": entry.get("category") or None,
            "points": points,
        })
        return {key: fields[key] for key in ("title", "category", "points")}
    except (KeyError, ValueError, TypeError, WorkspaceError):
        raise WorkspaceError("platform_response", "rCTF returned invalid challenge metadata.") from None


class Client(HTTPClient):
    provider = PROVIDER
    label = "rCTF"
    capabilities = CAPABILITIES

    def _handle_http_error(self, exc):
        if exc.code in (401, 403):
            try:
                raw = exc.read(65536)
                payload = parse_json(raw, "platform_response")
                if isinstance(payload, dict) and payload.get("kind") == "badNotStarted":
                    raise WorkspaceError("event_not_started", "The rCTF event has not started yet.") from None
            except WorkspaceError as parsed_exc:
                if parsed_exc.code == "event_not_started":
                    raise
            except (OSError, ValueError):
                pass
            raise WorkspaceError(
                "platform_access",
                "rCTF denied access. Check event visibility, membership and the player token.",
            ) from None

    def _fetch_challenges(self):
        auth = (("Authorization", f"Bearer {self.token}"),) if self.token else ()
        raw = self.request_json_bytes(
            self.base + API,
            2 << 20,
            auth_headers=auth,
            on_http_error=self._handle_http_error,
        )
        data = parse_json(raw, "platform_response")
        if (not isinstance(data, dict) or data.get("kind") != "goodChallengesV2"
                or not isinstance(data.get("data"), list) or len(data["data"]) > 500):
            raise WorkspaceError("platform_response", "Invalid rCTF API response.")
        return data["data"]

    def board(self):
        entries = self._fetch_challenges()
        result = {}
        for entry in entries:
            key = remote_id(entry)
            if key in result or len(result) >= 500:
                raise WorkspaceError("platform_response", "Duplicate challenge ID or board size exceeds 500.")
            fields = summary(entry)
            if self.token:
                fields = {name: value.replace(self.token, "[omitted]") if isinstance(value, str) else value
                          for name, value in fields.items()}
            result[key] = fields
        return result

    def detail(self, key):
        entries = self._fetch_challenges()
        entry = None
        for item in entries:
            if remote_id(item) == key:
                entry = item
                break
        if entry is None:
            raise WorkspaceError("platform_access", "This rCTF challenge is unavailable.")

        fields = {}
        warnings = []
        statement = entry.get("description")
        if isinstance(statement, str) and len(statement) <= 8000 and "\x00" not in statement:
            if self.token:
                statement = statement.replace(self.token, "[omitted]")
            statement = re.sub(
                r"(?i)(?:https?://|/files/|/uploads/)[^\s<>\x22]+\?[^\s<>\x22]+",
                "[URL query omitted]",
                statement,
            )
            fields["statement"] = statement if statement.strip() else None
        else:
            warnings.append(UNSUPPORTED_STATEMENT)

        files = entry.get("files")
        references = {}
        file_warnings = 0
        if isinstance(files, list) and len(files) <= 100:
            for item in files:
                try:
                    if not isinstance(item, dict):
                        raise ValueError("malformed")
                    raw_name = item.get("name")
                    raw_url = item.get("url")
                    size = item.get("size")
                    if not isinstance(raw_name, str) or not isinstance(raw_url, str) or not raw_url:
                        raise ValueError("malformed")
                    if size is not None and (type(size) is not int or size < 0):
                        raise ValueError("malformed")
                    if any(ord(char) <= 32 for char in raw_url) or "\\" in raw_url:
                        raise ValueError("malformed")
                    target = urljoin(self.base + "/", raw_url)
                    parsed = urlsplit(target)
                    if (parsed.scheme != "https" or not parsed.hostname
                            or parsed.username is not None or parsed.password is not None
                            or parsed.fragment or not target.isascii()
                            or any(ord(char) <= 32 for char in target) or "\\" in target):
                        raise ValueError("malformed")
                    target_origin = origin(target)
                    if target_origin != origin(self.base) and target_origin not in self.storage_origins:
                        warnings.append(
                            "An rCTF attachment reference requires an approved --storage-origin or manual download."
                        )
                        file_warnings += 1
                        continue
                    name = attachment_name(raw_name)
                    if self.token and self.token in name:
                        raise ValueError("malformed")
                    if name in references and references[name] != target:
                        references[name] = None
                        warnings.append("Multiple rCTF files share a local name. Retrieve them manually.")
                        file_warnings += 1
                    else:
                        references[name] = target
                except (WorkspaceError, ValueError, TypeError, AttributeError):
                    warnings.append("An rCTF attachment reference requires a manual download.")
                    file_warnings += 1
            if not file_warnings or len(references) == len(files):
                fields["attachments"] = sorted(references)
        elif files is not None:
            warnings.append("rCTF returned an unsupported attachment list.")
        return fields, references, warnings
