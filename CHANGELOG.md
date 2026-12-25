# Changelog

## Unreleased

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
