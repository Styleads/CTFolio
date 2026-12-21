Record a player-confirmed accept outcome for a local candidate.

Read the challenge context, confirm the exact candidate ID and platform result with the player, then run `ctf-agent accept ID --json`. Supply request_id, expected_revision, client, attempt_id, candidate_id, confirmed (true), and feedback via JSON stdin. Never submit anything to a platform. Refresh context after a stale revision.

Pass expected_event_revision from context. If a candidate is stale, stop and ask the player to review the changed inputs before recording an outcome.

For multipart work, pass part_id explicitly. Use contribution SELF, AI_ASSISTED, TEAMMATE, COLLABORATIVE, or UNKNOWN. With player confirmation, accept an undisclosed teammate result using contribution TEAMMATE and no candidate_id. Use part_id WHOLE only for an authoritative whole-task confirmation. A manually supplied answer can use value through stdin with the active attempt. For a contradictory record, use correct-result with the current submission ID, corrected result, source and player confirmation.
