# Operator guide

[Back to setup](../README.md)

## Admin and owner spam protection

Privileged Spam Guard tracks repeated text, actual mass mentions and rapid message bursts from the server owner and administrators. It uses **alert-only** mode by default. Set `PRIVILEGED_SPAM_MODE=delete` to opt into removal or `off` to disable it. The guard honors Butler channel exceptions and the baseline `AUTO_MOD_TRUSTED_CHANNEL_IDS` list. The alert includes incident counts and IDs, with a one-minute per-account throttle.

### Discord AutoMod exceptions

- Run `/automod exception`, select the Discord AutoMod rule, then choose exempt roles or channels. Use **Switch to Remove** to undo an exemption. The panel shows which rules are enabled and which have a timeout action.
- To use mentions directly, pass the `rule` plus a `role` or `channel` to `/automod exception`. Use `remove: True` to remove those entries. A role or channel exemption applies to the selected rule. Add it to each rule that needs it.
- Run `/automod recent-timeouts member: @member` to check up to five matching entries from Discord's recent audit logs. The result identifies the native rule or the account that applied the timeout, with the reason when recorded. Match the rule that acted before changing exceptions.

Both the moderator and bot need **Manage Server** for exception settings and **Moderate Members** to change a timeout rule. The timeout lookup requires the moderator and bot to have **View Audit Log**. Server Builder's privileged spam guard defaults to alert-only; Butler applies the same cooldown to all accounts. Timeout actions can come from Discord AutoMod, the bot's manual or warning-based moderation commands, or another app with the required permissions.

## Requirements

- Python 3.10+
- discord.py >= 2.6.0, < 3.0
- See [requirements.txt](../requirements.txt) for full list

## Project Structure

```
server_builder_plans/ # Offline library and CLI shared with the bot
main.py              # Entry point
config.py            # Configuration from .env
cogs/                # All bot modules (slash commands)
  ai.py              # AI chat commands
  analytics.py       # Server analytics
  economy.py         # Economy system
  leveling.py        # XP & leveling
  moderation.py      # Moderation commands
  server_builder.py  # Server template builder
  ticket_system.py   # Advanced ticket system
  _tickets_old.py    # Archived; not loaded
  utility.py         # Utility commands
services/            # Business logic layer
  ai_service.py      # OpenRouter API integration
  economy_service.py # Economy data management
  embed_service.py   # Consistent embed factory
  json_builder.py    # Server schema builder
  level_service.py   # XP/level calculations
  permission_service.py # Permission helpers
  ticket_service.py  # Ticket data management
utils/               # Shared utilities
  decorators.py      # Slash command check decorators
  helpers.py         # General helper functions
  logger.py          # Logging setup
  paginator.py       # Embed pagination view
data/                # Runtime data (JSON storage)
```

## Discord UI

- `/builder_panel`: choose a preset, custom JSON, or AI theme. Review the plan with the section menu, Previous/Next controls, and JSON export before confirming.
- `/help`: private category menu for the command guide.
- `/diagnostics`: administrator-only module status, configuration checks, server permissions, and recent error references.
- Buttons and modals report unexpected errors privately with a reference ID. Operators can look up that ID in `logs/error.log` or hosting logs.

### Compare a layout privately

Administrators can run `/server_diff template:minimal`, paste a plan in
`json_text`, or attach a UTF-8 `.json` file up to 256 KB in `json_file`.
Omit all three to compare this server's last saved custom build. Set
`manager:true` for the manager's plain names and forum/stage support.
Use Previous, Next or Download report within five minutes.

Keep means the compared settings match. Create means missing. Review change
flags differences such as permissions or a rename. Conflict means the bot
cannot safely suggest a match. Unrelated resources stay outside the plan.
A missing category must be created before its children. Existing installations
usually have no saved resource IDs, so name matches are suggestions only.

This is an advisory snapshot of cached roles, categories and channels. It
does not check thread history, effective access for each member, capacity
or execution permissions. There is no Apply button. Confirmation runs the comparison again. Additive builds create missing
resources, skip matches, and block conflicts or changes to existing settings.
Use **Access impact** in a private preview to inspect proposed overrides and cached member IDs. Keep this download private. An incomplete member cache can omit candidates.
Only recorded role IDs can be used for new channel access. A rename needs
confirmation. Existing roles never trigger assignments. Changes to thread
requests on existing channels require manual review.

Use `/setup_server least_privilege:true` (default) to omit elevated grants.
The full preset option can give Administrator (all access), management and
moderation powers (edit settings or remove members), audit access and mass
mentions. Export and inspect role permissions and channel overrides first.
AI drafts always require private confirmation, even with `preview:false`.
Cleanup is destructive and bypasses additive reuse.

## Operations and validation

Run these commands from the repository root. For the DAMU settings import, see the [migration guide](../DAMU_MIGRATION.md).

Run **one bot process**. Economy and ticket transition locks are process-local. Keep the `data/` directory on persistent storage; setting `MONGO_URI` persists ticket state only, not economy/XP/AI data. Ticket deletion deadlines are stored in MongoDB and restored after a normal restart. Do not run two deployments against the same data at once.

Tickets use MongoDB when MONGO_URI is configured and atomic local JSON otherwise. A configured but unavailable database never silently falls back. An OpenRouter key is required for AI requests; AI_MODEL can override the default model. `/diagnostics` distinguishes configuration from verified connectivity. Enable **Server Members Intent** and **Message Content Intent** in the Discord Developer Portal. The bot must also have the relevant permissions and role position. Presets that create Administrator roles require the bot to be able to grant Administrator.

Waitress serves the health endpoints. `/health` checks the process. `/ready` returns 503 until Discord is ready, or when a module fails to load or commands fail to sync. It does not verify every remote dependency. Missing `DISCORD_TOKEN` exits with an error. Cleaning an existing server permanently deletes content; rollback only covers newly created resources.

Offline checks (no credentials needed):

```bash
python -m compileall -q .
python -m unittest discover -s tests -v
```

See [COMMAND_AUDIT.md](../COMMAND_AUDIT.md) for the current command inventory and [MODERATION_AUDIT.md](../MODERATION_AUDIT.md) for the feature audit and deployment steps. [UPDATE_REPORT.md](../UPDATE_REPORT.md) preserves the earlier review.


### JSON examples and command recovery

Use `/json_example` to browse and download examples, a format guide, paste validation, or an AI draft. `/json_validate` validates an uploaded file or JSON text without changing the server. `/server_json` exports the same canonical examples. The source-controlled copies live in [examples/](../examples/) with [the format guide](../examples/JSON_REFERENCE.md). AI plans receive schema validation and at most one repair request; building still uses administrator checks and mandatory private confirmation.

Commands acknowledge before slow work. Read-only results provide Refresh/Command guide/Close controls; existing specialized menus are retained. If commands are missing, inspect `/diagnostics`, hosting logs, intents, and permissions. Only the bot owner or configured DEV_IDS can run `/sync_commands` to retry global registration. Use slash commands; the `!` prefix is not an alias for them.

`/ai` replies privately and keeps memory separate per server; `/ai_reset` affects the current scope. AI cannot inspect live state or execute bot actions. `/poll` uses single-choice dropdown votes for one hour (or until restart). `/remind` persists its deadline, `/reminders` lists saved reminders, and `/reminder_cancel` removes one of your own references. Reminder DMs may fail if blocked; delivery retries are bounded and may repeat after a crash between delivery and recording completion.

Shop XP Boost purchases now enable double message XP for one hour, stacking time on repeat purchases. Badge/colour entries remain collectibles or staff-fulfilled vouchers, not automatic Discord role grants.

## Server butler

New servers default to **Warn only** for repeat mass mentions. An explicit
`BUTLER_ANTI_PING_MODE` or legacy `BUTLER_ANTI_PING_DELETE` value overrides
the built-in default. A saved server policy takes priority over both.

For the first upgrade, stop the old process and privately back up the data
directory, including the Butler SQLite ledger. Keep the same directory and
environment settings for the first startup. Existing ledger servers with no
saved policy inherit a saved copy of the previous mode during the one-time
upgrade. Saved policies, exceptions and cooldowns stay intact. If the host
explicitly sets `delete`, change that default to `warn` **after** the first
successful upgrade to apply it to future servers.

Startup and `/butler status` group completed jobs by the time they were queued.
All pending jobs appear separately. Older failures are historical counts.
A text summary delivered when Discord rejects a rich report is labelled
`sent/summary_only`. The recipient can request the full report privately with
`/butler report`. A blocked inbox receives no text fallback. An owner can check
their own inbox with `/maintenance delivery action:test`. Discord privacy
settings can still prevent delivery.

Butler allows one actual Discord mass-mention message per author and server every three hours by default. The same policy applies to members, moderators, administrators and the owner. An edit that introduces a mass mention uses the same rules. Discord announces mass mentions before the bot can remove a message, so removal cannot retract an already delivered notification.

- `/butler exception add channel` and `remove` manage channel exceptions. Categories extend to their channels and threads inherit their parent exceptions. Removed channels can be cleared by ID.
- `/butler exception list` shows saved IDs. `clear` requires confirmation. Exempt messages do not use the allowance.
- `/butler antiping mode` selects Delete, Warn only or Disabled. `/butler antiping cooldown` accepts 1–1,440 minutes. Administrator or owner access is required to change policy.
- `/butler status` shows the active policy, permission checks and notification health. `/butler report [date]` privately exports the ledger for the server owner, application owner or configured report operator.

The ledger contains join/leave, voice-presence, audit and moderation metadata. The server owner and Discord application owner (team owner for team apps) each get a private summary and TXT attachment at **00:05 Asia/Kolkata** by default, covering the preceding day. When both roles belong to one account, the bot sends one copy. Delivery and retries are tracked per recipient. Optional `MOD_LOG_CHANNEL_ID` enables private in-server action receipts. See [BUTLER_UPDATE.md](../BUTLER_UPDATE.md) for retention and coverage and [.env.example](../.env.example) for defaults.

## Maintenance tools

- `/maintenance access channel [member] [action]` compares a member's permissions with the bot's and explains the relevant role, overwrite, timeout, or thread restriction. Requires Administrator in that server.
- `/maintenance delivery [action] [reference]` shows your last successful report and recent failures. Use `test` for a private test DM or `retry` with a failed report reference from the last 48 hours. Each owner manages their own inbox.
- `/maintenance inbox [reference] [state]` lists urgent audit and repeat-ping incidents. The server and Discord application owners can acknowledge, resolve, or reopen incidents. Both owners share each incident's reference and state. The activity ledger must be enabled for owner tools.

## Private security and quarantine

The bot uses Discord Components V2 for the command center, main builder panel, security console and compact command results. Existing ticket, shop, JSON and detailed build controls keep their specialized workflows. Install `discord.py>=2.6.0,<3.0` from `requirements.txt`.

| Command | Purpose |
| --- | --- |
| `/create_channel name kind category private` | Create a text channel, voice channel or category. A private channel initially admits its creator, the bot and administrators. |
| `/builder_panel` | Open the new builder panel, including channel creation. |
| `/security` | Open the administrator's private permission and recovery status. |
| `/quarantine_setup staff_role` | Create a hidden category, review channel and marker role, then add restrictions to existing channels. The staff role is optional. Repeat to repair a partial setup. |
| `/quarantine apply member reason` | Suspend editable roles and channel access, saving a durable recovery record. |
| `/sudo_ban member reason` | Apply the same reversible quarantine. The member stays in the guild. |
| `/quarantine_release member` | Restore saved roles and channel access. Repeat after fixing permissions if release is partial. |
| `/quarantine dashboard` | Open a private administrator dashboard. |
| `/quarantine audit`, `status`, `permissions`, `resources` | Read canonical IDs, effective access, member phases, failures and ownership evidence. |
| `/quarantine repair`, `sync` | Repair settings. Sync uses existing resources. Repair can reuse verified resources or replace missing ones. |
| `/quarantine migrate` | Preview and confirm moving active records to a repaired marker. |
| `/quarantine cleanup` | Preview verified obsolete resources, then explicitly confirm deletion. |
| `/butler status` | Check private reporting and activity collection. |
| `/butler report [date]` | Privately open the activity ledger as a server owner, application owner or configured report operator. |
| `/bot_profile` | Bot application owner only, refresh the dynamic public description and presence. |

Quarantine setup requires Administrator on the caller. Apply/release requires Moderate Members and Manage Roles on the caller, plus the normal actor/target hierarchy checks. The bot needs View Channel, Send Messages, Read Message History, Manage Channels and Manage Roles and must outrank every role it suspends or restores. Existing role order is preserved. The owner is protected. Targets with privileged everyone/managed/uneditable roles are refused. The quarantine marker has zero guild permissions and is neither hoisted nor mentionable. Deleted resources can be replaced through setup or repair. Existing records migrate through the confirmed migration command.

Per-member channel overwrites enforce quarantine even where other roles explicitly allow access. Channels created during quarantine and members who leave/rejoin are reconciled. Voice disconnection additionally needs Move Members. Failed restrictions produce a partial result, which can be retried. Roles that gained permissions during quarantine require staff review before restoration. Changes to overwrite fields made independently by staff are preserved on release when they differ from the bot's last applied values.

Timeouts, automatic warning timeouts, kicks, bans, quarantines and releases generate private receipts to both owners. Successful bot actions are recorded in the daily ledger. The original `/ban` remains available for an actual Discord ban. Use `/sudo_ban` for quarantine. The first available report for the current day is sent when tracking starts. Configure `BUTLER_OWNER_ID` to authorize an additional on-demand report operator and `BUTLER_REPORT_HOUR`/`BUTLER_REPORT_MINUTE` for another local time. Each recipient must accept DMs from the bot.

Moderation command replies are ephemeral. The configured moderation log is skipped when ordinary members can view it. Quarantine spaces are hidden from ordinary members. Server owners and Administrators retain Discord's visibility bypass, and members can still observe role/profile changes. The bot cannot guarantee invisible moderation or stop an owner removing its permissions. New channels created by other clients are protected when Discord delivers their creation events.

`BOT_CREATOR_NAME=luffyanna` supplies the public creator credit. The application description and presence refresh every 15 minutes with the version and server count. Private incident counts stay in private reports. These updates use the application description API, and require a running bot with a valid token.

Keep `data/quarantine.json` and `data/butler.sqlite3` on persistent storage and run one bot process for these local stores. After restart, active records and channel restrictions are reconciled. Partial releases remain recorded for explicit staff completion. Hidden channels are marked incomplete and never used for permission snapshots. Discord API writes span multiple requests, so an interruption can leave a partial operation. Review `/security`, `/butler status` and hosting logs before treating a partial result as complete.


Use [the Wispbyte deployment steps and moderation audit](../MODERATION_AUDIT.md#wispbyte-deployment) for the persistent data path, permissions and rollback details.

See [structural history and recovery](recovery.md) for private backups, cleanup confirmation, interrupted builds and rollback.

## Server Architect

Run `/server_architect` as an administrator with a channel and optional
member for a local visibility explanation. Set `hinglish:true` for Hinglish
guidance. The evidence still uses Discord's English permission names.
Channel checks never contact an AI provider.

For a draft, omit the channel and supply a request such as
`ek voice channel lounge banao`, `create channel staff-chat` or
`Valorant ka server bana do`. The local parser understands simple channel
requests and catalog topics. Inspect the private proposal JSON. Confirm
only after checking private access, including all staff permissions.
The optional `use_ai:true` sends your brief through the configured OpenRouter
client. Keep private information out of prompts. If the provider fails,
inspect the fallback source and layout carefully. Manual JSON still works.
