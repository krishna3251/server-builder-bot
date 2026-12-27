# Server Builder Bot

[![Python CI](https://github.com/krishna3251/server-builder-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/krishna3251/server-builder-bot/actions/workflows/ci.yml)
[MIT license](LICENSE) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [Operator guide](docs/operations.md)

Design a Discord server as a JSON file. Check the layout on your computer,
review permissions in Discord, then confirm the build. You can start from a
template, write your own, or ask the bot for an AI draft.

## Try a layout without a Discord account

Use Python 3.10 or later. In a terminal, run

```sh
git clone https://github.com/krishna3251/server-builder-bot.git
cd server-builder-bot
python -m venv .venv
```

Activate the environment with `source .venv/bin/activate` on macOS or Linux,
`.venv\Scripts\activate.bat` in Windows Command Prompt, or
`.\.venv\Scripts\Activate.ps1` in PowerShell. Then run

```sh
python -m pip install .
python -m server_builder_plans examples/minimal-server.json
```

```text
OK 'examples/minimal-server.json' roles=1 categories=1 channels=2 threads=0
```

The [minimal layout](examples/minimal-server.json) creates a Member role and
a COMMUNITY category containing a text channel and a voice lounge. Try adding
a third channel to a copy and check it again. The validator runs locally
after installation, with no credentials or server changes.

| Layout | Roles | Categories | Channels |
| --- | ---: | ---: | ---: |
| [Anime club](examples/anime-server.json) | 2 | 2 | 5 |
| [Esports](examples/esports-server.json) | 3 | 2 | 5 |
| [Minimal](examples/minimal-server.json) | 1 | 1 | 2 |
| [Creator studio](examples/creator-server.json) | 1 | 3 | 6 |
| [Study group](examples/study-server.json) | 4 | 5 | 17 |
| [Business](examples/business-server.json) | 5 | 5 | 17 |
| [Gaming](examples/gaming-server.json) | 6 | 5 | 18 |
| [Community](examples/community-server.json) | 6 | 5 | 19 |

[JSON format and limits](examples/JSON_REFERENCE.md) · [Python API and CLI](server_builder_plans/README.md)

## Review the unreleased changes

See the [verification graph](docs/roadmap.md), [backup and recovery guide](docs/recovery.md),
[container and SQL setup](docs/hosting.md) and [optional dashboard](dashboard/README.md).
Run `python scripts/verify_roadmap.py --rounds 2` after installing the bot dependencies.
Use `/server_diff` before confirming changes. A structural backup cannot restore messages.

## Run the Discord bot

1. From the same checkout and activated environment, install the full bot with
   `python -m pip install -r requirements.txt`. Run `python -m unittest discover -s tests -v` in a fresh checkout before adding credentials.
2. Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications).
   Enable **Server Members Intent** and **Message Content Intent**.
   Install it on a private test server with the `bot` and `applications.commands` scopes.
3. Copy [.env.example](.env.example) to `.env`. Set `DISCORD_TOKEN` locally.
   Keep the optional keys blank for the first test. Set `BUTLER_ENABLED=false`
   for a trial without Butler activity reports or repeat-mention enforcement.
   Review [data collection](docs/operations.md#server-butler) before enabling it.
   Other modules, including analytics, still run.
4. Run `python main.py` from the repository root. Check `/diagnostics` as an
   administrator. Use `/json_example` and `/json_validate` before building.
5. To try a build, review role permissions, automatic assignments and the
   bot's role position. Each build needs Manage Roles and Manage Channels.
   Plans that set `server_name` also require Manage Server and can rename your
   server. Remove that field to keep its name. The bot must be able to grant
   the requested role permissions. Use `/setup_custom` with a JSON file
   and review the preview before confirming.

> [!WARNING]
> Keep `clean_existing` off. Cleanup permanently deletes existing content.
> Rollback covers newly created resources only. Offline checks cannot verify
> live permissions or capacity. Several presets request Administrator.

## What runs where

```mermaid
flowchart LR
    File[JSON file] --> CLI[Offline CLI]
    CLI --> Parser[Shared plan validation]
    Discord[Discord commands] --> Parser
    AI[Optional AI draft] --> Parser
    Parser --> Summary[Local check result]
    Parser --> Preview[Discord preview]
    Preview --> Checks[Confirmation and permission checks]
    Checks --> Build[Create Discord resources]
```

The CLI only returns a local result. The bot also offers tickets, moderation,
verification, reminders, leveling, economy, analytics and AI chat. OpenRouter
is optional for AI features. MongoDB can store tickets. Keep one process
running with a persistent data directory for local state.

- [Deployment, storage, commands and recovery](docs/operations.md)
- [Command inventory](COMMAND_AUDIT.md) and [moderation audit](MODERATION_AUDIT.md)
- [Local usage totals](docs/usage.md) and their limits
- [Development and tests](CONTRIBUTING.md)
