# Offline roadmap and release gates

These branches are review candidates. They do not change the deployed version.
Use `python scripts/verify_roadmap.py --rounds 2` with the bot dependencies
installed. The checker follows dependency order, fails on the first broken
check, and repeats only successful rounds. Fix the cause and restart the
graph after any failure. GitHub also runs optional integrations.

```mermaid
flowchart TD
    A["Dependencies and syntax"] --> B["Examples"]
    A --> C["Storage and migration"]
    B --> D["Layout comparison"]
    B --> E["Architect and catalog"]
    D --> F["Additive sync"]
    F --> G["Backup and recovery"]
    F --> H["Replay after restart"]
    E --> H
    G --> I["Isolated inspections"]
    C --> I
    H --> J["Full regression suite"]
    I --> J
    J --> K["Review offline evidence"]
    L["Docker and PostgreSQL CI"] --> K
    M["Dashboard API and browser CI"] --> K
    K --> N["Owner-approved live trial pending"]
    N --> O["Release decision pending"]
```

## How to review the stack

Review #22 first, then #23, #24, #25, #26, #27 and the inspections change.
These are dependent branches. Keep parent branches available until dependent
PRs are retargeted. If a parent is squash-merged, rebase only the dependent
changes onto its replacement and rerun the checks. Do not publish from a
feature branch.

| Stage | Offline evidence | Remaining work |
| --- | --- | --- |
| V3.0 | Diff, additive creation, replay, recovery records and cleanup controls | Disposable Discord trial, manual recovery, then scheduling and release review |
| V3.1 | Local member visibility and English/Hinglish requests with mocked model fallback | Optional provider and actual permission trial |
| V3.2 | Container smoke test, SQL migration and two database sessions | Operator migration rehearsal on an authorized copy |
| V3.3 | Private snapshot API, editor, role simulation and browser test using synthetic data | Real OAuth registration, permission revocation and hosted trial |
| V3.4 | Eight layouts in an installable versioned catalog | External contributor and independent usability feedback |
| V4.0 | Separate inspection jobs, restart handling, database reservations and concurrent tests | Cross-host rate limits for writes, shared recovery storage and multi-replica fault trials |

## Inspection plugins and recovery

Run `/server_history action:inspect` to count layout objects, managed roles
and repeated names. Use `action:jobs` for the last 20 jobs on that server.
The local SQLite ledger allows one active inspection per server and a
shared budget of 20 recent jobs in ten seconds. A new claim after 60
seconds marks an abandoned job interrupted. Late results are rejected.
A failed job never replays a server write.

To register an inspector, pass a mapping of trusted names to callables to
`Inspections(path, plugins)` and select a registered key in `run`. Each
callable accepts a tuple of frozen `LayoutItem` values and returns a JSON
object of up to 16,000 encoded characters. Return aggregate data only.
There is no dynamic import, uploaded code or network dependency. Plugins
run in a worker thread. A timeout stops waiting but cannot terminate the
thread. This interface is for reviewed local code, not an execution sandbox.

The inspection budget does not coordinate every Discord API request.
Discord writes still rely on discord.py and one bot process. PostgreSQL
locks cover layout builds, not every cog. Keep one replica until shared
recovery storage, cross-process permissions and rate limits are tested.
Read [recovery](recovery.md), [hosting](hosting.md) and the
[dashboard guide](../dashboard/README.md) before considering a trial.
