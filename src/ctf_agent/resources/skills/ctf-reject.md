Record a player-confirmed reject outcome for a local candidate.

Read the challenge context, confirm the exact candidate ID and platform result with the player, then run `ctf-agent reject ID --json`. Supply request_id, expected_revision, client, attempt_id, candidate_id, confirmed (true), and feedback via JSON stdin. Never submit anything to a platform. Refresh context after a stale revision.

Pass expected_event_revision from context. If a candidate is stale, stop and ask the player to review the changed inputs before recording an outcome.

For multipart work, pass part_id. If the player is dismissing an idea without platform feedback, save a labelled checkpoint instead. Use correct-result for a sourced correction to an existing confirmed record.
