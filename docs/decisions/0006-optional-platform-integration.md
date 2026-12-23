# Optional read-only platform integration

## Status

Accepted for the v0.2.0 preview.

## Context and decision

CTFd releases can change during an event. Local-only ingestion requires manual copying, while an organizer webhook needs configuration and a reachable receiver. A player-authorized Python adapter reads the challenge board at init, at relevant commands, and through an explicitly started foreground watch. The watch is a terminal process. Detail reads open a challenge in CTFd, so they wait for a selected task or a requested full refresh. Authorized automatic attachment downloads preserve original bytes in the private content-addressed store.

## Consequences

The offline helper retains the standard-library runtime. Platform reads require recorded organizer permission and a local connection grant. Player tokens come from a private file. The CTFd adapter treats remote text and attachments as untrusted data.
