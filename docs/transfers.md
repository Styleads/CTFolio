# Moving to another machine

A transfer preserves selected data. Keep a separate backup of the entire event and XDG profile while writers are idle. All bundles contain **plaintext**. Use a private folder outside repositories, event folders and client configuration. Check the competition rules before copying material. Digests detect corruption. They provide no proof of origin or confidentiality.

## Move a profile

On the original machine, preview the counts and then create a new file.

```sh
ctf-agent export ~/player.ctfolio
ctf-agent export ~/player.ctfolio --apply
```

Install the helper on the destination, register the desired clients and run setup for that machine. Copy the bundle by a trusted method. Preview before applying.

```sh
ctf-agent import ~/player.ctfolio
ctf-agent import ~/player.ctfolio --apply
ctf-agent profile --json
```

Profiles carry event UUIDs, per-event aggregate revisions and contribution labels keyed by derived challenge UUIDs, active approved lessons and optional reminder preferences. Inventory, installed software, package decisions, client registrations, machine paths, raw events and unreviewed notes stay local.

Use the config root shown by `profile` for an optional `preferences.json`. An example is `{"schema_version":1,"reminder_minutes":{"checkpoint":5,"reassess":10,"park":20}}`. Zero disables a reminder. Event settings override individual defaults. Unreadable preferences leave ordinary event operations available. Check `doctor` for warnings.

Imported lessons default to JSON in the data root's `pending/` directory. Inspect them as untrusted text. They do not appear in search. If you trust **all** lessons from that source, preview and repeat the import with `--trust-lessons` and then `--trust-lessons --apply`. This adds approved Markdown copies and keeps the pending originals available for comparison. Never run commands from lessons.

Imports add missing records. Identical entries are skipped. A different version of a local event, lesson or preference blocks the merge. Preserve the bundle and inspect it in a separate profile using fresh XDG data and config roots. For an interrupted merge, retry the same bundle and options. A private `import-*/profile.json` can remain for recovery. Before extending an existing database the helper creates `before-import-*/aggregates.sqlite3` and a manifest under the data root. Stop writers and preserve the current profile before restoring a database backup into a separate empty data root. Verify the restored data before removing staging files or redundant copies.

## Move an event

From the event folder, or append a root path after `--event`. The destination directory must be new and its parent must already exist.

```sh
ctf-agent export ~/paper.ctfolio --event
ctf-agent export ~/paper.ctfolio --event --apply
ctf-agent import ~/paper.ctfolio --into ~/paper-restored
ctf-agent import ~/paper.ctfolio --into ~/paper-restored --apply
ctf-agent doctor --event ~/paper-restored
ctf-agent resume OSINT-001 --event ~/paper-restored --json
```

The default preserves stable event and challenge IDs, rule statuses, time and score inputs, part credit, attempt and evidence IDs, checkpoint kinds, candidate and submission history, work revisions, cutoff and separate practice. It substitutes placeholder names and notes, remaps hint and receipt IDs, and omits organizer text, client identities, filenames, exact answers and file contents. An accepted part keeps its credit. An unsubmitted candidate with state `OMITTED` cannot be confirmed. Record the exact value as a new candidate if needed. Confirm current rules, conditions, statements and inputs from the original before resuming work.

Select private content explicitly on both preview and apply. All tasks must allow private reporting for these options.

| Option | Additional plaintext |
| --- | --- |
| `--include-flags` | Available exact values, including rejected and practice candidates |
| `--include-files` | Expected filenames, registered version metadata and original bytes stored by digest. Inbox contents are excluded. |
| `--include-text` | Event and task names, statements, attempt client labels, checkpoint summaries and sources, feedback, correction sources and player writeups |

Notes and files can contain unrelated secrets. Review them yourself before inclusion. When answers are excluded, a known candidate collision stops export, even for short strings. Never add private options just to bypass a warning.

Import regenerates a private draft or the latest final report when permitted. No aggregate sync runs during import. Rerun `finish` on a closed event to sync it. If official corrections are outstanding, finish the original before exporting. Earlier snapshot revisions retain their cutoff and revision references. Original report archives, message history, request receipts, lesson decisions and full source material remain in the original workspace. Use a full backup for exact rollback. Start new request IDs on the destination and keep one active copy per event.

A failed event import leaves the destination unpublished unless the final rename already completed. Check the destination with `doctor` before retrying. An abrupt process exit can leave a hidden private `.ctfolio-*` staging directory next to the destination. Preserve the source bundle until verification succeeds. Existing directories and export files are never merged or overwritten.

CTFd event transfers omit platform identities, connection settings and credentials. A restored event can be linked explicitly from its new workspace. Empty inventories and inventories above 100 challenges require a helper that reads event schema 3.
