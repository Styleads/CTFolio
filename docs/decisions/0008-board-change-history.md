# Board change history and acknowledgment

## Status

Accepted for v0.2.1.

## Decision

Store the versioned board snapshot in the linked event marker. Store each applied batch of transitions in its event update receipt. The snapshot records the last board observation independently of the reconciliation baseline so a conflict with a local edit can still appear in the history. Commit the snapshot, history, and local challenge changes with one marker replacement.

Use the receipt ID as the acknowledgment token for the last batch displayed. Store the cursor privately in XDG state, keyed by event and canonical workspace path. The cursor moves forward under a lock. Linking a workspace starts with a baseline. Reconnecting the same workspace preserves its cursor.

## Consequences

A freshness cache can be discarded without losing history. The event marker already rewrites its receipts on updates, so the history grows with actual board changes. An optional record inside schema 3 lets the existing event reader continue to read the workspace. Use v0.2.1 or later for synchronization to keep tracking continuous. Portable transfers omit platform history and acknowledgment state.

A sidecar for the snapshot and history would require recovery across two writes. Comparing only with the acknowledged snapshot would miss intermediate transitions such as a challenge disappearing and returning.
