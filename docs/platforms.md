# Multi-provider platforms and local board imports

CTFolio supports optional read-only integrations with **CTFd** and **OtterSec rCTF v2**, plus an offline **local JSON/CSV board snapshot** workflow for custom hosts.

> **Compatibility notice:** OtterSec rCTF v2 support is validated against **synthetic fixtures only**. Live upstream rCTF instances remain untested until verified by contributors or users. Treat rCTF support as experimental.

## Choose a provider

Specify the provider explicitly when initializing or connecting a workspace:

```sh
# CTFd (existing shorthand remains supported)
ctf-agent init --ctfd https://ctf.example.org < proposal.json

# Explicit provider choice
ctf-agent init --provider ctfd --url https://ctf.example.org < proposal.json
ctf-agent init --provider rctf --url https://rctf.example.org < proposal.json

# Scope a workspace to a specific competition ID on a shared origin
ctf-agent init --provider rctf --url https://rctf.example.org --competition summer-2026 < proposal.json

# Connect an existing manual workspace
ctf-agent sync --connect https://rctf.example.org --provider rctf --apply
```

Add `--token-file /absolute/path/to/token` for authenticated boards (owner-only `0600` regular file outside the workspace), `--no-files` to disable automatic downloads, and repeatable `--storage-origin https://storage.example.org` only for organizer-approved attachment storage hosts.

CTFolio never infers a trusted destination or attachment host from URLs embedded in organizer text or challenge descriptions.

## Remote identity and capabilities

Each linked workspace binds remote identity to `(provider, origin, competition, native_id)`. Native IDs are treated as opaque strings (for example `ctfd:42` or `rctf:baby-rev`). Missing point values remain `unknown` (`null`) rather than defaulting to `0`.

`ctf-agent sync --status --json` reports the active `provider`, `origin`, `competition`, and declared `capabilities`. Unsupported operations fail or warn explicitly with `unsupported_capability`.

| Capability | CTFd (`/api/v1/challenges`) | OtterSec rCTF v2 (`/api/v2/challs`) |
| --- | --- | --- |
| Auth header (same-origin API only) | `Authorization: Token <token>` (+ `Content-Type: application/json`) | `Authorization: Bearer <token>` |
| Pagination | Yes (up to 20 pages / 500 tasks) | No (single list, up to 500 tasks) |
| Hidden placeholders | Yes (`type: "hidden"`) | No (absent tasks mark unavailable) |
| Detail request may mark opened | Yes (CTFd 3.8.9) | No (board already carries details) |
| Attachments | Same-origin `/files/` + approved redirect origins | Same-origin or approved `--storage-origin` HTTPS URLs |

## rCTF v2 projection discipline

Because rCTF v2's `GET /api/v2/challs` response can include descriptions, file references, and per-user metadata:

- **Board refreshes** (`sync`, `watch`, `status`, `triage`) persist only `{title, category, points}` and discard all other fields.
- **Detail fetches** (`sync ID --apply`, `sync --category ... --apply`, `sync --full --apply`) persist only the sanitized `statement` (token scrubbed, URL query strings omitted) and qualified `files`, discarding unrequested/private fields (`yourScore`, `yourPointDelta`, `author`, `instancer*`, `adminBotInputs`, etc.).
- **Attachments** reuse the shared 64 MiB per-file / 256 MiB batch budgets, HTTP validators (`ETag` / `Last-Modified`), ephemeral signed-URL handling, and exact failed-stream budget accounting.
- **Pre-start boards:** an HTTP 401/403 JSON response with `kind: "badNotStarted"` maps to `event_not_started`.

## Local JSON and CSV board snapshots

For custom hosts without a supported API, save a reviewed snapshot and import it offline.

### Initialize from a snapshot

Rows passed to `init --board-file` must include stable source IDs (`id`, `source_id`, or `platform_id`):

```sh
ctf-agent init --board-file ./board.json < proposal.json
ctf-agent init --board-file ./board.csv < proposal.json
```

### Preview and import updates

```sh
# Preview additions, field changes, ambiguities, and ignored columns
ctf-agent board-import ./board.csv --json

# Resolve ambiguous rows explicitly
ctf-agent board-import ./board.csv --map row:2=FORENSICS-001 --map custom-9=NEW --apply
```

Supported columns/keys: `id`/`source_id`/`platform_id`, `challenge_id`, `title`/`name` (required), `category`, `points`/`value`, `statement`/`description`, `attachments`/`files` (`;`-separated in CSV), `flag_format`, and `aliases` (`;`-separated in CSV). Unrecognized columns are ignored, disclosed in warnings, and discarded without being persisted. Empty CSV cells leave existing fields unchanged, and missing points remain `null`.

- Snapshots are bounded to 2 MiB and 500 rows; symlinks and nonregular files are rejected.
- Unchanged repeat imports create no new revision.
- Renames preserve previous titles as aliases, and statement/attachment/flag-format changes mark affected work stale.

## Storage schemas, compatibility, and rollback

- Standard CTFd workspaces without `--competition` keep writing **event schema 3** (`ctfd-cache.json`, `ctfd-refresh.lock`, `ctfd-watch.lock`), preserving compatibility with v0.2.2.
- Non-CTFd providers (rCTF v2) and competition-scoped events write **event schema 4**, storing `provider`, `origin`, and `competition` alongside remote state and using `<provider>-cache.json` and `<provider>-refresh.lock` / `<provider>-watch.lock`.
- Upgrading schema 1, 2, or 3 to schema 4 saves a private `.ctf/event.v{1,2,3}.backup.json` copy before replacing the marker.
- Transfer format 1 and JSON envelope schema 1 remain unchanged and disconnected (remote URLs, credentials, provider metadata, and remote IDs are omitted from transfers).
- **Rollback:** Back up the complete workspace before upgrading or linking. Older helpers reject schema 4 with `unsupported_schema`. Restore a matching full workspace backup to roll back.

See [ADR 0010](decisions/0010-multi-provider-and-local-board-imports.md) for the full design rationale and the [CTFd guide](ctfd.md) for CTFd-specific details.
