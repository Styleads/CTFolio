"""Participant-facing CTFd API transport and response projection."""

import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .models import attachment_name, challenge_patch, challenge_spec
from .storage import WorkspaceError, parse_json

ID = re.compile(r"ctfd:[1-9][0-9]{0,9}")
API = "/api/v1/challenges"


def base_url(value):
    try:
        parts = urlsplit(value)
        path = parts.path.rstrip("/")
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment or not value.isascii()
                or not re.fullmatch(r"(?:/[A-Za-z0-9_.~-]+)*", path)
                or any(part in (".", "..") for part in path.split("/"))
                or any(ord(char) <= 32 for char in value) or "\\" in value):
            raise ValueError
        port = parts.port
        host = parts.hostname
        authority = f"[{host}]" if ":" in host else host
        return f"https://{authority}{f':{port}' if port not in (443, None) else ''}{path}"
    except (ValueError, TypeError, AttributeError):
        raise WorkspaceError("invalid_url", "Supply the HTTPS base URL of the CTFd event.") from None


def origin(value):
    parsed = urlsplit(value)
    return parsed.scheme, parsed.hostname, parsed.port or 443


def origin_key(value):
    scheme, host, port = origin(value)
    if scheme != "https" or not host:
        raise ValueError
    authority = f"[{host}]" if ":" in host else host
    return f"https://{authority}{f':{port}' if port != 443 else ''}"


def clean_header(value, limit, token=None):
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit or any(ord(char) < 32 or ord(char) >= 127 for char in cleaned):
        return None
    if token and token in cleaned:
        return None
    return cleaned


def validate_platform(platform, state):
    from uuid import UUID

    if (set(platform) != {"url", "id", "observed", "unavailable"}
            or base_url(platform["url"]) != platform["url"]
            or str(UUID(platform["id"])) != platform["id"]):
        raise ValueError
    known = {item.get("platform_id") for item in state["challenges"]}
    observed = platform["observed"]
    if not isinstance(observed, dict) or not set(observed) <= known:
        raise ValueError
    for key, values in observed.items():
        if (not ID.fullmatch(key) or not isinstance(values, dict)
                or not values.keys() <= {"title", "category", "points", "statement", "attachments"}):
            raise ValueError
        challenge_patch(values)
    unavailable = platform["unavailable"]
    if not isinstance(unavailable, list) or not set(unavailable) <= observed.keys():
        raise ValueError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class RateLimited(WorkspaceError):
    def __init__(self, retry_after):
        super().__init__("rate_limited", "CTFd requested a slower refresh rate.")
        self.retry_after = retry_after


class DownloadError(WorkspaceError):
    def __init__(self, code, message, bytes_read=0):
        super().__init__(code, message)
        self.bytes_read = bytes_read


UNSUPPORTED_STATEMENT = "CTFd did not supply a supported statement."


class Client:
    def __init__(self, base, token=None, storage_origins=()):
        self.base = base_url(base)
        self.token = token
        self.storage_origins = storage_origins
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def download(self, url, limit, *, validator=None):
        bytes_read = 0
        for hop in range(4):
            headers = {"Accept": "*/*"}
            try:
                hop_origin = origin_key(url)
                hop_path = urlsplit(url).path or "/"
            except ValueError:
                raise DownloadError("platform_file_unavailable", "Invalid CTFd file location.", bytes_read=bytes_read) from None
            conditional = False
            if (isinstance(validator, dict) and validator.get("origin") == hop_origin
                    and validator.get("path") == hop_path):
                etag = clean_header(validator.get("etag"), 256, self.token)
                last_modified = clean_header(validator.get("last_modified"), 128, self.token)
                if etag:
                    headers["If-None-Match"] = etag
                    conditional = True
                if last_modified:
                    headers["If-Modified-Since"] = last_modified
                    conditional = True
            try:
                with self.opener.open(Request(url, headers=headers), timeout=8) as response:
                    content_type = response.headers.get_content_type()
                    if content_type in ("text/html", "application/xhtml+xml"):
                        raise DownloadError("platform_file_unavailable", "Retrieve this file in the event browser.",
                                            bytes_read=bytes_read)
                    declared = response.headers.get("Content-Length")
                    if declared is not None:
                        declared = declared.strip()
                        if not declared.isdecimal():
                            raise DownloadError("platform_unavailable", "CTFd returned an incomplete response.",
                                                bytes_read=bytes_read)
                        if int(declared) > limit:
                            raise DownloadError("platform_size", "The platform response exceeds the transfer limit.",
                                                bytes_read=bytes_read)
                    deadline = time.monotonic() + 30
                    body = bytearray()
                    while len(body) <= limit:
                        chunk = response.read1(min(65536, limit + 1 - len(body)))
                        if not chunk:
                            break
                        bytes_read += len(chunk)
                        body.extend(chunk)
                        if time.monotonic() > deadline:
                            raise DownloadError("platform_unavailable", "The CTFd transfer timed out.",
                                                bytes_read=bytes_read)
                    if len(body) > limit:
                        raise DownloadError("platform_size", "The platform response exceeds the transfer limit.",
                                            bytes_read=bytes_read)
                    if declared is not None and int(declared) != len(body):
                        raise DownloadError("platform_unavailable", "CTFd returned an incomplete response.",
                                            bytes_read=bytes_read)
                    etag = clean_header(response.headers.get("ETag"), 256, self.token)
                    last_modified = clean_header(response.headers.get("Last-Modified"), 128, self.token)
                    meta = ({"origin": hop_origin, "path": hop_path, "etag": etag, "last_modified": last_modified}
                            if etag or last_modified else None)
                    return {"status": "downloaded", "content": bytes(body), "bytes_read": bytes_read,
                            "validator": meta}
            except HTTPError as exc:
                with exc:
                    err_headers = exc.headers or {}
                    if exc.code == 304:
                        if not conditional:
                            raise DownloadError("platform_response", "CTFd returned an unexpected 304 response.",
                                                bytes_read=bytes_read) from None
                        etag = clean_header(err_headers.get("ETag"), 256, self.token) or clean_header(
                            validator.get("etag"), 256, self.token)
                        last_modified = clean_header(err_headers.get("Last-Modified"), 128, self.token) or clean_header(
                            validator.get("last_modified"), 128, self.token)
                        meta = ({"origin": hop_origin, "path": hop_path, "etag": etag, "last_modified": last_modified}
                                if etag or last_modified else None)
                        return {"status": "not_modified", "bytes_read": bytes_read, "validator": meta}
                    if exc.code in (301, 302, 303, 307, 308):
                        try:
                            target = urljoin(url, err_headers.get("Location", ""))
                            parsed = urlsplit(target)
                            allowed = (parsed.username is None and parsed.password is None
                                       and origin(target) in self.storage_origins)
                        except ValueError:
                            allowed = False
                        if allowed:
                            url = target
                            continue
                        raise DownloadError("platform_file_unavailable",
                                            "Download redirected to an unapproved storage origin.",
                                            bytes_read=bytes_read) from None
                    if exc.code == 429:
                        from datetime import UTC, datetime
                        from email.utils import parsedate_to_datetime

                        value = err_headers.get("Retry-After", "")
                        try:
                            delay = int(value) if value.isdecimal() and len(value) <= 10 else (
                                parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
                        except (ValueError, TypeError, OverflowError):
                            delay = 60
                        raise RateLimited(max(0, delay)) from None
                    if exc.code in (401, 403) or 300 <= exc.code < 400:
                        raise DownloadError("platform_access",
                                            "CTFd denied access. Check event visibility, membership and the player token.",
                                            bytes_read=bytes_read) from None
                    if exc.code == 404:
                        raise DownloadError("platform_file_unavailable", "The CTFd file is unavailable.",
                                            bytes_read=bytes_read) from None
                    raise DownloadError("platform_unavailable", "The CTFd request failed.",
                                        bytes_read=bytes_read) from None
            except (OSError, HTTPException, ValueError):
                raise DownloadError("platform_unavailable", "Could not complete the CTFd request.",
                                    bytes_read=bytes_read) from None
        raise DownloadError("platform_file_unavailable", "The file exceeded the redirect limit.", bytes_read=bytes_read)

    def get(self, url, limit, *, attachment=False):
        if attachment:
            return self.download(url, limit)["content"]
        for hop in range(4):
            headers = {"Accept": "application/json"}
            if hop == 0 and origin(url) == origin(self.base) and self.token:
                headers["Authorization"] = f"Token {self.token}"
                # CTFd 3.8 checks request.is_json before authenticating an API token.
                headers["Content-Type"] = "application/json"
            try:
                with self.opener.open(Request(url, headers=headers), timeout=8) as response:
                    content_type = response.headers.get_content_type()
                    if content_type != "application/json":
                        raise WorkspaceError("platform_response", "CTFd returned a non-JSON response.")
                    deadline = time.monotonic() + 30
                    body = bytearray()
                    while len(body) <= limit:
                        chunk = response.read1(min(65536, limit + 1 - len(body)))
                        if not chunk:
                            break
                        body.extend(chunk)
                        if time.monotonic() > deadline:
                            raise WorkspaceError("platform_unavailable", "The CTFd transfer timed out.")
                    if len(body) > limit:
                        raise WorkspaceError("platform_size", "The platform response exceeds the transfer limit.")
                    declared = response.headers.get("Content-Length")
                    if declared and (not declared.isdecimal() or int(declared) != len(body)):
                        raise WorkspaceError("platform_unavailable", "CTFd returned an incomplete response.")
                    return bytes(body)
            except HTTPError as exc:
                with exc:
                    if exc.code == 429:
                        from datetime import UTC, datetime
                        from email.utils import parsedate_to_datetime

                        value = exc.headers.get("Retry-After", "")
                        try:
                            delay = int(value) if value.isdecimal() and len(value) <= 10 else (
                                parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
                        except (ValueError, TypeError, OverflowError):
                            delay = 60
                        raise RateLimited(max(0, delay)) from None
                    if exc.code in (401, 403) or 300 <= exc.code < 400:
                        raise WorkspaceError("platform_access", "CTFd denied access. Check event visibility, membership and the player token.") from None
                    raise WorkspaceError("platform_unavailable", "The CTFd request failed.") from None
            except (OSError, HTTPException, ValueError):
                raise WorkspaceError("platform_unavailable", "Could not complete the CTFd request.") from None
        raise WorkspaceError("platform_file_unavailable", "The file exceeded the redirect limit.")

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
        fields = challenge_spec({"id": "CTFD-001", "title": entry["name"],
                                 "category": entry.get("category") or None, "points": entry["value"]})
        if fields["points"] is None:
            raise ValueError
        return {key: fields[key] for key in ("title", "category", "points")}
    except (KeyError, ValueError, WorkspaceError):
        raise WorkspaceError("platform_response", "CTFd returned invalid challenge metadata.") from None
