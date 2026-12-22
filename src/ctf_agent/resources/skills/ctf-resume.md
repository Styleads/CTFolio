Read a committed checkpoint and resume local bookkeeping.

Run `ctf-agent resume ID --json` for the selected challenge. Summarize the latest checkpoint, current attempt, rules, and candidate states. To take over as a new client when the user asks, use `resume ID --begin --json` with request_id, expected_revision, and the actual client label on stdin. A stale revision requires refreshing context before another write.

When asked for a handoff to copy outside this workspace, use `resume ID --brief --json`. Show the returned status and count to the player for review before any sharing.

Check event_revision, effective rules, and stale markers before relying on previous work. Pass expected_event_revision on writes after organizer updates. If a handoff requires reclaiming a previous attempt, include an explicit reclaim_reason and preserve its history.

Show unresolved part prerequisites and the current blocker when present. Treat returned reminders as suggestions based on time since saved activity. Include the next permitted action and keep private candidate values out of routine handoffs.

Use `resume ID --practice --json` with a new-attempt request after the player chooses practice. Read that session with `context ID --practice --json` and pass `--practice` on its writes. When the player consults an official solution, record that in a practice checkpoint with consulted_solution true.

Resume from committed records even if a previous companion skill is unavailable. Unsaved chat and companion drafts are outside the handoff. Leave companion selection to the player and ask for any missing evidence before relying on it.
