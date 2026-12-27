"""Shared parsing and permission rules. This module never starts a Discord client."""
from __future__ import annotations

import json
import logging
from typing import Any

import discord

log = logging.getLogger(__name__)
MAX_PLAN_BYTES = 256_000

# ── Permission name → discord.Permissions flag mapping ────────────────────
_PERM_MAP: dict[str, int] = {
    "administrator": discord.Permissions.administrator.flag,
    "manage_guild": discord.Permissions.manage_guild.flag,
    "manage_channels": discord.Permissions.manage_channels.flag,
    "manage_roles": discord.Permissions.manage_roles.flag,
    "manage_messages": discord.Permissions.manage_messages.flag,
    "kick_members": discord.Permissions.kick_members.flag,
    "ban_members": discord.Permissions.ban_members.flag,
    "send_messages": discord.Permissions.send_messages.flag,
    "read_messages": discord.Permissions.read_messages.flag,
    "connect": discord.Permissions.connect.flag,
    "speak": discord.Permissions.speak.flag,
    "mute_members": discord.Permissions.mute_members.flag,
    "deafen_members": discord.Permissions.deafen_members.flag,
    "move_members": discord.Permissions.move_members.flag,
    "mention_everyone": discord.Permissions.mention_everyone.flag,
    "embed_links": discord.Permissions.embed_links.flag,
    "attach_files": discord.Permissions.attach_files.flag,
    "manage_webhooks": discord.Permissions.manage_webhooks.flag,
    "view_audit_log": discord.Permissions.view_audit_log.flag,
    "view_channel": discord.Permissions.view_channel.flag,
    "read_message_history": discord.Permissions.read_message_history.flag,
    "use_application_commands": discord.Permissions.use_application_commands.flag,
    "create_public_threads": discord.Permissions.create_public_threads.flag,
    "send_messages_in_threads": discord.Permissions.send_messages_in_threads.flag,
}

_PRIVILEGED = {
    "administrator", "manage_guild", "manage_channels", "manage_roles",
    "manage_messages", "kick_members", "ban_members", "manage_webhooks",
    "mute_members", "deafen_members", "move_members", "mention_everyone",
    "view_audit_log", "moderate_members", "manage_threads", "manage_events", "manage_expressions",
}
_PERM_MAP.update({name: discord.Permissions.VALID_FLAGS[name] for name in _PRIVILEGED if name not in _PERM_MAP})


def _resolve_permissions(perm_names: list[str]) -> discord.Permissions:
    """Convert a list of permission name strings to a ``discord.Permissions`` object."""
    value = 0
    for name in perm_names:
        flag = _PERM_MAP.get(name.lower())
        if flag:
            value |= flag
        else:
            log.warning("Unknown permission name: %s", name)
    return discord.Permissions(value)


# ── Named colour presets ──────────────────────────────────────────────────────
_NAMED_COLOURS: dict[str, int] = {
    "red": 0xE74C3C, "dark_red": 0x992D22, "crimson": 0xDC143C,
    "orange": 0xE67E22, "dark_orange": 0xA84300,
    "yellow": 0xF1C40F, "gold": 0xFFD700, "amber": 0xFFBF00,
    "green": 0x2ECC71, "dark_green": 0x1F8B4C, "lime": 0x00FF00, "emerald": 0x50C878,
    "teal": 0x1ABC9C, "dark_teal": 0x11806A, "cyan": 0x00FFFF, "aqua": 0x00FFFF,
    "blue": 0x3498DB, "dark_blue": 0x206694, "navy": 0x000080, "royal_blue": 0x4169E1,
    "purple": 0x9B59B6, "dark_purple": 0x71368A, "violet": 0x8B00FF, "indigo": 0x4B0082,
    "magenta": 0xE91E63, "pink": 0xFFC0CB, "hot_pink": 0xFF69B4, "fuchsia": 0xFF00FF,
    "white": 0xFFFFFF, "light_grey": 0x95A5A6, "grey": 0x7F8C8D, "dark_grey": 0x546E7A,
    "black": 0x010101, "blurple": 0x5865F2, "greyple": 0x99AAB5,
}


def _validate_schema(schema: dict[str, Any], *, channel_types: tuple[str, ...] = ("text", "voice")) -> None:
    """Fully validate untrusted plans before any resource is changed."""
    def name(value, label, maximum=100):
        if not isinstance(value, str) or not value.strip() or len(value) > maximum:
            raise ValueError(f"{label} must contain 1–{maximum} characters.")

    def permissions(value, label):
        if not isinstance(value, list) or any(not isinstance(p, str) or p.lower() not in _PERM_MAP for p in value):
            raise ValueError(f"{label} must contain supported permission names.")

    def integer(value, label, low, high):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{label} must be an integer between {low} and {high}.")

    if not isinstance(schema, dict):
        raise ValueError("Server template must be a JSON object.")
    version = schema.get("schema_version", 1)
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported schema_version. Use integer version 1.")
    if "server_name" in schema and schema["server_name"] is not None:
        name(schema["server_name"], "Server name")
        if len(schema["server_name"].strip()) < 2:
            raise ValueError("Server name must contain at least 2 characters.")
    roles, categories = schema.get("roles", []), schema.get("categories", [])
    if not isinstance(roles, list) or not isinstance(categories, list):
        raise ValueError("Roles and categories must be arrays.")
    if len(roles) > 40 or len(categories) > 30:
        raise ValueError("A build supports at most 40 roles and 30 categories.")
    role_names = set()
    for role in roles:
        if not isinstance(role, dict):
            raise ValueError("Every role must be an object.")
        name(role.get("name"), "Role name")
        if role["name"].lower() == "@everyone" or role["name"] in role_names:
            raise ValueError("Role names must be unique and cannot be @everyone.")
        role_names.add(role["name"])
        permissions(role.get("permissions", []), "Role permissions")
        for key in ("hoist", "mentionable"):
            if key in role and type(role[key]) is not bool:
                raise ValueError(f"Role {key} must be true or false.")
        color = role.get("color")
        if color is not None:
            if not isinstance(color, str):
                raise ValueError("Role color must be a named color or hex string.")
            cleaned = color.strip().lower().replace(" ", "_").replace("-", "_")
            if cleaned not in _NAMED_COLOURS:
                try:
                    if not 0 <= int(cleaned.lstrip("#"), 16) <= 0xFFFFFF:
                        raise ValueError
                except ValueError:
                    raise ValueError(f"Invalid role color: {color}") from None

    auto_assign = schema.get("auto_assign")
    if auto_assign is not None:
        if not isinstance(auto_assign, str) or auto_assign not in role_names:
            raise ValueError("auto_assign must name a role in this plan.")
        role = next(r for r in roles if r["name"] == auto_assign)
        if _PRIVILEGED.intersection(p.lower() for p in role.get("permissions", [])):
            raise ValueError("Privileged roles cannot be automatically assigned to members.")

    def overwrites(value):
        if not isinstance(value, list):
            raise ValueError("Permission overwrites must be an array.")
        seen = set()
        for ow in value:
            if not isinstance(ow, dict) or not isinstance(ow.get("role"), str):
                raise ValueError("Every overwrite must be an object with a role name.")
            target = ow["role"]
            if target.lower() != "@everyone" and target not in role_names:
                raise ValueError(f"Unknown overwrite role: {target}")
            target_key = "@everyone" if target.lower() == "@everyone" else target
            if target_key in seen:
                raise ValueError(f"Duplicate overwrite for role: {target}")
            seen.add(target_key)
            permissions(ow.get("allow", []), "Allowed permissions")
            permissions(ow.get("deny", []), "Denied permissions")
            if (target == auto_assign or target.lower() == "@everyone") and _PRIVILEGED.intersection(p.lower() for p in ow.get("allow", [])):
                raise ValueError("Privileged channel permissions cannot be granted to everyone or the automatic member role.")
            allowed = _resolve_permissions(ow.get("allow", []))
            denied = _resolve_permissions(ow.get("deny", []))
            if allowed.administrator or denied.administrator:
                raise ValueError("Administrator is a server role permission and cannot be set on a channel.")
            if allowed.value & denied.value:
                raise ValueError("A permission cannot be both allowed and denied.")

    channel_count = thread_count = 0
    for category in categories:
        if not isinstance(category, dict):
            raise ValueError("Every category must be an object.")
        name(category.get("name"), "Category name")
        overwrites(category.get("permission_overwrites", []))
        channels = category.get("channels", [])
        if not isinstance(channels, list) or len(channels) > 50:
            raise ValueError("Each category supports at most 50 channels.")
        channel_count += len(channels)
        for channel in channels:
            if not isinstance(channel, dict):
                raise ValueError("Every channel must be an object.")
            name(channel.get("name"), "Channel name")
            if channel.get("type", "text") not in channel_types:
                raise ValueError("Channel type must be " + ", ".join(channel_types) + ".")
            overwrites(channel.get("permission_overwrites", []))
            if not isinstance(channel.get("topic", ""), str) or len(channel.get("topic", "")) > 1024:
                raise ValueError("Channel topics must be strings of at most 1,024 characters.")
            integer(channel.get("slowmode", 0), "Slowmode", 0, 21600)
            integer(channel.get("bitrate", 64000), "Bitrate", 8000, 384000)
            integer(channel.get("user_limit", 0), "Voice user limit", 0, 99)
            if type(channel.get("nsfw", False)) is not bool:
                raise ValueError("NSFW must be true or false.")
            threads = channel.get("threads", [])
            if not isinstance(threads, list):
                raise ValueError("Threads must be an array.")
            if threads and channel.get("type", "text") != "text":
                raise ValueError("Threads can only be created in text channels.")
            thread_count += len(threads)
            for thread in threads:
                if not isinstance(thread, dict):
                    raise ValueError("Every thread must be an object.")
                name(thread.get("name"), "Thread name")
                if type(thread.get("auto_archive", 1440)) is not int or thread.get("auto_archive", 1440) not in (60, 1440, 4320, 10080):
                    raise ValueError("Thread archive duration must be 60, 1440, 4320, or 10080 minutes.")
    if channel_count > 100 or thread_count > 100:
        raise ValueError("A build supports at most 100 channels and 100 threads.")


def parse_plan(raw: str) -> dict:
    """Parse one text/voice plan. Raise ValueError for an invalid layout."""
    text = raw.strip().lstrip('\ufeff')
    if text.startswith('```'):
        lines = text.splitlines()
        if len(lines) < 3 or lines[-1].strip() != '```':
            raise ValueError('Close the JSON code block before submitting it.')
        text = '\n'.join(lines[1:-1])
    try:
        schema = json.loads(text)
    except RecursionError:
        raise ValueError("JSON nesting is too deep.") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f'Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}.') from None
    _validate_schema(schema)
    if not schema.get('roles') and not schema.get('categories'):
        raise ValueError('Add at least one role or category.')
    return schema
