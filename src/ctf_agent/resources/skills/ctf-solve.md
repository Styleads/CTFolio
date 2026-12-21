Start a local attempt and record user-directed findings.

Read `ctf-agent context ID --json` for the selected challenge. Confirm the requested scope and respect the event's AI assistance rule. Begin via `ctf-agent solve ID --json` with a stdin object containing request_id, expected_revision, and the actual client label. Save findings via `checkpoint` with those fields plus attempt_id, kind, summary, and optional sources. Save candidate text through stdin via `candidate` only when asked. Keep exact candidate values out of shell arguments and transcripts. Record user-directed bookkeeping only.

Pass the current event_revision as expected_event_revision on writes after organizer updates. Review changed rules and stale evidence before relying on previous work. Do not use a candidate marked STALE until it has been reviewed against the current inputs.
