# Multipart challenge records

**Status** Accepted

Challenge records need to distinguish confirmed team results from personal contribution. A result can cover a part or the whole challenge. Later organizer feedback may require correcting a result while preserving the original submission.

We considered separate result journals and mutable result fields. Keep attempts, candidates, submissions, corrections, and replay receipts in one atomic challenge record under schema 2. This lets a manual answer and its confirmation commit together. Part definitions belong to the event proposal and are fixed when the challenge is added. Candidate and submission IDs remain unique within each challenge. Corrections append a receipt that supersedes a current result. Derived outcomes and scores use the effective results.

Read schema 1 without writing it. The first successful challenge change preserves an exact private backup before replacing the record. A rollback after subsequent changes requires a matching event snapshot. The original storage decision still governs atomic challenge writes. [Atomic challenge records](0001-atomic-challenge-records.md)
