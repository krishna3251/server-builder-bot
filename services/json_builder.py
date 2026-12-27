"""JSON server builder — creates roles, categories, channels from a schema dict."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, nullcontext
from typing import Any

import discord

from services.layout_names import layout_name
from server_builder_plans.schema import _NAMED_COLOURS, _resolve_permissions, _validate_schema

log = logging.getLogger("services.json_builder")
_BUILD_LOCKS: dict[int, asyncio.Lock] = {}


@asynccontextmanager
async def build_session(guild_id: int):
    """Cover cleanup and creation with one per-server reservation."""
    lock = _BUILD_LOCKS.setdefault(guild_id, asyncio.Lock())
    if lock.locked():
        raise RuntimeError("A build is already running in this server. Wait for it to finish.")
    async with lock:
        try:
            yield
        finally:
            _BUILD_LOCKS.pop(guild_id, None)

_FONT_OFFSETS: dict[str, dict[str, int]] = {
    "bold": {"upper": 0x1D400, "lower": 0x1D41A, "digit": 0x1D7CE},
    "italic": {"upper": 0x1D434, "lower": 0x1D44E},
    "bold_italic": {"upper": 0x1D468, "lower": 0x1D482},
    "script": {"upper": 0x1D49C, "lower": 0x1D4B6},
    "bold_script": {"upper": 0x1D4D0, "lower": 0x1D4EA},
    "fraktur": {"upper": 0x1D504, "lower": 0x1D51E},
    "double_struck": {"upper": 0x1D538, "lower": 0x1D552, "digit": 0x1D7D8},
    "monospace": {"upper": 0x1D670, "lower": 0x1D68A, "digit": 0x1D7F6},
}

_SCRIPT_EXCEPTIONS = {
    "B": "\u212c", "E": "\u2130", "F": "\u2131", "H": "\u210b", "I": "\u2110",
    "L": "\u2112", "M": "\u2133", "R": "\u211b", "e": "\u212f", "g": "\u210a",
    "o": "\u2134",
}
_FRAKTUR_EXCEPTIONS = {
    "C": "\u212d", "H": "\u210c", "I": "\u2111", "R": "\u211c", "Z": "\u2128",
}
_DOUBLE_STRUCK_EXCEPTIONS = {
    "C": "\u2102", "H": "\u210d", "N": "\u2115", "P": "\u2119", "Q": "\u211a",
    "R": "\u211d", "Z": "\u2124",
}
_SMALL_CAPS = str.maketrans({
    "a": "\u1d00", "b": "\u0299", "c": "\u1d04", "d": "\u1d05", "e": "\u1d07",
    "f": "\ua730", "g": "\u0262", "h": "\u029c", "i": "\u026a", "j": "\u1d0a",
    "k": "\u1d0b", "l": "\u029f", "m": "\u1d0d", "n": "\u0274", "o": "\u1d0f",
    "p": "\u1d18", "q": "q", "r": "\u0280", "s": "s", "t": "\u1d1b",
    "u": "\u1d1c", "v": "\u1d20", "w": "\u1d21", "x": "x", "y": "\u028f",
    "z": "\u1d22",
})


def _style_text(text: str, style: str | None) -> str:
    """Apply a Unicode text style. Discord does not support installable fonts."""
    if not isinstance(style, str) or not style:
        return text

    normalized = style.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized == "small_caps":
        return text.lower().translate(_SMALL_CAPS)

    offsets = _FONT_OFFSETS.get(normalized)
    if not offsets:
        return text

    exceptions: dict[str, str] = {}
    if normalized in {"script", "bold_script"}:
        exceptions = _SCRIPT_EXCEPTIONS
    elif normalized == "fraktur":
        exceptions = _FRAKTUR_EXCEPTIONS
    elif normalized == "double_struck":
        exceptions = _DOUBLE_STRUCK_EXCEPTIONS

    styled: list[str] = []
    for char in text:
        if char in exceptions:
            styled.append(exceptions[char])
        elif "A" <= char <= "Z" and "upper" in offsets:
            styled.append(chr(offsets["upper"] + ord(char) - ord("A")))
        elif "a" <= char <= "z" and "lower" in offsets:
            styled.append(chr(offsets["lower"] + ord(char) - ord("a")))
        elif "0" <= char <= "9" and "digit" in offsets:
            styled.append(chr(offsets["digit"] + ord(char) - ord("0")))
        else:
            styled.append(char)

    return "".join(styled)


def _styled_name(data: dict[str, Any], fallback_style: str | None = None) -> str:
    style = data.get("font") or data.get("name_font") or data.get("name_style") or fallback_style
    return _style_text(data["name"], style)


def _parse_colour(colour_str: str | None) -> discord.Colour:
    """Parse a colour from hex (#FF0000) or named colour (red, gold, blurple, etc.)."""
    if not colour_str:
        return discord.Colour.default()
    cleaned = colour_str.strip().lower().replace(" ", "_").replace("-", "_")
    # Check named colours first
    if cleaned in _NAMED_COLOURS:
        return discord.Colour(_NAMED_COLOURS[cleaned])
    # Then try hex
    try:
        return discord.Colour(int(cleaned.lstrip("#"), 16))
    except ValueError:
        log.warning("Unknown colour: %s — using default", colour_str)
        return discord.Colour.default()


class BuildProgress:
    """Simple progress tracker that can update an embed message."""

    def __init__(self, total: int) -> None:
        self.total = total
        self.done = 0
        self.last_update = 0.0

    def advance(self) -> None:
        self.done += 1

    @property
    def bar(self) -> str:
        filled = int((self.done / max(self.total, 1)) * 20)
        return "\u2588" * filled + "\u2591" * (20 - filled) + f" {self.done}/{self.total}"


async def _build_server_unlocked(
    guild: discord.Guild,
    schema: dict[str, Any],
    progress_msg: discord.Message | None = None,
    created_channel_ids: set[int] | None = None,
    *, delta=None, created=None, settings=None,
) -> tuple[list[str], dict[str, discord.Role]]:
    """Build roles, categories, and channels in *guild* from *schema*.

    Returns ``(logs, role_map)`` where *logs* is a list of description lines
    and *role_map* maps role-name \u2192 created :class:`discord.Role`.
    Raises on fatal errors after rolling-back partially created objects.
    """
    from services.layout_sync import resource_key
    from services.structural_history import record
    if created is None:
        created = {}
    created_roles: list[discord.Role] = []
    created_channels: list[discord.abc.GuildChannel] = []
    logs: list[str] = []
    original_guild_name = guild.name

    # Count total items for progress
    total = len(schema.get("roles", [])) + sum(
        1 + len(cat.get("channels", [])) for cat in schema.get("categories", [])
    )
    progress = BuildProgress(total)

    try:
        # ── Rename server ────────────────────────────────────────────────────
        if schema.get("server_name"):
            await guild.edit(name=_style_text(schema["server_name"], schema.get("server_font")))
            logs.append(f"Renamed server to **{schema['server_name']}**")

        # ── Create roles ─────────────────────────────────────────────────────
        role_map = dict(delta.roles) if delta else {}
        for role_data in schema.get("roles", []):
            perms = _resolve_permissions(role_data.get("permissions", []))
            colour = _parse_colour(role_data.get("color"))
            role = await guild.create_role(
                name=_styled_name(role_data, schema.get("role_font")),
                colour=colour,
                hoist=role_data.get("hoist", False),
                mentionable=role_data.get("mentionable", False),
                permissions=perms,
            )
            created_roles.append(role)
            created[resource_key("role", role_data["name"])] = role.id
            await record(settings, guild.id, created)
            role_map[role_data["name"]] = role
            logs.append(f"Created role: **{role.name}**")
            progress.advance()
            if progress_msg:
                await _update_progress(progress_msg, progress)

        # ── Create categories + channels ─────────────────────────────────────
        for cat_data in schema.get("categories", []):
            # Build permission overwrites for category
            overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {}
            for ow in cat_data.get("permission_overwrites", []):
                role_name = ow.get("role", "")
                target_role = role_map.get(role_name)
                if not target_role and role_name.lower() == "@everyone":
                    target_role = guild.default_role
                if target_role:
                    allow = _resolve_permissions(ow.get("allow", []))
                    deny = _resolve_permissions(ow.get("deny", []))
                    overwrites[target_role] = discord.PermissionOverwrite.from_pair(allow, deny)

            if guild.me is not None:
                overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)
            global_font = schema.get("font") or schema.get("name_font") or schema.get("name_style")
            category = delta.categories.get(cat_data["name"]) if delta else None
            if category is None:
                category = await guild.create_category(
                    name=_styled_name(cat_data, schema.get("category_font") or global_font), overwrites=overwrites,
                )
                created_channels.append(category)
                logs.append(f"Created category: **{cat_data['name']}**")
                progress.advance()
                if progress_msg:
                    await _update_progress(progress_msg, progress)

                created[resource_key("category", cat_data["name"])] = category.id
                await record(settings, guild.id, created)

            for ch_data in cat_data.get("channels", []):
                # ── Per-channel permission overwrites ────────────────────────
                # Explicit channel overwrites must retain the category's privacy rules.
                ch_overwrites = dict(overwrites)
                for ow in ch_data.get("permission_overwrites", []):
                    target = role_map.get(ow.get("role", ""))
                    if not target and ow.get("role", "").lower() == "@everyone":
                        target = guild.default_role
                    if target:
                        allow = _resolve_permissions(ow.get("allow", []))
                        deny = _resolve_permissions(ow.get("deny", []))
                        explicit = discord.PermissionOverwrite.from_pair(allow, deny)
                        inherited = ch_overwrites.get(target, discord.PermissionOverwrite())
                        combined = discord.PermissionOverwrite.from_pair(*inherited.pair())
                        for permission, value in explicit:
                            if value is not None:
                                setattr(combined, permission, value)
                        ch_overwrites[target] = combined

                ch_type = ch_data.get("type", "text").lower()
                channel_name = layout_name(ch_type, _styled_name(ch_data, schema.get("channel_font") or global_font))
                key = resource_key(ch_type, ch_data["name"], cat_data["name"])
                if ch_type == "voice":
                    # Clamp bitrate to guild's max (96000 for unboosted servers)
                    max_bitrate = guild.bitrate_limit
                    bitrate = min(ch_data.get("bitrate", 64000), max_bitrate)
                    kwargs: dict[str, Any] = {
                        "name": channel_name,
                        "category": category,
                        "bitrate": bitrate,
                        "user_limit": ch_data.get("user_limit", 0),
                    }
                    if ch_overwrites:
                        kwargs["overwrites"] = ch_overwrites
                    vc = await guild.create_voice_channel(**kwargs)
                    created_channels.append(vc)
                    created[key] = vc.id
                    await record(settings, guild.id, created)
                    perm_note = f" (perms: {', '.join(o.get('role','') for o in ch_data.get('permission_overwrites', []))})" if ch_overwrites else ""
                    logs.append(f"Created voice channel: **{ch_data['name']}**{perm_note}")
                else:
                    kwargs: dict[str, Any] = {
                        "name": channel_name,
                        "category": category,
                        "topic": ch_data.get("topic", ""),
                        "slowmode_delay": ch_data.get("slowmode", 0),
                        "nsfw": ch_data.get("nsfw", False),
                    }
                    if ch_overwrites:
                        kwargs["overwrites"] = ch_overwrites
                    tc = await guild.create_text_channel(**kwargs)
                    created_channels.append(tc)
                    created[key] = tc.id
                    await record(settings, guild.id, created)
                    if created_channel_ids is not None:
                        created_channel_ids.add(tc.id)
                    perm_note = f" (perms: {', '.join(o.get('role','') for o in ch_data.get('permission_overwrites', []))})" if ch_overwrites else ""
                    logs.append(f"Created text channel: **#{ch_data['name']}**{perm_note}")

                    # Optional thread creation
                    for thread_data in ch_data.get("threads", []):
                        await tc.create_thread(
                            name=thread_data["name"],
                            type=discord.ChannelType.public_thread,
                            auto_archive_duration=thread_data.get("auto_archive", 1440),
                        )
                        logs.append(f"  \u2514 Created thread: **{thread_data['name']}**")

                progress.advance()
                if progress_msg:
                    await _update_progress(progress_msg, progress)

    except (Exception, asyncio.CancelledError) as exc:
        log.exception("Build failed; rolling back newly created resources: %s", exc)
        # Restore the server name if this build changed it.
        if guild.name != original_guild_name:
            try:
                await guild.edit(name=original_guild_name, reason="Server build rollback")
            except discord.HTTPException:
                log.exception("Could not restore the original server name during rollback")
        # Rollback newly created channels/categories and roles.
        for ch in reversed(created_channels):
            try:
                await ch.delete(reason="Server build rollback")
            except Exception:
                pass
        for role in reversed(created_roles):
            try:
                await role.delete(reason="Server build rollback")
            except Exception:
                pass
        raise

    return logs, {name: role for name, role in role_map.items() if role in created_roles}


def preflight_build(guild: discord.Guild, schema: dict, *, clean_existing: bool = False, delta=None) -> None:
    """Check permissions and remaining server capacity before cleanup starts."""
    _validate_schema(schema)
    if clean_existing:
        from services.server_diff import Snapshot, Status, compare
        empty = Snapshot(guild.id, guild.name, None, guild.bitrate_limit, ())
        report = compare(empty, schema)
        if any(f.status == Status.CONFLICT for f in report.findings):
            raise ValueError("Resolve duplicate or conflicting names before cleanup.")
    if delta is not None:
        schema = delta.schema
    me = guild.me
    if me is None:
        raise ValueError("The bot's server membership could not be resolved.")
    required = {"manage_channels", "manage_roles"}
    if schema.get("server_name"):
        required.add("manage_guild")
    if any(c.get("threads") for cat in schema.get("categories", []) for c in cat.get("channels", [])):
        required.add("create_public_threads")
    missing = sorted(p for p in required if not getattr(me.guild_permissions, p, False))
    if missing:
        raise ValueError("Bot needs these server permissions: " + ", ".join(missing))
    for role in schema.get("roles", []):
        requested = _resolve_permissions(role.get("permissions", []))
        if requested.value & ~me.guild_permissions.value and not me.guild_permissions.administrator:
            raise ValueError(f"Bot cannot grant all permissions requested by role {role['name']}.")
    channels = len(schema.get("categories", [])) + sum(len(c.get("channels", [])) for c in schema.get("categories", []))
    existing_channels = 1 if clean_existing else len(guild.channels) - (len(delta.categories) if delta else 0)
    existing_roles = sum(r.is_default() or r.managed or r >= me.top_role for r in guild.roles) if clean_existing else len(guild.roles)
    if existing_channels + channels > 500 or existing_roles + len(schema.get("roles", [])) > 250:
        raise ValueError("This plan exceeds the server's channel or role capacity.")


async def build_server(
    guild: discord.Guild,
    schema: dict[str, Any],
    progress_msg: discord.Message | None = None,
    *,
    clean_existing: bool = False,
    safe_channel_id: int | None = None,
    created_channel_ids: set[int] | None = None,
    quarantine=None,
    settings=None,
    approval=None,
    authorize=None,
    actor_id=None,
    approved_deletions=None,
    finalize=None,
) -> tuple[list[str], dict[str, discord.Role]]:
    """Validate, reserve this server, then perform cleanup and creation."""
    lock = quarantine.lock if quarantine is not None else nullcontext()
    from services.builder_storage import shared_reservation
    async def apply_structure():
        from services.layout_sync import project, completed_state, check_quarantine, supported_fields
        from services.structural_history import History, begin, deletion_list, require_review
        state = settings.get(guild.id) if settings else {}
        require_review(state)
        if approval:
            approval.verify(guild, schema, settings.get(guild.id) if settings else state, actor_id, clean_existing)
        if authorize and not authorize():
            raise ValueError("Permission changed. Start a new preview.")
        delta = None
        if not clean_existing:
            delta = project(guild, schema, state)
            await check_quarantine(quarantine, guild, actor_id, delta)
            if not delta.count:
                return ["Already matches. No server changes."], {}, False
        if clean_existing and quarantine is not None:
            protected = (await quarantine.load()).get(str(guild.id), {})
            if protected.get('configured') or protected.get('members') or protected.get('pending_creations'):
                raise ValueError('Destructive rebuild is unavailable while quarantine resources are configured. Use a build without cleanup.')
        preflight_build(guild, schema, clean_existing=clean_existing, delta=delta)
        if approval:
            approval.verify(guild, schema, settings.get(guild.id) if settings else state, actor_id, clean_existing)
        if authorize and not authorize():
            raise ValueError("Permission changed. Start a new preview.")
        cleanup_logs = []
        pending = delta.schema if delta else schema
        operations = [["create role", r["name"]] for r in pending.get("roles", [])]
        if pending.get("server_name"):
            operations.append(["rename", pending["server_name"]])
        for category in pending.get("categories", []):
            if not delta or category["name"] not in delta.categories:
                operations.append(["create category", category["name"]])
            for channel in category.get("channels", []):
                operations.append(["create channel", category["name"], channel["name"]])
                operations.extend(["create thread", channel["name"], thread["name"]]
                                  for thread in channel.get("threads", []))
        if clean_existing:
            supported_fields(schema)
            if not schema.get("roles") and not schema.get("categories"):
                raise ValueError("Cleanup requires a nonempty layout.")
            if not settings or not approval or not authorize or not quarantine:
                raise ValueError("Cleanup requires a verified preview, storage and quarantine checks.")
            if approved_deletions != deletion_list(guild, safe_channel_id):
                raise ValueError("Cleanup targets changed. Review again.")
            backup = await History(settings.filename.parent, guild.id).save(guild)
            operations = [["delete", *item] for item in approved_deletions] + operations
            cleanup_logs.append(f"Verified structural backup: {backup['id']}")
        await begin(settings, guild.id, operations)
        if approval:
            approval.verify(guild, schema, state, actor_id, clean_existing)
        if authorize and not authorize():
            raise ValueError("Permission changed. Start a new preview.")
        if clean_existing:
            if approved_deletions != deletion_list(guild, safe_channel_id):
                raise ValueError("Cleanup targets changed. Review again.")
            for kind, identifier, name in approved_deletions:
                item = guild.get_channel(identifier) if kind == "channel" else guild.get_role(identifier)
                if (item is None or item.name != name or not authorize()
                        or (kind == "role" and (item.is_default() or item.managed or item >= guild.me.top_role))):
                    raise ValueError("Cleanup interrupted. Check /server_history.")
                await item.delete(reason="Confirmed server builder cleanup")
            cleanup_logs.append("Removed only the confirmed targets.")
        created = {}
        logs, role_map = await _build_server_unlocked(
            guild, pending, progress_msg, created_channel_ids,
            delta=delta, created=created, settings=settings)
        if settings:
            changes = completed_state(state, schema, created, cleanup=clean_existing)
            if finalize:
                changes["build_status"] = "pending"
            await settings.update(guild.id, **changes)
        return cleanup_logs + logs, role_map, True

    async with build_session(guild.id), shared_reservation(settings, guild.id):
        async with lock:
            logs, roles, changed = await apply_structure()
        # Member checks acquire the quarantine lock independently. Keep the
        # build reservation until all assignment and welcome outcomes are known.
        if changed and finalize:
            if authorize and not authorize():
                raise ValueError("Approval revoked before finalization.")
            outcomes, partial = await finalize(roles)
            logs.extend(outcomes)
            if settings:
                await settings.update(guild.id, build_status="partial" if partial else "complete")
        return logs, roles


async def _update_progress(msg: discord.Message, progress: BuildProgress) -> None:
    """Edit the progress message embed, throttled to once every 2s to avoid rate limits."""
    import time
    import discord as _d
    now = time.monotonic()
    # Only update every 2 seconds or on completion to avoid Discord rate limits
    if now - progress.last_update < 2.0 and progress.done < progress.total:
        return
    progress.last_update = now
    em = _d.Embed(title="🔨 Building your server", description="Step 3 of 3 · Creating roles and channels\n\n" + progress.bar, colour=0x5865F2)
    try:
        await msg.edit(embed=em)
    except discord.HTTPException:
        pass
