# Multi-provider platform interface and local board imports

## Status

Accepted for v0.2.3 (provisional until release).

## Context

CTFolio v0.2.2 supported only CTFd with numeric challenge IDs (`ctfd:<n>`), a single competition per origin, and schema 3 linked event markers. Adding OtterSec rCTF v2 and offline local board snapshot imports for custom hosts requires:

- Separating provider transport, response parsing, and authentication policies from shared reconciliation and watch logic.
- Opaque remote challenge IDs and distinct `null` vs. `0` point values, without assuming one competition per origin.
- Backward compatibility for existing v0.2.2 schema 3 CTFd workspaces, transfer format 1, and JSON envelope schema 1.
- Strict projection discipline for rCTF v2, whose board endpoint already contains challenge descriptions, files, and per-user fields.

## Decisions

### 1. Provider interface and explicit capabilities

Move shared HTTPS validation, redirect refusal, bounded JSON/file transport, HTTP validator handling, and `DownloadError` / `RateLimited` exceptions into `src/ctf_agent/providers.py`. Each provider module (`ctfd.py`, `rctf.py`) owns its endpoint path, auth headers, response envelope validation, pagination, remote ID format, and attachment URL qualification, and declares an explicit `CAPABILITIES` mapping.

`sync.py` owns reconciliation, revision checks, locking, stale evidence propagation, selective sync, validator reuse, and foreground watch across providers. Unsupported provider capabilities fail or warn explicitly with `unsupported_capability`.

### 2. Opaque remote identity and event schema 4

Bind remote identity to `(provider, origin, competition, native_id)`. Native IDs are opaque strings (`ctfd:[1-9][0-9]{0,9}` for CTFd, `rctf:[!-~]{1,180}` for rCTF) and missing points remain `None` rather than defaulting to `0`.

- Standard CTFd events without `--competition` continue writing event schema 3 (`platform` keys `id`, `url`, `observed`, `unavailable`), keeping v0.2.2 CTFd workspaces compatible without forced migration.
- Non-CTFd providers (rCTF v2) and competition-scoped events write event schema 4 (`platform` keys `provider`, `id`, `url`, `origin`, `competition`, `observed`, `unavailable`). Upgrading schema 1, 2, or 3 to schema 4 saves `.ctf/event.v{1,2,3}.backup.json` atomically before replacing the marker. Older helpers reject schema 4 cleanly with `unsupported_schema`.
- Local XDG connection grants remain schema 1 with optional `provider`, `origin`, and `competition` fields verified on load. Existing v0.2.2 CTFd grants default to `provider="ctfd"`, `origin=origin_key(url)`, and `competition=None`.
- Disposable caches remain schema 2 at `.ctf/<provider>-cache.json` (`ctfd-cache.json`, `rctf-cache.json`) with provider-scoped locks (`<provider>-refresh.lock`, `<provider>-watch.lock`).
- Transfer format 1 remains unchanged and disconnected: `event_transfer.portable_marker` omits `platform`, `board_tracking`, `opened_details`, and `platform_id`.

### 3. rCTF v2 projection discipline

Target OtterSec rCTF v2 `GET /api/v2/challs` (`kind: "goodChallengesV2"`) with optional `Authorization: Bearer <token>` on same-origin API requests only. Because the response includes descriptions, file references, and per-user metadata:

- `board()` persists only `{title, category, points}` and discards every other field.
- `detail()` persists only sanitized `statement` (token scrubbed, URL query strings omitted) and qualified `files` (same origin or approved `--storage-origin`), discarding private/unrequested fields (`yourScore`, `yourPointDelta`, `instancer*`, `adminBotInputs`, etc.).
- Never infer a trusted destination from URLs embedded in organizer text or descriptions.
- Live upstream rCTF deployments are untested in this milestone; validation uses synthetic fixtures and docs/release notes state this explicitly.

### 4. Local JSON/CSV board snapshot workflow

Add `src/ctf_agent/board_import.py`, exposed via `ctf-agent board-import PATH` and `ctf-agent init --board-file PATH`, as the offline fallback for custom hosts. Untrusted JSON/CSV snapshots are read safely without following symlinks, validated through `models.py` and `updates.py`, require stable source IDs or reviewed `--map` associations, preview ambiguities and ignored extra columns, and support replay-safe repeat imports without clobbering unprovided fields or creating no-op revisions.

## Alternatives considered

- **Forcing existing CTFd workspaces to migrate to schema 4:** rejected to preserve seamless v0.2.2 rollback and compatibility for CTFd-only players.
- **Storing full rCTF v2 challenge objects in the cache or marker:** rejected to prevent leaking unrequested per-user or temporary fields into workspace state.
- **Defaulting missing point values to `0`:** rejected because unknown scoring is distinct from an explicit zero-point challenge.

## Consequences

New multi-provider and competition-scoped events require a v0.2.3+ reader (schema 4). Rollback uses a matching full workspace backup. Existing schema 3 CTFd workspaces, transfer format 1, and JSON envelope schema 1 remain compatible.
