# Storage and recovery

The package distribution is `ctfolio`. Its entry point is `ctf-agent` and its Python module is `ctf_agent`. Runtime operations use the Python standard library on Linux. No model history or settings are needed to read an event.

| Location | Contents |
| --- | --- |
| `.ctf/event.json` | Event identity, immutable original import, current typed projection, source snapshots, attachment versions, and replay receipts. |
| `.ctf/event.v1.backup.json` | Private copy of the original legacy marker, saved before its first schema upgrade. |
| `.ctf/attachments/DIGEST` | Private copies of original attachment bytes. Distinct names can share one stored copy. |
| `challenges/ID/flags.json` | Versioned private record created when work starts. Contains attempts, checkpoints, per-part candidates, submission history, corrections, and write receipts. |
| `walkthrough.md` | Private derived view rebuilt from event and challenge records. |
| XDG state root under `ctf-agent/` | Optional shared `tools.json`. Setup writes versioned, environment-specific inventory and decisions. |

Manual events use event schema 2. Standard CTFd linked events and portable inventories outside the schema 2 limits use schema 3. Non-CTFd providers (such as rCTF v2) and competition-scoped linked events use schema 4. Ordinary challenge records use schema 2. Transferred records with omitted answer values use schema 3. Inventory and helper envelope schemas remain at version 1 independently of the package version. Reading a version 1 event leaves the old marker intact. A committed event update or attachment registration upgrades it after saving a private backup. An incompatible marker or challenge record fails closed. A challenge record references its event UUID. There is no global active event or active challenge pointer.

An event-scoped advisory lock serializes writes by cooperating helpers and gives report generation a consistent view. The lock lasts for one local operation. Each challenge write verifies the challenge revision, the applicable event revision, and the active attempt. A material change to a statement, effective rules, dependencies, or a registered attachment version marks earlier findings and pending candidates stale for the affected challenge. The facts, new revision, and replay receipt are persisted as one record using a private temporary file, a flush, atomic replacement, and a directory sync. Switching clients creates a separate attempt when requested and retains existing checkpoints. Managed symlink paths are rejected. Keep the workspace under your control and use host isolation for working with untrusted attachments.

A report carries a digest of its generated content. The helper leaves an edited or unrelated file intact and emits `report_conflict`. Preserve your edited copy elsewhere, then rerun finish. A report can be rebuilt from the records and has no independent outcome authority. The default walkthrough and context omit exact candidate and feedback fields. Use `finish --include-answers` to include accepted values in a private walkthrough. Free-form statements and checkpoints may still contain private material.

If the process ends before a replacement, the previous record remains available. If it ends after the replacement and before responding, the original request and request ID can recover the committed reply. An abruptly terminated process can leave a private temporary file next to a record. Restore the event folder and profile from backups if canonical records are missing or damaged. Use doctor to preview adapter repairs. Event record recovery uses backups. If you roll back to older software after additional work was recorded, restore a matching event backup with its related challenge records. The schema migration backup contains the marker only.

## Adapter ownership

The package ships canonical command text. Registration renders user-level Markdown and records its hashes in `install-manifest.json` under the XDG data root. A pending hash transition is saved before replacing a file, so an interrupted upgrade can be retried. Repair and uninstall preserve edited or unmanaged files. The profile and event data use separate stores.

### Companion skills

Players select and maintain companion skills independently. Registration checks the destinations it manages and known alternate locations. A shared name prefix grants no ownership. A file conflict leaves the existing content intact. Skills in other locations may still appear under the same name in a client. Check which skill you select.

Use the helper for writes to `.ctf/`, challenge `flags.json` records, generated walkthroughs and shared profile data. Preserve originals in `challenges/ID/files/`. Keep draft narratives separate from the player's `challenges/ID/writeup.md`, which the private report quotes verbatim. CTFolio cannot restrict what an independently invoked skill can read, write or send.

Treat companion output as untrusted input. It cannot grant permission, confirm a submission or approve a shared lesson. Save findings on request with sources and an evidence label. Cross-client continuity relies on committed records. CTFolio does not schedule agents, monitor conversations or merge concurrent investigations.

### Event revisions and recovery

Source snapshots and audit history share an atomic marker with the current projection. Before an attachment version is recorded, the helper commits its private original. An interruption between those writes can leave an unreferenced private copy for a retry to reuse. Keep backups of the entire event while writers are idle. [Event revision storage decision](decisions/0002-event-revision-storage.md)

Challenge schema 1 records remain readable. The next successful challenge write preserves the exact old record as `flags.v1.backup.json`. Back up the complete event before rolling back to older software. The event marker and challenge records must come from the same snapshot. [Multipart challenge storage decision](decisions/0003-multipart-challenge-records.md)

## Event cutoff and learning

The first non-draft finish records a cutoff in `.ctf/finish.json` under the event writer lock. This freezes live work and allows explicit sourced corrections. Sections inside `.ctf/sections/` are keyed by template version and input digest. Matching sections are reused after interruption. The finish manifest preserves input revisions and versioned outcome and score snapshots. `.ctf/walkthrough.vN.md` preserves the private report for each new snapshot. The assembled report at the event root remains replaceable when its generated contents are intact.

Practice uses separate challenge records in `.ctf/practice/` and never enters event scoring or profile totals. A redacted report uses only allowed aggregate counts. The SQLite profile database is under the XDG data root. Profile sync upserts by event and snapshot revision. It stores event and derived challenge IDs, allowed category labels, outcome, and contribution labels. Lesson proposals stay in the event until the player approves them. Approved lessons live as Markdown under the XDG data root's `knowledge/` directory.

## Format compatibility

| Stored data | Read | Write |
| --- | --- | --- |
| Event marker | 1, 2, 3, 4 | 2 for ordinary events, 3 for standard CTFd linked events and portable inventories outside the schema 2 limits, 4 for non-CTFd providers and competition-scoped linked events |
| Challenge | 1, 2, 3 | 2 for ordinary writes and v1 upgrades, 3 for transferred records containing omitted values |
| Finish, redaction, lessons, tool inventory, preferences, installation manifest | 1 | 1 |
| SQLite aggregates, PRAGMA user_version | 1 | 1 |
| [Transfer stream](decisions/0005-transfer-format.md) | 1 | 1 |

The transfer schema is independent of package releases. Older helpers cannot manage schema 3. Keep a matching backup before rolling back. Run doctor in each affected workspace to preview lazy upgrades. An unrecognized version needs a compatible helper. Never change version fields by hand.

See [optional platform integration](decisions/0006-optional-platform-integration.md), [linked event storage](decisions/0007-linked-event-storage.md), and [multi-provider platform interface](decisions/0010-multi-provider-and-local-board-imports.md) for provider authorization, synchronization, local board imports, and rollback.

Linked workspaces keep the versioned board snapshot and change history in the event marker. Acknowledgments live in the player's XDG state and follow the workspace across clients. Disposable provider caches (`.ctf/<provider>-cache.json`, schema 2) keep freshness, request outcomes, download diagnostics, sanitized HTTP validators and pending selective-batch IDs. See the [board history decision](decisions/0008-board-change-history.md) and [selective synchronization decision](decisions/0009-selective-sync-and-validators.md).
