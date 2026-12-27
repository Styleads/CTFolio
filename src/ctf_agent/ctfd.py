"""Participant-facing CTFd API transport and response projection."""

import re
from urllib.parse import unquote, urljoin, urlsplit

from . import providers
from .models import attachment_name, challenge_spec
from .providers import (
    DownloadError, HTTPClient, NoRedirect, RateLimited, base_url, clean_header, origin, origin_key,
)
from .storage import WorkspaceError, parse_json

PROVIDER = "ctfd"
ID = re.compile(r"ctfd:[1-9][0-9]{0,9}")
API = "/api/v1/challenges"
UNSUPPORTED_STATEMENT = "CTFd did not supply a supported statement."
CAPABILITIES = {
    "board": True,
    "detail": True,
    "detail_opens_challenge": True,
    "attachments": True,
    "authenticated_board": True,
    "pagination": True,
    "hidden_placeholders": True,
    "per_challenge_detail_endpoint": True,
}


def validate_platform(platform, state, *, schema_version=3):
    return providers.validate_platform(platform, state, schema_version=schema_version)


class Client(HTTPClient):
    provider = PROVIDER
    label = "CTFd"
    capabilities = CAPABILITIES

    def get(self, url, limit, *, attachment=False):
        if attachment:
            return self.download(url, limit)["content"]
        auth = ()
        if self.token:
            # CTFd 3.8 checks request.is_json before authenticating an API token.
            auth = (("Authorization", f"Token {self.token}"), ("Content-Type", "application/json"))
        return self.request_json_bytes(url, limit, auth_headers=auth)

    def response(self, url):
        raw = self.get(url, 2 << 20)
        data = parse_json(raw, "platform_response")
        if not isinstance(data, dict) or data.get("success") is not True or "data" not in data:
            raise WorkspaceError("platform_response", "Invalid CTFd API response.")
        return data

    def board(self):
        endpoint = self.base + API
        result = {}
        seen_urls = set()
        expected_pages = None
        url = endpoint
        for _ in range(20):
            if url in seen_urls:
                break
            seen_urls.add(url)
            envelope = self.response(url)
            page = envelope["data"]
            if not isinstance(page, list):
                break
            for entry in page:
                key = remote_id(entry)
                if key in result or len(result) >= 500:
                    raise WorkspaceError("platform_response", "Duplicate challenge ID or board size exceeds 500.")
                fields = None if entry.get("type") == "hidden" else summary(entry)
                if fields and self.token:
                    fields = {name: value.replace(self.token, "[omitted]") if isinstance(value, str) else value
                              for name, value in fields.items()}
                result[key] = fields
            meta = envelope.get("meta", {})
            if not isinstance(meta, dict):
                break
            pagination = meta.get("pagination", {})
            if not isinstance(pagination, dict):
                break
            if not pagination:
                if expected_pages is not None:
                    break
                return result
            current, pages = pagination.get("page"), pagination.get("pages")
            if type(current) is not int or type(pages) is not int or current != len(seen_urls) or not current <= pages <= 20:
                break
            if expected_pages is not None and pages != expected_pages:
                break
            expected_pages = pages
            if current == pages:
                return result
            url = f"{endpoint}?page={current + 1}"
        raise WorkspaceError("platform_response", "CTFd returned an incomplete or unsupported paginated board.")

    def detail(self, key):
        entry = self.response(self.base + API + "/" + key.split(":")[1])["data"]
        if remote_id(entry) != key or entry.get("type") == "hidden":
            raise WorkspaceError("platform_access", "This CTFd challenge is unavailable.")
        statement = entry.get("description")
        fields = {}
        warnings = []
        if isinstance(statement, str) and len(statement) <= 8000 and "\x00" not in statement:
            if self.token:
                statement = statement.replace(self.token, "[omitted]")
            # Signed locations are temporary credentials, including when pasted into descriptions.
            statement = re.sub(r"(?i)(?:https?://|/files/)[^\s<>\x22]+\?[^\s<>\x22]+", "[URL query omitted]", statement)
            fields["statement"] = statement if statement.strip() else None
        else:
            warnings.append(UNSUPPORTED_STATEMENT)
        files = entry.get("files")
        references = {}
        if isinstance(files, list) and len(files) <= 100:
            for reference in files:
                try:
                    target = urljoin(self.base + "/", reference)
                    path = urlsplit(target).path
                    prefix = urlsplit(self.base).path + "/files/"
                    parsed = urlsplit(target)
                    if (origin(target) != origin(self.base) or not path.startswith(prefix)
                            or parsed.username is not None or parsed.password is not None or parsed.fragment
                            or any(part in ("", ".", "..") or "/" in part or "\\" in part
                                   for part in map(unquote, path[len(prefix):].split("/")))):
                        raise ValueError
                    name = attachment_name(unquote(path.rsplit("/", 1)[1]))
                    if self.token and self.token in name:
                        raise ValueError
                    if name in references and references[name] != target:
                        references[name] = None
                        warnings.append("Multiple CTFd files share a local name. Retrieve them manually.")
                    else:
                        references[name] = target
                except (WorkspaceError, ValueError, TypeError, AttributeError):
                    warnings.append("A CTFd attachment reference requires a manual download.")
            if not warnings or len(references) == len(files):
                fields["attachments"] = sorted(references)
        elif files is not None:
            warnings.append("CTFd returned an unsupported attachment list.")
        return fields, references, warnings


def remote_id(entry):
    if isinstance(entry, dict):
        value = entry.get("id")
        if type(value) is int and 0 < value <= 9_999_999_999:
            return f"ctfd:{value}"
    raise WorkspaceError("platform_response", "CTFd returned an invalid challenge ID.")


def summary(entry):
    try:
        points = entry.get("value")
        fields = challenge_spec({"id": "CTFD-001", "title": entry["name"],
                                 "category": entry.get("category") or None, "points": points})
        return {key: fields[key] for key in ("title", "category", "points")}
    except (KeyError, ValueError, WorkspaceError):
        raise WorkspaceError("platform_response", "CTFd returned invalid challenge metadata.") from None
