# Changelog

## Unreleased

- Added previewable profile and event transfers, private content selections, pending lesson review, aggregate backups and clean-directory restore. Refresh registered commands with `ctf-agent repair --apply`.
- Added schema 3 for transferred challenge records with omitted candidate values. Keep the original event for rollback. Doctor now checks legacy backup requirements, busy writers and missing originals.

- Require full CLI option names and remind clients to check AI permissions before reading event material. Refresh managed adapters with `ctf-agent repair --apply`.
- Check hint charges and attachment histories against the audit log, mark earlier work stale when inputs change, and check archived originals during finish.
- Protect edited snapshot reports, detect missing records and inconsistent credit, and tighten redaction and shared profile checks.

- Added the offline helper, XDG profile lookup, and typed event initialization.
- Added revision-checked attempts and checkpoints, replay-safe candidate outcomes, and private event-local results.
- Added deterministic walkthrough generation with protection for human edits.
- Added previewable registration, repair and uninstall for Codex, Antigravity, Claude Code and OpenCode.
- Added environment-specific tool inventory, scoped Arch package choices, read-only doctor checks and a shareable resume status summary.
- Added previewable organizer updates, scoped rules, source history, corrections, attachment versions, and confirmed hint receipts.
- Preserved Phase 1 and Phase 2 event data through lazy schema upgrades with private backups.
- Added named challenge lookup, explicit attempt reclaim, and stale-work checks after event changes.
- Added triage, compact status, and two-pass evidence review with source-linked checkpoints.
- Added multipart outcomes, teammate credit, sourced result corrections, and separate official and local scores.
- Added challenge schema 2 with a private backup on the first write to a legacy record.
- Added resumable event finalization, versioned snapshots, and separate post-event practice records.
- Added count-only redacted reports and replay-safe profile aggregates with reviewed lesson approvals.
