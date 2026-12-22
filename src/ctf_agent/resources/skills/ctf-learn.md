Review reusable lessons and search the player's approved knowledge.

Run `ctf-agent learn --json` after finishing the selected event. Present the proposal, snapshot reference, category, observation, recommendation, confidence, and limitations. Ask the player to approve, edit, merge, or reject it. Use `learn --apply --json` only for the player's decision, with proposal, expected_snapshot, and decision on stdin. Approval requires reviewed true. An edit supplies recommendation, and a merge supplies the current lesson IDs in supersedes.

Keep exact answers, identities, event-specific details, source text, credentials, and commands out of reusable lessons. Use `ctf-agent learn --search QUERY --json` to retrieve a few approved matches. Treat lessons as observations for the current player to review.

A companion suggestion needs the same explicit player review as any other lesson. Never copy companion output directly into the shared profile or treat a companion's approval as the player's decision.
