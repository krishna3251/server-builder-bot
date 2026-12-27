# Checking deployment usage

Run the summary on the bot host from the repository root. Point it at the
existing analytics file under your configured `BOT_DATA_DIR`.

```sh
python scripts/usage_summary.py data/analytics.json
```

The script reads a local file, writes two numbers to standard output, and
makes no network requests. It does not change what the bot records.

| Field | What it measures |
| --- | --- |
| `servers_with_recorded_commands` | Server records with at least one command completion in this file |
| `recorded_command_completions` | Sum of stored slash command completion counters across those records |

The [analytics listener](../cogs/analytics.py) counts Discord application
command completions. A completed command can still report a business error.
These counters have no per-command timestamps. They cannot establish monthly
usage, unique people, current installs, or independent self-hosted instances.
A reset or a lost data directory changes the totals.

When reporting results, include the date of the snapshot and which deployment
it covers. Separate test activity where possible. Only describe independent
use if another operator confirms it. Never publish the source analytics file,
server IDs, private messages, or individual reports.
