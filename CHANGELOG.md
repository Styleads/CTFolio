# Changelog

## Unreleased

## 0.2.3 - 2026-12-27

- Extract a shared multi-provider platform interface (`providers.py`) with explicit provider capability reporting, opaque remote IDs, distinct `null` vs. `0` point values, and `--competition` scoping.
- Add an experimental **OtterSec rCTF v2** adapter (`--provider rctf --url URL`, `sync --connect URL --provider rctf`) targeting `GET /api/v2/challs` with optional `Bearer` token files, bounded attachment downloads, HTTP validator reuse, and strict projection discipline (discarding unrequested per-user fields on board refreshes and details). **Live upstream rCTF v2 and live CTFd 3.8.9 validator rehearsals remain untested**; validation uses synthetic fixtures only.
- Add offline **local JSON/CSV board snapshot** support via `ctf-agent init --board-file PATH` and `ctf-agent board-import PATH` (with `--format`, `--map SOURCE=LOCAL|NEW`, `--label`, `--message-id`, and `--apply`). Supports ambiguity previews, ignored-column disclosure, replay-safe repeat imports, and alias preservation.
- Add **event schema 4** for non-CTFd providers and competition-scoped linked events with automatic `.ctf/event.v{1,2,3}.backup.json` backups on upgrade. Standard CTFd workspaces without `--competition`, transfer format 1, and JSON envelope schema 1 remain compatible. Back up the full workspace before upgrading or linking; older helpers reject schema 4 cleanly with `unsupported_schema`, and rollback uses a matching full workspace backup.

After upgrading, preview `ctf-agent repair`, apply with `ctf-agent repair --apply`, and reload your client.

## 0.2.2 - 2026-12-25

- Extend `ctf-sync` with selective multi-ID, `--category`, and `--incomplete` synchronization, zero-open local previews (showing tasks to open, known file counts, unknown sizes, and verification disclosures), and per-task batch summaries with resumable retry for incomplete items.
- Reuse verified local attachment bytes with HTTP validators (`ETag` / `Last-Modified`), treat signed URLs as ephemeral, disclose when verification requires a download, preserve earlier versions on same-name replacements, and enforce transfer budgets across failed or truncated streams.

Use `ctf-agent sync ID1 ID2`, `ctf-agent sync --category CATEGORY`, or `ctf-agent sync --incomplete` to preview without opening challenges on CTFd. Add `--apply` to fetch details and files or retry incomplete items. Unscoped `--incomplete` targets only failed, partial, or unreached items.

Event schema 3, challenge schema 2/3, transfer format 1, JSON envelope 1, and cache schema 2 remain compatible. Optional HTTP validators and `pending_batch` metadata live in the disposable `ctfd-cache.json` cache. Back up the workspace before upgrading. Preview `ctf-agent repair`, apply with `ctf-agent repair --apply`, and reload your client. For rollback, restore the matching workspace backup and reinstall the previous wheel.

## 0.2.1 - 2026-12-25

- Review and explicitly acknowledge unread CTFd changes across clients. Foreground watch shows challenge IDs, titles, availability and point changes.
- Select unopened challenges in triage and diagnose freshness, authorization and incomplete downloads offline with doctor.

Use `ctf-agent sync --changes` to review every recorded transition and `ctf-agent sync --ack TOKEN` to acknowledge the displayed history. Status and triage show a preview. Later changes stay unread.

Existing linked events use their saved board as a baseline. Event schema 3, transfer formats and the JSON envelope remain compatible. The helper adds board history and diagnostic fields and reads the previous freshness cache. Back up the workspace before upgrading. Preview `ctf-agent repair`, apply with `ctf-agent repair --apply` and reload your client. For rollback, restore the matching workspace backup and reinstall the previous wheel.

## 0.2.0 - 2026-12-23

- Use `ctf-init` with a CTFd URL or link an existing event. Public boards and player tokens in private local files are supported. Manual events work offline.
- Run `ctf-agent repair --apply` after upgrading and reload your client to install both new commands. The CLI supports `sync` and `watch`. Watch emits one JSON envelope per line with `--json`.
- Back up the full workspace before linking. Linked events and transfers with zero or more than 100 challenges require a schema 3 reader. Restore a pre-link backup for rollback to v0.1.1.

- Added optional CTFd board import, `ctf-sync`, and a model-free foreground `ctf-watch`. Linked events can fetch statements and register supported attachments on demand. Schema 3 stores linked-event state. See the [CTFd guide](docs/ctfd.md) for setup and rollback.

- Expanded the `README.md` command summary to cover the chat commands in workflow order, and added scannable chat and `ctf-agent` CLI reference tables (plus a doc-drift test) to `docs/commands.md`.

## 0.1.1 - 2026-12-22

- Clarified how to use independently installed companion skills, request checkpoints and resume findings across clients. Added tests for companion file preservation during registration, repair and removal. Commands, helper JSON, stored data and transfer formats remain compatible.

## 0.1.0 - 2026-12-22

### Added

- Install the offline Linux helper and register 15 commands for Codex, Antigravity, Claude Code and OpenCode. Preview registration, setup, repair and removal before applying changes.
- Import events, track scoped rules and organizer revisions, preserve attachment versions and record confirmed hint costs.
- Resume checkpoints across clients, review evidence, track multipart results and teammate credit, and compare local estimates with official scores.
- Generate private walkthroughs and count-only summaries. Keep post-event practice separate and review lessons before saving them across events.
- Preview and transfer profiles or selected event data between machines. Imported lessons await review by default.

### Fixed

- Show package installation commands only on systems with supported pacman integration. Tool inventory remains available on other Linux distributions.
- Require part prerequisites for manually supplied answers as well as saved candidates.
- Reject a missing export destination when an explicit event root precedes the command. This prevents writing the current event to an unintended path.

### Compatibility

- Use full CLI option names. Refresh existing development adapters with `ctf-agent repair --apply` after reviewing the plan.
- Legacy event and challenge records get private backups on their first upgrade. Transferred records with omitted answers use challenge schema 3. Keep complete event and profile backups for rollback. See [format compatibility](docs/architecture.md#format-compatibility).
