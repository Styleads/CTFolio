# Event cutoff and separate practice records

**Status** Accepted

Finalization must preserve competition results during retries and later practice. Reports also need to preserve player-authored material, and local profile failures must remain recoverable.

We considered timestamp filters over a shared challenge journal and separate practice records. Use the existing challenge storage and writer lock for practice, with a separate path scoped to the event. Once a normal finish records the cutoff, live evidence and new results are closed. Sourced official corrections can create a later snapshot revision. A draft report leaves the competition open.

Cache generated sections by their inputs and preserve each snapshot report inside the event. The cutoff and snapshots are private and written atomically. The report can be saved before profile synchronization, which upserts structured contributions by event and snapshot revision. A redacted report is independently generated from permitted counts. Preserve edited player narratives and reports.
