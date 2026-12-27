# Single-process hosting

Use a local Python environment or Docker Compose. Create a private `.env`
outside source control, based on `.env.example`. The Compose service mounts
a persistent volume at `/app/data` and runs as UID 10001. If migrating an
existing host, copy and verify all runtime data into the volume before
starting the bot. Ensure UID 10001 can write there. The image excludes
credentials, existing data, tests and logs. Run `docker compose build` to
build. Deployment requires an independent operator decision.
`/health` means the process responds. `/ready` also checks Discord readiness,
loaded extensions and command sync. Neither proves that a provider works.

## Optional SQL for builder settings

With no `BUILDER_DATABASE_URL` the existing JSON backend remains active.
Use PostgreSQL for builder settings only. Other cogs, backups and the
quarantine journal still require persistent local storage and one bot process.

1. Stop the bot. Make a verified private copy of all local state.
2. Install `requirements-postgres.txt` and set `BUILDER_DATABASE_URL` in
   the shell to a dedicated database using a restricted account and a
   verified TLS connection. Never paste connection strings into issue reports.
3. Run `python -m scripts.migrate_builder data/builder_tools.json`.
   This initializes the table and displays the record count without copying rows.
4. Repeat with `--apply`. Each guild commits separately. Identical rows
   are skipped on resume, and conflicting rows stop the migration. The
   importer verifies all source records. Inspect any divergence manually.
5. Enable the same environment setting for the bot only after verification.
   Test a restart on synthetic data. Back up the destination separately.
   To roll back, stop writes, reconcile any changes after migration and
   restore the verified JSON copy before unsetting the database URL.

The SQL store uses revision checks and PostgreSQL session advisory locks
for builder operations. SQLite is a local test backend with no distributed
lock. These checks do not make multiple bot replicas safe.
