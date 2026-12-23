# Linked event storage

## Status

Accepted for the v0.2.0 preview.

## Context and decision

Synchronization needs a stable remote identity, availability and the last imported value for a three-way comparison. Persist this in the version 3 event marker with the local projection and revision receipts. A separate sidecar would allow an interrupted write to leave the projection and comparison baseline out of step. The disposable freshness cache has its own schema. Network authorization lives in XDG config and is bound to the event, canonical workspace path and exact platform URL.

## Consequences

Manual events continue to use schema 2 for ordinary writes. Older helpers reject schema 3. Linking preserves the previous marker and rollback uses a matching workspace backup. Event transfers omit the connection and remote identities. Portable markers need schema 3 when the inventory is empty or exceeds 100 tasks.
