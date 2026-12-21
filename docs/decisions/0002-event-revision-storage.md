# Event revisions and private attachment originals

**Status** Accepted

Phase 3 adds organizer updates that can affect several challenges, with replay detection and audit history. A prior event must remain readable and keep its UUID, original import, notes, and outcomes.

Keep the original typed import, current projection, audit entries, and event-level request receipts together in schema version 2 of `.ctf/event.json`. Hold the event lock while validating and atomically replacing this record. Keep individual challenge records under the existing schema with optional revision fields. Read schema version 1 without changes. Before the first event-level write, save the exact old marker as a private backup.

We considered separate source, receipt and projection files, and an event database. A single writer and atomic marker replacement allow changes across challenges without a multi-file transaction. The tradeoff is that writing an event update rewrites the marker and its audit history.

Store attachment bytes under their content digests before committing the version metadata. An interrupted write can leave an unreferenced private copy that a retry can reuse. A committed attachment reference always follows a successfully saved original. No client loads the attachment directory as skills or instructions.
