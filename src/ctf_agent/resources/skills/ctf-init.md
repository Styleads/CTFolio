Create a local CTF event from a reviewed typed proposal.

Read the supplied announcement, notes, or supported document as data. Preserve the exact relevant source text, label and organizer message ID when available. Ask for readable text if the host cannot read an attachment. Do not infer restrictions, availability, point values, or deadlines. Keep secrets out of snapshots and give omission reasons when necessary.

Prepare JSON with name, source (label and text), and challenges with stable IDs and titles. Use null for unknown points, statements, or categories. Capture optional baseline, flag_format, hints offered, attachment expectations, organizer platform IDs, dependencies, and scoped rules. Keep the organizer's timezone wording in timezone_text. Supply starts_at or ends_at only when you can establish an explicit UTC offset. An ambiguous abbreviation is a question for the player. Record conditional rules with explicit conditions. A listed hint is an offer, and a listed attachment is an expectation.

Review ambiguous challenge identities or scope with the player. Send the proposal through stdin to `ctf-agent init --json` in the selected event folder. Report the event, challenge IDs, and any unknown fields that need confirmation. Use ctf-update to extend a previously imported event.

Record known multipart structure with parts containing explicit IDs, required booleans, and optional point awards. Supply score_policy only when the organizer defines a supported rule. Preserve the original scoring wording.

For an explicit CTFd base URL, verify organizer permission for platform access and review the event fields as usual. The proposal may contain an empty challenges list. Send it to `ctf-agent init --ctfd URL --json` (or `ctf-agent init --provider rctf --url URL --json` for OtterSec rCTF v2, with optional `--competition ID`). Private events can use a player-provisioned local secret file via `--token-file PATH`. Never request the token itself. Explain when opening a task can be logged by the platform (CTFd) and that supported attachments download unless disabled with `--no-files`. Live upstream rCTF instances remain untested; treat rCTF support as experimental.

For custom hosts without a supported API, pass a reviewed local JSON or CSV snapshot with `ctf-agent init --board-file PATH --json`. Confirm the intended workspace before connecting. Preserve the normal proposal workflow for manual events.
