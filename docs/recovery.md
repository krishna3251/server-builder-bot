# Structural history and recovery

Use one process and persistent storage. Keep the data directory private. Only
administrators can access `/server_history`. Exports can contain channel topics,
server IDs and permission target IDs. Keep them off public channels.

1. Run `/server_history action:save`. Use `action:list` to see verified snapshots.
2. Use `action:export identifier:<snapshot ID>` to save a private JSON copy.
   The bot retains the latest ten records per server in `data/history/`.
3. Choose `compare` for differences or `restore_preview` for all resources.
   Match original IDs first. Review every replacement suggestion, parent,
   role, override and unresolved member target. A candidate grants no access.
   Manually recreate missing roles before categories and channels. Review
   permissions on a disposable server before any real recovery.
4. Cleanup shows the proposed deletions in a private attachment and requires
   a distinct confirmation. A backup must pass readback before deletion.
   Quarantine configuration blocks cleanup. Messages, threads, memberships,
   integration state and original Discord IDs cannot be recovered.
5. If a build stops, use `action:reconcile`. Compare intended operations
   with the live server and audit log. A missing receipt is uncertain.
   Check rollback results and avoid repeating assignments or welcome posts.
   After manual review, pass the pending journal ID to `action:acknowledge`.
   This clears the retry block without changing server structure. Re-preview
   before any new operation. Only the most recent build journal is retained.

## Upgrade and rollback

Stop the old process and copy the entire data directory before changing
versions. Keep the previous code revision. The new guild settings fields are
additive. No database conversion is required. Verify command registration
and private comparisons before enabling building. To roll back, stop the bot,
preserve the latest journal, investigate pending operations and restore the
previous executable and saved configuration. Code rollback cannot undo
Discord mutations. Older builds can duplicate resources.

## Release trial still required

With the owner's explicit approval on a disposable server only, use a test
administrator and a restricted user. Verify denial, cancellation, stale
previews, first build, zero-write replay, restart, role visibility, inherited
access, failure recovery, quarantine, moderation, reminders and tickets.
Record anonymized outcomes. Test restore manually before scheduling backups.
Do not deploy or publish based solely on the mock suite.
