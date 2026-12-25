# Selective synchronization and HTTP validator cache

## Status

Accepted for v0.2.2.

## Context

In v0.2.0 and v0.2.1, `ctf-agent sync` could only refresh a single challenge or `--full`, and previewing a single challenge still called CTFd's detail endpoint (which CTFd 3.8.9 can record as opened). Attachment downloads also re-fetched unchanged files when signed query parameters changed, and failed or truncated streams deducted a conservative full-limit estimate from the batch budget.

## Decision

1. **Zero-open local previews.** Selective previews (`sync ID`, `sync ID1 ID2`, `sync --category`, `sync --incomplete`) read local workspace and cache state without calling `client.detail()`. `--full` preview projects the live board in memory so newly discovered challenges appear accurately without opening them or modifying `event.json`.
2. **Disposable cache schema 2 extensions.** Store sanitized HTTP validators (`origin`, `path`, `sha256`, `size`, `etag`, `last_modified`) and `pending_batch` (incomplete/unreached `ctfd:<n>` IDs) as strictly validated optional fields inside `ctfd-cache.json` schema 2. Query strings, fragments, credentials, and signed URLs are never persisted. Future cache schemas (`>= 3`) remain untouched and fail closed with `unsupported_schema`.
3. **Local digest verification before reuse.** Before sending conditional headers (`If-None-Match` / `If-Modified-Since`) or reusing bytes on `304 Not Modified`, verify `.ctf/attachments/<sha256>` size and SHA-256. Missing originals bypass `304` to recover; corrupted originals fail closed without overwriting evidence. When a server supplies no validators, verification requires a download and the preview/result discloses it.
4. **Exact failed-stream budget accounting.** `ctfd.DownloadError` records exact `bytes_read` on failed, timed-out, truncated, or oversized transfers so the shared 256 MiB batch budget reflects actual bytes consumed, while zero remaining budget still allows 0-byte `304` validation of cached files.

## Consequences

Event marker schema 3, challenge schema 2/3, transfer format 1, and JSON envelope 1 remain backward-compatible, allowing clean rollback without workspace migration. Because validators and `pending_batch` live in the disposable cache, clearing the cache simply causes files to re-verify by download without risking event history or stored originals.

## Alternatives considered

- **Bumping `ctfd-cache.json` to schema 3:** rejected to avoid breaking cache compatibility with v0.2.1 rollbacks.
- **Calling `client.detail()` during previews:** rejected because CTFd 3.8.9 records detail reads as challenge opens.
- **Storing full signed URLs for validator matching:** rejected because signed query parameters are ephemeral credentials and must not be persisted.
