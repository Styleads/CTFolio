# Atomic challenge records for Phase 1

**Status** Accepted

The first workflow needs to keep checkpoints and confirmed outcomes durable across client switches. A write may be interrupted after it commits and before the client receives its reply. A replay needs to recover the same result even if later writes have changed the challenge revision.

We considered separate mutable attempt, checkpoint, and result files, and an event-wide SQLite store. Separate mutable files would need a recoverable transaction across several replacements. SQLite could provide that transaction but would introduce a second database format before the workflow needs cross-record transactions.

The Phase 1 event marker stores the immutable typed import and its original source. Each started challenge has one versioned `flags.json` containing its attempt history, checkpoints, outcomes, and replay receipts. The helper replaces that file atomically under an event-scoped lock. A failed report write leaves those inputs available.

This keeps the first durable path small and makes replay receipts part of the same commit as the mutation. The event lock serializes cooperating writers even across different challenges. The record is rewritten on each change. If later reporting, concurrent work, or correction handling requires splitting the record or replacing it with a database, keep the existing schema readable and migrate with a private backup.
