"""Shared platform transport, URL validation, remote identity, and provider dispatch."""

import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from .models import challenge_patch
from .storage import WorkspaceError

SUPPORTED_PROVIDERS = ("ctfd", "rctf")
PROVIDER_LABELS = {"ctfd": "CTFd", "rctf": "rCTF"}
COMPETITION_ID = re.compile(r"[!-~]{1,128}")
UNSUPPORTED_STATEMENTS = (
    "CTFd did not supply a supported statement.",
    "rCTF did not supply a supported statement.",
)


def base_url(value, *, label="CTFd"):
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
        raise WorkspaceError("invalid_url", f"Supply the HTTPS base URL of the {label} event.") from None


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


def validate_competition(value):
    if value is None:
        return None
    if not isinstance(value, str) or not COMPETITION_ID.fullmatch(value):
        raise WorkspaceError("invalid_input", "Competition ID must be 1-128 printable ASCII characters without spaces.")
    return value


def _provider_module(provider):
    if provider == "ctfd":
        from . import ctfd
        return ctfd
    if provider == "rctf":
        from . import rctf
        return rctf
    raise WorkspaceError("unsupported_provider", f"Unsupported platform provider: {provider!r}.")


def platform_provider(event_or_platform):
    platform = event_or_platform.get("platform", event_or_platform) if isinstance(event_or_platform, dict) else {}
    return platform.get("provider", "ctfd")


def platform_origin(event_or_platform):
    platform = event_or_platform.get("platform", event_or_platform) if isinstance(event_or_platform, dict) else {}
    return platform.get("origin") or origin_key(platform["url"])


def platform_competition(event_or_platform):
    platform = event_or_platform.get("platform", event_or_platform) if isinstance(event_or_platform, dict) else {}
    return platform.get("competition")


def valid_remote_id(key, provider=None):
    if not isinstance(key, str):
        return False
    if provider is not None:
        if provider not in SUPPORTED_PROVIDERS:
            return False
        return _provider_module(provider).ID.fullmatch(key) is not None
    return any(_provider_module(name).ID.fullmatch(key) is not None for name in SUPPORTED_PROVIDERS)


def native_id(key, provider=None):
    if not isinstance(key, str) or ":" not in key:
        raise ValueError("Invalid remote challenge ID.")
    prefix, native = key.split(":", 1)
    if provider is not None and prefix != provider:
        raise ValueError("Remote challenge ID does not match provider.")
    if prefix not in SUPPORTED_PROVIDERS or not native:
        raise ValueError("Unknown remote challenge ID prefix.")
    return native


def remote_sort_key(key):
    if isinstance(key, str) and ":" in key:
        prefix, native = key.split(":", 1)
        if native.isdecimal():
            return (prefix, 0, int(native), native)
        return (prefix, 1, 0, native)
    return ("", 1, 0, str(key))


def needs_schema_4(platform):
    return platform.get("provider", "ctfd") != "ctfd" or platform.get("competition") is not None


def capabilities(provider):
    return dict(_provider_module(provider).CAPABILITIES)


def make_client(provider, url, token=None, storage_origins=()):
    # Access module attribute dynamically so tests can monkeypatch ctfd.Client / rctf.Client.
    return _provider_module(provider).Client(url, token, storage_origins)


def validate_platform(platform, state, *, schema_version=3):
    if not isinstance(platform, dict):
        raise ValueError
    if schema_version == 3:
        if (set(platform) != {"url", "id", "observed", "unavailable"}
                or base_url(platform["url"]) != platform["url"]
                or str(UUID(platform["id"])) != platform["id"]):
            raise ValueError
        provider = "ctfd"
    elif schema_version == 4:
        if set(platform) != {"provider", "url", "origin", "competition", "id", "observed", "unavailable"}:
            raise ValueError
        provider = platform["provider"]
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError
        if (base_url(platform["url"], label=PROVIDER_LABELS[provider]) != platform["url"]
                or platform["origin"] != origin_key(platform["url"])
                or str(UUID(platform["id"])) != platform["id"]):
            raise ValueError
        competition = platform["competition"]
        if competition is not None and (not isinstance(competition, str) or not COMPETITION_ID.fullmatch(competition)):
            raise ValueError
    else:
        raise ValueError

    known = {item.get("platform_id") for item in state["challenges"]}
    observed = platform["observed"]
    if not isinstance(observed, dict) or not set(observed) <= known:
        raise ValueError
    for key, values in observed.items():
        if (not valid_remote_id(key, provider) or not isinstance(values, dict)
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
    def __init__(self, retry_after, message="CTFd requested a slower refresh rate."):
        super().__init__("rate_limited", message)
        self.retry_after = retry_after


class DownloadError(WorkspaceError):
    def __init__(self, code, message, bytes_read=0):
        super().__init__(code, message)
        self.bytes_read = bytes_read


def _retry_after_seconds(headers):
    value = (headers or {}).get("Retry-After", "")
    try:
        delay = int(value) if value.isdecimal() and len(value) <= 10 else (
            parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        delay = 60
    return max(0, delay)


class HTTPClient:
    provider = ""
    label = "Platform"
    capabilities = {}

    def __init__(self, base, token=None, storage_origins=()):
        self.base = base_url(base, label=self.label)
        self.token = token
        self.storage_origins = storage_origins
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def download(self, url, limit, *, validator=None):
        label = self.label
        bytes_read = 0
        for _ in range(4):
            headers = {"Accept": "*/*"}
            try:
                hop_origin = origin_key(url)
                hop_path = urlsplit(url).path or "/"
            except ValueError:
                raise DownloadError("platform_file_unavailable", f"Invalid {label} file location.",
                                    bytes_read=bytes_read) from None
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
                            raise DownloadError("platform_unavailable", f"{label} returned an incomplete response.",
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
                            raise DownloadError("platform_unavailable", f"The {label} transfer timed out.",
                                                bytes_read=bytes_read)
                    if len(body) > limit:
                        raise DownloadError("platform_size", "The platform response exceeds the transfer limit.",
                                            bytes_read=bytes_read)
                    if declared is not None and int(declared) != len(body):
                        raise DownloadError("platform_unavailable", f"{label} returned an incomplete response.",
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
                            raise DownloadError("platform_response", f"{label} returned an unexpected 304 response.",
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
                        raise RateLimited(_retry_after_seconds(err_headers),
                                          f"{label} requested a slower refresh rate.") from None
                    if exc.code in (401, 403) or 300 <= exc.code < 400:
                        raise DownloadError("platform_access",
                                            f"{label} denied access. Check event visibility, membership and the player token.",
                                            bytes_read=bytes_read) from None
                    if exc.code == 404:
                        raise DownloadError("platform_file_unavailable", f"The {label} file is unavailable.",
                                            bytes_read=bytes_read) from None
                    raise DownloadError("platform_unavailable", f"The {label} request failed.",
                                        bytes_read=bytes_read) from None
            except (OSError, HTTPException, ValueError):
                raise DownloadError("platform_unavailable", f"Could not complete the {label} request.",
                                    bytes_read=bytes_read) from None
        raise DownloadError("platform_file_unavailable", "The file exceeded the redirect limit.", bytes_read=bytes_read)

    def request_json_bytes(self, url, limit, *, auth_headers=(), on_http_error=None):
        label = self.label
        for hop in range(4):
            headers = {"Accept": "application/json"}
            if hop == 0 and origin(url) == origin(self.base) and auth_headers:
                for key, value in auth_headers:
                    headers[key] = value
            try:
                with self.opener.open(Request(url, headers=headers), timeout=8) as response:
                    content_type = response.headers.get_content_type()
                    if content_type != "application/json":
                        raise WorkspaceError("platform_response", f"{label} returned a non-JSON response.")
                    deadline = time.monotonic() + 30
                    body = bytearray()
                    while len(body) <= limit:
                        chunk = response.read1(min(65536, limit + 1 - len(body)))
                        if not chunk:
                            break
                        body.extend(chunk)
                        if time.monotonic() > deadline:
                            raise WorkspaceError("platform_unavailable", f"The {label} transfer timed out.")
                    if len(body) > limit:
                        raise WorkspaceError("platform_size", "The platform response exceeds the transfer limit.")
                    declared = response.headers.get("Content-Length")
                    if declared and (not declared.isdecimal() or int(declared) != len(body)):
                        raise WorkspaceError("platform_unavailable", f"{label} returned an incomplete response.")
                    return bytes(body)
            except HTTPError as exc:
                with exc:
                    err_headers = exc.headers or {}
                    if exc.code == 429:
                        raise RateLimited(_retry_after_seconds(err_headers),
                                          f"{label} requested a slower refresh rate.") from None
                    if on_http_error is not None:
                        on_http_error(exc)
                    if exc.code in (401, 403) or 300 <= exc.code < 400:
                        raise WorkspaceError(
                            "platform_access",
                            f"{label} denied access. Check event visibility, membership and the player token.",
                        ) from None
                    raise WorkspaceError("platform_unavailable", f"The {label} request failed.") from None
            except (OSError, HTTPException, ValueError):
                raise WorkspaceError("platform_unavailable", f"Could not complete the {label} request.") from None
        raise WorkspaceError("platform_file_unavailable", "The file exceeded the redirect limit.")
