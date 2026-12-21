# Storage and recovery

The package distribution is `ctfolio`. Its entry point is `ctf-agent` and its Python module is `ctf_agent`. Runtime operations use the Python standard library on Linux. No model history or settings are needed to read an event.

| Location | Contents |
| --- | --- |
| `.ctf/event.json` | Event UUID, schema and event revisions, timestamp, typed challenge index, and exact supplied source text. In this preview the import is immutable. |
| `challenges/ID/flags.json` | Versioned private record created when work starts. Contains attempts, checkpoints, P1 candidates, submission results, and write receipts. |
| `walkthrough.md` | Private derived view rebuilt from event and challenge records. |
| XDG state root under `ctf-agent/` | Optional shared `tools.json`. Setup writes versioned, environment-specific inventory and decisions. |

Event, challenge, inventory, and helper envelope schemas each start at version 1 independently of the package version. An incompatible marker or challenge record fails closed. A challenge record references its event UUID. There is no global active event or active challenge pointer.

An event-scoped advisory lock serializes writes by cooperating helpers and gives report generation a consistent view. The lock lasts for one local operation. Each challenge write verifies the revision and the active attempt. The facts, new revision, and replay receipt are persisted as one record using a private temporary file, a flush, atomic replacement, and a directory sync. Switching clients creates a separate attempt when requested and retains existing checkpoints. Managed symlink paths are rejected. Keep the workspace under your control and use host isolation for working with untrusted attachments.

A report carries a digest of its generated content. The helper leaves an edited or unrelated file intact and emits `report_conflict`. Preserve your edited copy elsewhere, then rerun finish. A report can be rebuilt from the records and has no independent outcome authority. The preview omits exact candidate and feedback fields from the walkthrough and context. Free-form statements and checkpoints may still contain private material.

If the process ends before a replacement, the previous record remains available. If it ends after the replacement and before responding, the original request and request ID can recover the committed reply. An abruptly terminated process can leave a private temporary file next to a record. Restore the event folder and profile from backups if canonical records are missing or damaged. Use doctor to preview adapter repairs. Event record recovery still uses backups.

## Adapter ownership

The package ships canonical command text. Registration renders user-level Markdown and records its hashes in `install-manifest.json` under the XDG data root. A pending hash transition is saved before replacing a file, so an interrupted upgrade can be retried. Repair and uninstall preserve edited or unmanaged files. The profile and event data use separate stores.
