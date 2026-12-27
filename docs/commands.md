# Helper reference

Run `ctf-agent --help` for the implemented commands. Spell out all options in full, including `--apply`. Add `--json` for a stable envelope, or omit it for plain text. For event operations the helper accepts `--event PATH` before or after the subcommand. For export put the destination first, as in `export FILE --event ROOT`. For import use `--into NEW_DIRECTORY`. An explicit path names the root itself. With no explicit path, discovery walks upward from the current directory. A corrupt or unsupported nearer marker blocks discovery into an outer event.

Successful operations exit with code 0. Failed operations exit with code 1 and an error object with `code` and `message`. JSON mode writes one object to stdout.

```json
{"ok":true,"schema_version":1,"data":{"challenge_id":"OSINT-001","revision":1,"attempt_id":"A001"},"warnings":[],"error":null}
```

Common error codes include `missing_context`, `unknown_challenge`, `ambiguous_challenge`, `stale_revision`, `request_conflict`, `action_denied`, `unsafe_path`, `corrupt_data`, `unsupported_schema`, and `access_denied`. Warnings are objects with `code` and `message`.

## Chat commands (17 skills)

Prefix chat commands with `/` in Claude Code, OpenCode, and Antigravity, or `$` in Codex. Options such as `candidate_id`, `part_id`, and `contribution` are **chat/JSON stdin inputs**, not CLI flags. Use real CLI flags only with `ctf-agent` or where noted below.

| Command | Typical chat input | Helper subcommand(s) | What it does |
| --- | --- | --- | --- |
| `ctf-setup` | Optional `--refresh` or package choice | `setup` | Preview environment tool checks, save inventory on request, and show approved package commands for the user to run. |
| `ctf-init` | Pasted rules, scoring, tasks, or notes | `init` | Create an event folder from a reviewed typed proposal while preserving the original source text. |
| `ctf-triage` | — | `triage` | Rank actionable challenges and explain blockers, missing inputs, effort ranges, and rules. |
| `ctf-solve` | `ID` (or title/alias) | `context`, `solve`, `checkpoint`, `candidate` | Load a challenge, start an attempt, record observations or blockers, and store candidate strings via stdin. |
| `ctf-resume` | `ID` (`--brief`, `--practice`, or take over) | `resume`, `context`, `checkpoint`, `candidate` | Restore the latest checkpoint, explicitly hand off to a new client, start separate practice, or print a safe status brief. |
| `ctf-review` | `ID` (`--practice`) | `review`, `checkpoint` | Assess primary evidence first, then compare with earlier notes at matching revisions and record disagreements. |
| `ctf-accept` | `ID` (confirm candidate, part, or credit) | `context`, `accept` | Record a player-confirmed acceptance via JSON stdin, including multi-part and teammate credit. |
| `ctf-reject` | `ID` (confirm candidate or part) | `context`, `reject` | Record a player-confirmed rejection via JSON stdin and block reusing the exact rejected value. |
| `ctf-update` | Announcement, hint, or file note | `update`, `attachments`, `history` | Preview and apply organizer changes, attachment versions, confirmed hint costs, and sourced corrections. |
| `ctf-status` | — | `status` | Summarize time left, team outcomes, personal contributions, pending confirmations, blockers, and official vs. local score. |
| `ctf-finish` | `--draft`, `--redacted`, `--include-answers` | `finish` | Audit challenges, record the live cutoff, assemble `walkthrough.md`, and optionally build a count-only redacted summary. |
| `ctf-learn` | Review proposals or search query | `learn` | Approve, edit, merge, or reject reusable lessons after finish, or search approved local lessons. |
| `ctf-export` | `PATH` (`--event`, `--include-flags`, `--include-files`, `--include-text`) | `export` | Preview or write a portable profile or selected event transfer bundle (plaintext). |
| `ctf-import` | `PATH` (`--into DIR`, `--trust-lessons`) | `import` | Validate, preview, and safely restore a profile or event bundle without executing its contents. |
| `ctf-sync` | Preview, refresh, or link CTFd/rCTF | `sync` | Manage the optional platform connection and import organizer material. |
| `ctf-watch` | Optional polling interval | `watch` | Run board synchronization in a foreground terminal. |
| `ctf-doctor` | Optional `--event PATH` | `doctor` | Run read-only checks for adapter conflicts, inventory access, locks, missing originals, and damaged records. |

## CLI subcommands (28)

Global and common flags: `--help` and `--version` (top-level); `--json` on all commands; `--event PATH` on all subcommands except `import` (which uses `--into`). For `export`, put the bundle `PATH` before `--event [ROOT]`. All options must be spelled out in full.

| Subcommand | Positional | Flags | Stdin | Description |
| --- | --- | --- | --- | --- |
| `register` | — | `--apply`, `--client CLIENT` (repeatable: `codex`, `antigravity`, `claude`, `opencode`) | — | Preview or install managed client adapters without overwriting conflicts. |
| `repair` | — | `--apply` | — | Preview or restore missing or outdated unchanged managed adapters. |
| `uninstall` | — | `--apply` | — | Preview or remove unchanged managed adapters while keeping data. |
| `setup` | — | `--apply`, `--refresh`, `--tool TOOL`, `--install TOOL`, `--decline TOOL` (`python`, `git`, `jq`, `pdfinfo`, `tesseract`, `ffprobe`) | — | Preview or save tool inventory and manage selected package decisions. |
| `doctor` | — | common only | — | Diagnose registration, inventory, locks, backups, and event records without writes. |
| `profile` | — | common only | — | Show local XDG config/data/state roots and cached environment inventory. |
| `init` | — | `--ctfd URL`, `--provider PROVIDER`, `--url URL`, `--competition ID`, `--board-file PATH`, `--token-file PATH`, `--storage-origin URL`, `--no-files` | JSON | Initialize an event from a typed JSON proposal, live platform, or local board snapshot. |
| `update` | — | `--apply`, `--official-correction` | JSON | Preview or apply typed organizer updates, hint records, and official corrections. |
| `board-import` | `PATH` | `--format FORMAT`, `--apply`, `--map SOURCE=LOCAL`, `--label TEXT`, `--message-id ID` | — | Preview or import a local JSON or CSV board snapshot offline. |
| `attachments` | `CHALLENGE_ID` | `--apply` | JSON | Preview or register an inbox file from `challenges/ID/files/`. |
| `sync` | Optional challenge selector(s) | `--apply`, `--full`, `--category CATEGORY`, `--incomplete`, `--status`, `--changes`, `--ack TOKEN`, `--connect URL`, `--disconnect`, `--provider PROVIDER`, `--competition ID`, `--token-file PATH`, `--storage-origin URL`, `--map REMOTE=LOCAL`, `--resolve POLICY`, `--no-files` | — | Preview, apply, review or acknowledge platform board changes. |
| `watch` | — | `--interval SECONDS` | — | Refresh a linked platform board in the foreground. JSON output uses one envelope per line. |
| `history` | — | `--revision REV` | — | List recent event audit metadata or inspect one source revision. |
| `triage` | — | `--offline` | — | Rank available challenges and list blocked work. |
| `status` | — | `--offline` | — | Summarize progress, participation, blockers, and official vs. local scores. |
| `review` | `CHALLENGE_ID` | `--compare`, `--event-revision REV`, `--challenge-revision REV`, `--practice` | — | Read primary evidence first, or compare with earlier notes at matching revisions. |
| `correct-result` | `CHALLENGE_ID` | `--practice` | JSON | Record a sourced correction superseding an earlier confirmed result. |
| `context` | `CHALLENGE_ID` | `--offline`, `--practice` | — | Read current rules, statement, revisions, checkpoint, attempts, and candidate states. |
| `solve` | `CHALLENGE_ID` | common only | JSON | Start a challenge attempt and return its `attempt_id`. |
| `resume` | `CHALLENGE_ID` | `--offline`, `--begin` or `--brief` (exclusive), `--practice` | JSON with `--begin` | Read challenge context, start a new client/practice attempt, or emit a shareable brief. |
| `checkpoint` | `CHALLENGE_ID` | `--practice` | JSON | Save a timestamped observation, failed approach, review, blocker, or next step. |
| `candidate` | `CHALLENGE_ID` | `--practice` | JSON | Store a private candidate string under the active attempt. |
| `reject` | `CHALLENGE_ID` | `--practice` | JSON | Record a player-confirmed rejection for a candidate. |
| `accept` | `CHALLENGE_ID` | `--practice`, `--refresh` | JSON | Record a player-confirmed acceptance (candidate, manual value, or teammate credit). |
| `finish` | — | `--offline`, `--refresh`, `--draft`, `--redacted`, `--include-answers` | — | Snapshot live outcomes and generate `walkthrough.md` (and optional redacted summary). |
| `export` | `PATH` (optional with `--event ROOT`) | `--event [ROOT]`, `--apply`, `--include-flags`, `--include-files`, `--include-text` | — | Preview or write a portable profile or event transfer bundle. |
| `import` | `PATH` | `--apply`, `--into DIR`, `--trust-lessons` | — | Validate and preview or restore a CTFolio profile or event bundle. |
| `learn` | — | `--search [QUERY]` or `--apply` (exclusive) | JSON with `--apply` | List pending lesson proposals, record a review decision, or search approved lessons. |

## Paper Trail terminal walkthrough

This example uses one synthetic challenge, two client labels and no network access. Start in a **new** directory. The [five-challenge fixture](../tests/fixtures/paper-trail.json) is also available for testing.

```sh
demo=$(mktemp -d)
cd "$demo"
ctf-agent init <<'JSON'
{
  "name": "Paper Trail",
  "rules": {"ai_assistance": "allowed", "private_reporting": "allowed"},
  "source": {"label": "brief-v1", "text": "AI and private notes allowed. Read the map label in order."},
  "challenges": [{"id": "OSINT-001", "title": "Where was this?", "statement": "Read the demo map label.", "points": 100}]
}
JSON
ctf-agent solve OSINT-001 <<'JSON'
{"request_id":"start-1","expected_revision":0,"client":"codex"}
JSON
ctf-agent checkpoint OSINT-001 <<'JSON'
{"request_id":"note-1","expected_revision":1,"client":"codex","attempt_id":"A001","kind":"observation","summary":"The organizer specifies label order.","sources":["brief-v1"]}
JSON
ctf-agent resume OSINT-001
ctf-agent resume OSINT-001 --begin <<'JSON'
{"request_id":"handoff-1","expected_revision":2,"client":"opencode"}
JSON
ctf-agent finish --draft
```

Look for attempt `A002` at revision 3 and the observation in `walkthrough.md`. [Continue with a synthetic candidate and acceptance](#change-a-challenge). For real answers use private stdin and avoid shell history, command arguments and chat transcripts.

## Companion skill handoff

In a fresh Paper Trail event, start an attempt with `$ctf-solve OSINT-001` in Codex. Select a companion separately if the event permits it. Ask for two checkpoints in the same attempt.

1. “Save an observation for OSINT-001 with source brief-v1. The brief points to a demo map.”
2. “Record a failed approach for OSINT-001. I searched brief-v1 for the label itself and found only a reference to the map.”

Open the event in OpenCode and run `/ctf-resume OSINT-001`. The latest checkpoint should show the failed approach. Use `/ctf-review OSINT-001` to compare the primary evidence with both notes. The receiving client needs no companion skill. A checkpoint does not register a candidate or confirm a solve.

## Read and initialize

| Operation | Input and result |
| --- | --- |
| `profile` | Show the XDG config, data, and state roots and the current environment's tool inventory. |
| `init` | Read a typed event proposal from stdin. Write the initial event marker in the current or explicit folder. The same normalized proposal can be replayed. |
| `context ID` or `resume ID` | Show the event rules, statement, challenge revision, last committed checkpoint, current attempt, and up to the ten most recently added candidate IDs with states. Include profile inventory when readable. |
| `finish` | Build or refresh `walkthrough.md` with one section per challenge. Requires `private_reporting` to be explicitly `allowed`. |

For `init --ctfd URL` or `init --provider rctf --url URL`, the initial challenge list can be empty and the merged inventory can contain up to 500 challenges. For custom hosts, use `init --board-file PATH` with a local JSON or CSV snapshot containing stable source IDs, or update an existing event with `board-import PATH`. See the [platforms guide](platforms.md) and [CTFd guide](ctfd.md) for permissions, schema compatibility, and refresh behavior.

The manual event proposal requires `name`, `source` with `label` and exact `text`, and an array of 1–100 `challenges`. Each challenge requires a unique `id` such as `OSINT-001` and a `title`. Category and statement can be omitted or null. Nonnegative integer `points` are optional and remain null when unknown. An optional `timezone` uses an IANA identifier. The `rules` object can record `ai_assistance`, `private_reporting`, `autonomy`, `external_sharing`, `platform_access`, `submission`, `hint_use`, `author_contact`, `writeup_authorship`, `disclosure`, and `publication_embargo`. Use `allowed`, `prohibited`, `conditional`, or `unknown`, or an object with `status` and `conditions`. Omitted rule states are unknown. Supply valid UTF-8 JSON through stdin. Unknown fields fail validation. [Paper Trail sample input](../tests/fixtures/paper-trail.json)

The profile reads `${XDG_STATE_HOME:-$HOME/.local/state}/ctf-agent/tools.json`. A minimal record is `{"schema_version":1,"tools":[{"tool_id":"document-reader","status":"available"}]}`. Supported statuses are `available`, `unavailable`, and `inaccessible`. Missing or unreadable inventory produces a warning and a null value. Legacy single-profile inventories remain readable. After setup, the helper selects the inventory for the current environment.

## Change a challenge

All challenge writes take a JSON object on stdin. Include a unique `request_id` for the challenge, the `expected_revision` from context (or the previous successful write), and a short lowercase `client` label. Pass `expected_event_revision` from context on challenge writes after the event moves past revision 1. A fresh challenge starts at revision 0. Each committed change increments that revision. An exact replay with the same request ID returns the original response, including its revision. To recover from a stale revision, reload context and choose a new request ID for the revised action.

| Operation | Additional input |
| --- | --- |
| `solve ID` or `resume ID --begin` | Opens an attempt and returns its `attempt_id`. A different client can take over explicitly using the current revision. |
| `checkpoint ID` | Active `attempt_id`, `kind` (`observation`, `failed_approach`, `blocker`, or `next_step`), `summary`, and optional `sources`. |
| `candidate ID` | Active `attempt_id` and exact `value`. Returns the candidate ID and its pending state. |
| `reject ID` or `accept ID` | Active `attempt_id`, explicit `candidate_id`, `confirmed` set to true by the player, and `feedback`. |

The [terminal walkthrough](#paper-trail-terminal-walkthrough) already opens the second attempt. If you stopped after the checkpoint at revision 2, run the handoff first.

```sh
ctf-agent resume OSINT-001 --begin --json <<'JSON'
{"request_id":"handoff-1","expected_revision":2,"client":"opencode"}
JSON
```

From revision 3, record a synthetic candidate.

```sh
ctf-agent candidate OSINT-001 --json <<'JSON'
{"request_id":"candidate-1","expected_revision":3,"client":"opencode","attempt_id":"A002","value":"demo{sample}"}
JSON
```

After the player has manually checked the answer with the organizer, record their confirmation.

```sh
ctf-agent accept OSINT-001 --json <<'JSON'
{"request_id":"outcome-1","expected_revision":4,"client":"opencode","attempt_id":"A002","candidate_id":"C1","confirmed":true,"feedback":"The organizer accepted this answer."}
JSON
ctf-agent finish --json
```

The rejection request uses the same shape and records a distinct outcome. A rejected exact value cannot be registered as a fresh candidate. Keep exact values out of shell arguments and checkpoints. For real material, use a private input file or a client's stdin handling to avoid interactive shell history.

## Register and diagnose

| Operation | Effect |
| --- | --- |
| `register --client CLIENT` | Preview adapters for one or more explicitly selected clients. Repeat `--client` to select more. |
| `repair` | Preview restoration of missing adapters and upgrades of unchanged managed adapters. |
| `uninstall` | Preview removal of unchanged managed adapters. |
| `doctor` | Report missing or changed adapters, inventory availability, stale checks, and event marker problems. |

Add `--apply` to registration, repair, or uninstall to make the changes. An existing or edited file is preserved and reported as a conflict. The installer also checks known legacy locations for duplicate names. Project-level client configuration remains under your control. Codex and Antigravity share the same generated files. If you move an XDG or client configuration root, use the original location to unregister it before registering at the new one.

## Inventory and package choices

Run `setup` for a read-only preview and `setup --apply` to store it. Existing events simply read the cached inventory. Use `setup --tool pdfinfo` to check one tool, or `setup --refresh` to bypass cached version checks. Entries are normally reused for up to a day while the executable path and availability stay the same. Optional package changes use `--install TOOL` or `--decline TOOL`. Declines are recorded separately from tool availability.

For an Arch-compatible system, `ctf-agent setup --install jq` previews the package command. After review, run `ctf-agent setup --install jq --apply` in your own terminal. This invokes pacman through sudo with its normal confirmation and may install required dependencies. The helper records the observed result. It inherits the configured pacman repositories and performs no general upgrade. Use the system package manager to handle unsupported package sources or manual changes, then refresh the affected tool.

`resume ID --brief` returns only the outcome and candidate count for user-reviewed sharing. It leaves out local paths, event titles, notes, and candidate values.

The adapter paths follow the clients' documented user-level locations. Codex and OpenCode discovery were checked in isolated local sessions. Antigravity and Claude Code were checked through generated files. [Codex skills](https://developers.openai.com/codex/skills/) · [Antigravity skills](https://antigravity.google/docs/skills/) · [Claude Code skills](https://code.claude.com/docs/en/skills) · [OpenCode commands](https://opencode.ai/docs/commands/)

## Review and apply event changes

`ctf-agent update` previews an update from JSON stdin. Add `--apply` to commit it. Supply a unique `request_id`, the current event `expected_revision`, a `source` with `label` and exact relevant `text`, and a `changes` array. Record redacted material through optional `source.omissions`. Prefer a stable `source.message_id` when the organizer provides one. Replaying that source with the same changes returns the original receipt. A message ID recorded at initialization is reserved for that import. A correction uses a new source and `supersedes` set to the latest revision of all affected fields.

| Change kind | Required details |
| --- | --- |
| `event` | `set` with selected event fields such as `name`, `timezone`, `timezone_text`, `starts_at`, `ends_at`, `baseline`, `flag_format` or `scoring`. |
| `add_challenge` | `challenge` with the same shape as an import entry. |
| `challenge` | `challenge_id` and `set` with selected fields such as title, statement, category, points, platform ID, aliases, expected attachments, dependencies or flag format. |
| `rules` | `set` with changed rules and an optional `challenge_id` for a scoped update. |
| `hint_offer` | `challenge_id` and `hint` with its stable `id`, optional `title`, and cost in points or null. |
| `hint_purchase` | `challenge_id`, `hint_id`, `receipt_id`, actual `cost`, and `confirmed` set to true after a manual purchase. |

```json
{"request_id":"paper-trail-update-01","expected_revision":1,"source":{"label":"Organizer","message_id":"msg-17","text":"The map task is now worth 75 points."},"changes":[{"kind":"challenge","challenge_id":"OSINT-001","set":{"points":75}}]}
```

`history` shows recent audit scopes. `history --revision REV` shows the private record and source for a selected revision. UTC timestamps require an explicit offset on input. Use `timezone_text` to keep ambiguous abbreviations while leaving unresolved deadlines unset. Optional initial hint offers, expected attachments, flag format, starting balance and deadlines are illustrated by the [updated Paper Trail proposal](../tests/fixtures/paper-trail-updates.json).

Challenge commands accept a stable ID, a platform ID, or an unambiguous title or alias. A platform ID cannot match another challenge’s stable ID. Each challenge supports up to 100 hint offers. Organizer changes can mark saved findings and pending candidates stale. Confirmed submission history remains intact. To record a reviewed stale candidate with exactly the same value, submit a new candidate request with `revalidate_candidate_id` pointing to the latest matching stale candidate. A client can explicitly take over an attempt with `resume ID --begin`. Include `reclaim_reason` to also start a replacement attempt with the same client label.

## Register a private attachment

Place a regular file in `challenges/ID/files/`. Run `attachments ID` with a JSON object on stdin containing `name`, `request_id`, and `expected_revision`. Add `--apply` to save the immutable original and link its version to the event. The helper uses the explicit filename, rejects symlinks and nonregular files, and does not execute or unpack attachments. This preview limits individual files to 64 MiB. An unchanged file creates no second version. To restore a missing private copy from identical inbox bytes, register it again with a fresh request ID and the current revision. A damaged copy produces `corrupt_attachment`. Preserve it separately before restoring from a verified backup. A first registration, a replacement, or a change to the expected file list marks earlier findings and pending candidates stale for that challenge. Finish checks all registered versions for reportable challenges. Bytes overwritten before the first registration cannot be recovered.

Event updates and attachments use the event revision. Read context again after either kind of write and supply the new revision on challenge writes. Rule updates preserve scoped conditions and source history. A challenge cannot loosen an applicable event prohibition. Purchases are bookkeeping records. The player performs payments and submissions manually.

## Triage, status, and independent review

`ctf-agent triage --json` returns up to five choices and five blocked challenges. The helper checks scoped AI rules, required inputs, dependencies, event time, and player-recorded work states. The client can use the tool inventory and explicit effort ranges to explain the ranking. An optional `effort_minutes` field on a challenge takes a low and high estimate.

`ctf-agent status --json` returns outcome counts, personal participation, active owners, pending confirmations, time left, and available choices. It separates the latest official observation from a local estimate. An event can declare `score_policy` as `current_value` for repriced whole-task awards, `at_confirmation` for whole-task values recorded at completion, or `per_part` for explicit part awards. A null estimate indicates missing inputs or an unsupported policy. Supply an official observation as `official_score` with `value`, `at`, and `source`. Use `score_adjustment` with aggregate `bonuses` and `penalties` when the organizer confirms them. Updates preserve previous observations. The official balance never enters the local calculation.

`ctf-agent review ID --json` supplies primary challenge material, registered originals metadata, and submission facts. After assessing those, use `review ID --compare --event-revision REV --challenge-revision REV --json` to read earlier interpretations tied to the same revisions. Save disagreements with a checkpoint of kind `review` and source references. Checkpoints can also carry an evidence `label`, `work_state`, and `blocker_code`. Use `WAITING_USER`, `BLOCKED`, or `PARKED` to hold work and `IN_PROGRESS` to resume it.

## Parts, attribution, and corrections

A new challenge may declare up to 20 `parts` with IDs such as `P1`, a `required` boolean, and optional `points`. With several parts, pass `part_id` on candidate, accept and reject requests. A single-part challenge still defaults to P1 if no parts were declared.

An acceptance can name a pending candidate or provide an exact manual `value` using the active attempt. Supply `contribution` as `SELF`, `AI_ASSISTED`, `TEAMMATE`, `COLLABORATIVE`, or `UNKNOWN`. An undisclosed teammate result can omit the answer and attempt. Use `part_id` of `WHOLE` for an explicitly confirmed whole-task teammate result. Required parts determine completion and optional parts remain separately recorded.

Use `ctf-agent correct-result ID --json` for a player-confirmed correction. Send the usual request ID, revisions, and client label with `supersedes` set to the current submission ID, `result` set to `ACCEPTED`, `REJECTED`, or `VOID`, and include `confirmed: true`, `feedback`, and `source`. This keeps the original result and derives current credit from the correction.

A part can list earlier part IDs in `requires` to block new candidates, including manually supplied answer values, until those parts are confirmed. Context shows unresolved prerequisites. An optional event `reminder_minutes` object sets `checkpoint`, `reassess`, and `park` thresholds, with zero disabling an individual suggestion. Context checks elapsed wall time since the latest saved activity. These suggestions measure inactivity and are evaluated when context is read.

## Finish and practice

`ctf-agent finish` records the event cutoff, snapshots live outcomes and writes `walkthrough.md`. Use `finish --draft` when you still need to record live work. A finish may include open items, missing inputs, or unverified records. Review these before relying on the totals. A concurrent writer returns `writer_busy`. If a previously snapshotted record is missing, damaged, or older than the snapshotted revision, the report flags it and preserves the last authoritative snapshot and profile totals. Rerun finish to resume after an interruption or retry profile sync when the result says `profile_sync: pending`.

Place a player-authored narrative at `challenges/ID/writeup.md`. Finish quotes it literally in the private report and preserves the original. The helper also includes saved evidence, failed approaches, current parts, and result corrections. Generated files with human edits produce `report_conflict`. Preserve an edited file separately before rebuilding. Accepted answer values are optional with `--include-answers`. Use that option only when the event allows private reporting and the player wants accepted values in the report. Archived private copies may still contain previously included material.

`finish --redacted` adds `walkthrough.redacted.md`. It contains aggregate outcome counts from challenges with explicitly allowed external sharing and without a recorded embargo. If a disclosure rule is present, it must also explicitly allow disclosure. It excludes all narrative, paths, links, titles, IDs, and answer values. Review it before sharing. If live or practice records cannot be checked or a known candidate overlaps the fixed summary text, finish reports a redaction warning and leaves the redacted file untouched.

Start separate practice with `resume ID --practice` using a begin request. Read it with `context ID --practice` and use `--practice` on checkpoints, candidates, and outcomes. A practice checkpoint can record `consulted_solution: true`. Rerunning finish includes practice separately and keeps the original live cutoff and score. For later official corrections use `correct-result`, or `update --official-correction --apply` with the organizer message ID. Rerun finish to record a new snapshot while retaining the earlier version. An official score can optionally include a positive `placement`.

## Review lessons

`ctf-agent learn` shows pending proposals tied to the latest snapshot. Pass `learn --apply` a JSON object with `proposal`, `expected_snapshot`, and `decision` set to `approve` or `reject`. Approval also requires `reviewed: true`. Use `recommendation` to supply the player's edited wording or `supersedes` with a list of active approved lesson IDs to merge and replace. After a correction, rerun finish before approval. If status or doctor reports `stale_record`, restore the missing or older challenge record from a matching backup first. Keep all event-specific details out of the approved wording. `learn --search QUERY` retrieves up to five approved matches from the local knowledge directory.

## Portable data

Use `ctf-export` and `ctf-import` in any registered client. The helper previews `export PATH` for a profile, `export PATH --event [ROOT]` for an event, `import PATH` for a profile or `import PATH --into NEW_DIRECTORY` for an event. Repeat with `--apply` to commit. See [private options, conflicts and recovery](transfers.md).

Doctor takes a read-only event lock and reports active writers, legacy backup destinations and sizes, missing registered originals, damaged records and incomplete finalization. Allow additional free space for temporary writes. Restoring player evidence requires matching originals. Repair refreshes adapters only.
