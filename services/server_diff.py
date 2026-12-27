"""Compare validated layouts against a detached guild snapshot. Never build actions."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from enum import Enum

import discord

from core.errors import ValidationError
from engines.builder.schema import schema_validator
from engines.guild.permission_engine import permission_engine
from services.layout_names import layout_name, normalize_keys, resource_key
from services.json_builder import _parse_colour, _resolve_permissions, _style_text, _styled_name
from server_builder_plans.schema import _validate_schema


class Status(str, Enum):
    KEEP = "Keep"
    CREATE = "Create"
    REVIEW = "Review change"
    CONFLICT = "Conflict"
    UNRELATED = "Unrelated"


@dataclass(frozen=True)
class Finding:
    status: Status
    label: str
    reason: str
    resource_id: int | None = None
    key: str | None = None


@dataclass(frozen=True)
class Report:
    findings: tuple[Finding, ...]
    warnings: tuple[str, ...]

    @property
    def counts(self) -> Counter[Status]:
        return Counter(item.status for item in self.findings)


def _access(overwrites):
    rules = set()
    for target, rule in overwrites.items():
        allow, deny = rule.pair()
        if allow.value or deny.value:
            rules.add((target, allow.value, deny.value))
    return frozenset(rules)


def _access_changes(current, desired):
    changed = 0
    previous = {target: (allow, deny) for target, allow, deny in current}
    for target, allow, deny in desired:
        old_allow, old_deny = previous.pop(target, (0, 0))
        changed |= (old_allow ^ allow) | (old_deny ^ deny)
    for allow, deny in previous.values():
        changed |= allow | deny
    flags = [flag.replace("_", " ") for flag, enabled in discord.Permissions(changed) if enabled]
    return "access rules including " + ", ".join(flags[:4]) if flags else "access rules"


@dataclass(frozen=True)
class Resource:
    id: int
    kind: str
    name: str
    parent: int | None
    settings: tuple
    access: frozenset = frozenset()
    managed: bool = False


def _channel_settings(channel):
    if channel.type == discord.ChannelType.voice:
        return (("bitrate", channel.bitrate), ("user limit", channel.user_limit))
    if channel.type in (discord.ChannelType.text, discord.ChannelType.forum, discord.ChannelType.news):
        return (("topic", channel.topic or ""), ("slowmode", channel.slowmode_delay),
                ("NSFW", channel.nsfw))
    if channel.type == discord.ChannelType.stage_voice:
        return (("NSFW", channel.nsfw),)
    return ()


@dataclass(frozen=True)
class Snapshot:
    guild_id: int
    name: str
    bot_id: int | None
    bitrate_limit: int
    resources: tuple[Resource, ...]

    @classmethod
    def capture(cls, guild: discord.Guild):
        resources = []
        for role in guild.roles:
            if role.id != guild.id:
                settings = (("permissions", role.permissions.value), ("color", role.colour.value),
                            ("hoist", role.hoist), ("mentionable", role.mentionable))
                resources.append(Resource(role.id, "role", role.name, None, settings, managed=role.managed))
        for channel in guild.channels:
            kind = "stage" if channel.type == discord.ChannelType.stage_voice else channel.type.name
            access = _access({target.id: rule for target, rule in channel.overwrites.items()})
            resources.append(Resource(channel.id, kind, channel.name, channel.category_id,
                                      _channel_settings(channel), access))
        return cls(guild.id, guild.name, guild.me.id if guild.me is not None else None,
                   guild.bitrate_limit, tuple(resources))


def _rules(entry, roles):
    result = {}
    for rule in entry.get("permission_overwrites", []):
        name = rule["role"]
        key = "@everyone" if name.lower() == "@everyone" else name
        # A new role has no ID yet. A symbolic key cannot equal a live target.
        result[roles.get(key, key)] = discord.PermissionOverwrite.from_pair(
            _resolve_permissions(rule.get("allow", [])), _resolve_permissions(rule.get("deny", [])))
    return result


def _settings(entry, kind, limit, manager):
    if kind == "role":
        color = entry.get("color") or (entry.get("colour") if manager else None)
        if color is not None and not isinstance(color, str):
            raise ValueError("Provide a role color string.")
        return {"permissions": _resolve_permissions(entry.get("permissions", [])).value,
                "color": _parse_colour(color).value, "hoist": entry.get("hoist", False),
                "mentionable": entry.get("mentionable", False)}
    if kind == "voice":
        return {"bitrate": min(entry.get("bitrate", 64000), limit), "user limit": entry.get("user_limit", 0)}
    if kind in ("text", "forum"):
        return {"topic": entry.get("topic", ""), "slowmode": entry.get("slowmode", 0),
                "NSFW": entry.get("nsfw", False)}
    if kind == "stage":
        return {"NSFW": entry.get("nsfw", False)}
    return {}


class _Comparison:
    def __init__(self, snapshot, saved_ids, manager):
        self.snapshot = snapshot
        self.manager = manager
        self.by_id = {r.id: r for r in snapshot.resources}
        self.saved = saved_ids
        self.links = Counter(value for value in saved_ids.values() if type(value) is int)
        self.conflicted_roles = set()
        self.claimed = set()
        self.findings = []
        self.warnings = []

    def group(self, entries, group, font, *, parent=None, parent_key=None, inherited=None, roles=None):
        names = [e["name"].strip() if self.manager else _styled_name(e, font) for e in entries]
        if group == "channel":
            names = [layout_name(e.get("type", "text"), n) for e, n in zip(entries, names)]
        counts = Counter(n.casefold() for n in names)
        keys = [resource_key(e.get("type", "text") if group == "channel" else group, e["name"], parent_key)
                for e in entries]
        identities = Counter(keys)
        for entry, name, key in zip(entries, names, keys):
            kind = entry.get("type", "text") if group == "channel" else group
            label = f"{kind} {name}" if not parent else f"{parent.label} / {kind} {name}"
            rules = {} if group == "role" else _rules(entry, roles or {})
            if group == "category" and self.snapshot.bot_id and (rules or not self.manager):
                bot_rule = discord.PermissionOverwrite(view_channel=True, manage_channels=True)
                if not self.manager:
                    bot_rule.update(send_messages=True, read_message_history=True)
                rules[self.snapshot.bot_id] = bot_rule
            rules = permission_engine.merge_overwrites(inherited or {}, rules)
            settings = _settings(entry, kind, self.snapshot.bitrate_limit, self.manager)
            finding = self.match(kind, name, label, key, parent, max(counts[name.casefold()], identities[key]),
                                 settings, _access(rules))
            if self.conflicted_roles.intersection(rules) and finding.status != Status.CONFLICT:
                finding = Finding(Status.CONFLICT, label, "Access depends on a conflicting role.")
            finding = replace(finding, key=key)
            self.findings.append(finding)
            yield entry, finding, rules

    def match(self, kind, name, label, key, parent, count, settings, access):
        def conflict(reason):
            return Finding(Status.CONFLICT, label, reason)

        if parent and parent.status == Status.CONFLICT:
            return conflict("Resolve the missing or conflicting parent category first.")
        parent_id = parent.resource_id if parent else None
        candidates = [
            r for r in self.snapshot.resources
            if r.name.casefold() == name.casefold() and (
                (not parent and r.kind == kind) or
                (parent and parent_id is not None and r.parent == parent_id and r.kind not in ("role", "category"))
            )
        ]
        self.claimed.update(r.id for r in candidates)
        if count > 1:
            return conflict("Duplicate rendered name or saved key in this part of the plan.")
        saved = self.saved.get(key)
        if key in self.saved:
            current = self.by_id.get(saved) if type(saved) is int else None
            if current is None:
                return conflict("Saved ID is missing from this server. Check the mapping.")
            self.claimed.add(saved)
            if self.links[saved] != 1:
                return conflict("Several plan entries point to this saved ID.")
            if any(r.id != saved for r in candidates):
                return conflict("Another resource already has the requested name.")
            if parent and (parent_id is None or current.parent != parent_id):
                return conflict("Saved channel has a missing or different parent category.")
        elif len(candidates) > 1:
            return conflict(f"{len(candidates)} resources share this name. Select an ID before reuse.")
        elif not candidates:
            reason = "Missing from server."
            if parent and parent_id is None:
                reason = "Parent category is missing. Create it first."
            return Finding(Status.CREATE, label, reason)
        else:
            current = candidates[0]
            if current.id in self.links:
                return conflict("This ID is already linked to another plan entry.")

        if current.kind != kind:
            return conflict(f"Existing type is {current.kind}, expected {kind}.")
        if current.managed:
            return conflict("Discord or an integration manages this role.")
        if kind == "role":
            permissions = discord.Permissions(dict(current.settings)["permissions"])
            elevated = permission_engine.check_dangerous_permissions(permissions)
            if elevated and saved and permissions.value == settings["permissions"]:
                self.warnings.append(f"{label} retains elevated permissions. No roles will be reassigned.")
            elif elevated:
                return conflict("Existing role has elevated permissions: " + ", ".join(elevated))
        changes = [key for key, value in current.settings if settings[key] != value]
        if name != current.name:
            changes.append(f"rename from {current.name}")
        if current.access != access:
            changes.append(_access_changes(current.access, access))
        if changes:
            return Finding(Status.REVIEW, label, "Check " + ", ".join(changes), current.id)
        reason = "Matches saved ID and settings." if saved else "Suggested match by name, type and location."
        return Finding(Status.KEEP, label, reason, current.id)

    def finish(self):
        for item in self.snapshot.resources:
            if item.id not in self.claimed:
                parent = self.by_id.get(item.parent)
                prefix = f"{parent.name} / " if parent else ""
                self.findings.append(Finding(Status.UNRELATED, f"{prefix}{item.kind} {item.name}",
                                             "Outside the plan. Leave untouched.", item.id))
        return Report(tuple(self.findings), tuple(self.warnings))


def compare(snapshot: Snapshot, schema: dict, *, manager=False, saved_ids=None) -> Report:
    """Use only this guild's trusted settings for IDs. Never read IDs from plan JSON."""
    if not isinstance(schema, dict):
        raise ValueError("Provide a server plan object.")
    if manager:
        try:
            schema = schema_validator.parse_and_validate(schema)
        except ValidationError as error:
            raise ValueError(str(error)) from error
    else:
        _validate_schema(schema)
    if not schema.get("roles") and not schema.get("categories"):
        raise ValueError("Add at least one role or category.")
    if saved_ids is not None and not isinstance(saved_ids, dict):
        raise ValueError("Invalid saved resource mapping.")
    diff = _Comparison(snapshot, normalize_keys(saved_ids or {}), manager)
    diff.warnings.extend(schema_validator.check_security(schema))
    if manager and schema.get("auto_assign"):
        diff.warnings.append(f"Manager ignores the requested assignment of {schema['auto_assign']}.")
    name = schema.get("server_name")
    if name:
        target = name.strip() if manager else _style_text(name, schema.get("server_font"))
        if target != snapshot.name:
            diff.findings.append(Finding(Status.REVIEW, "Server rename", f"{snapshot.name} → {target}"))
    if manager:
        diff.warnings.append("Manager uses plain names and skips mass assignment and cleanup.")
    else:
        diff.warnings.append("Cleanup is off here. A cleanup build permanently deletes channels except "
                             "the command channel and removes eligible roles, even outside this plan.")
        if schema.get("auto_assign"):
            diff.warnings.append(f"Mass assignment of {schema['auto_assign']} to existing humans "
                                 "except the requester and quarantined members.")
        if any("administrator" in map(str.lower, role.get("permissions", [])) for role in schema.get("roles", [])):
            diff.warnings.append("Custom build attempts to give the requester the first Administrator role.")

    roles = {"@everyone": snapshot.guild_id}
    for entry, result, _ in diff.group(schema.get("roles", []), "role", schema.get("role_font")):
        if result.status == Status.CONFLICT:
            diff.conflicted_roles.add(entry["name"])
            if not manager and entry["name"] == schema.get("auto_assign"):
                diff.warnings.append("Resolve the automatic role conflict before considering assignment.")
        if result.resource_id:
            roles[entry["name"]] = result.resource_id
    font = schema.get("font") or schema.get("name_font") or schema.get("name_style")
    for category, parent, rules in diff.group(schema.get("categories", []), "category",
                                              schema.get("category_font") or font, roles=roles):
        for channel, result, _ in diff.group(category.get("channels", []), "channel",
                                             schema.get("channel_font") or font, parent=parent,
                                             parent_key=category["name"], inherited=rules, roles=roles):
            if channel.get("threads"):
                diff.warnings.append(f"{result.label} requests {len(channel['threads'])} threads. "
                                     "Thread history is not compared. Rebuilding may duplicate threads.")
    return diff.finish()
