"""Project an approved diff onto creation-only operations, without trusting input IDs."""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass

from services.server_diff import Snapshot, Status, compare


def resource_key(kind, name, parent=None):
    return json.dumps([kind, parent, name])


def builder_settings(bot):
    tools = bot.get_cog("Builder Tools")
    if tools is None:
        raise ValueError("Builder settings unavailable. Check /diagnostics.")
    return tools.settings


@dataclass
class Delta:
    schema: dict
    roles: dict
    categories: dict
    kept: int

    @property
    def count(self):
        return (len(self.schema["roles"]) + sum(
            int(c["name"] not in self.categories) + len(c["channels"]) for c in self.schema["categories"]
        ) + int(bool(self.schema.get("server_name"))))


def project(guild, schema, state, *, manager=False):
    """Only a recorded creation can authorize referring to an existing role in a new ACL."""
    saved = state.get("resource_ids", {})
    report = compare(Snapshot.capture(guild), schema, manager=manager, saved_ids=saved)
    for item in report.findings:
        if item.status in (Status.CONFLICT, Status.REVIEW) and item.label != "Server rename":
            raise ValueError(f"{item.label} — {item.reason}. Resolve this before building.")
    matches = {f.key: f for f in report.findings if f.key}
    new = dict(schema, roles=[], categories=[])
    if not any(f.label == "Server rename" for f in report.findings):
        new.pop("server_name", None)
    existing_roles = {}
    existing_categories = {}
    needed = set()
    for role in schema.get("roles", []):
        name = role["name"]
        key = resource_key("role", name)
        found = matches[key]
        if found.status == Status.CREATE:
            new["roles"].append(role)
        elif key in saved:
            existing_roles[name] = guild.get_role(found.resource_id)
    for category in schema.get("categories", []):
        name = category["name"]
        parent = matches[resource_key("category", name)]
        children = []
        for channel in category.get("channels", []):
            key = resource_key(channel.get("type", "text"), channel["name"], name)
            if matches[key].status == Status.CREATE:
                children.append(channel)
            elif channel.get("threads") and state.get("thread_specs", {}).get(key) != channel["threads"]:
                raise ValueError("Thread history is uncertain. Review existing threads before continuing.")
        if parent.status == Status.KEEP:
            if not children:
                continue
            current = guild.get_channel(parent.resource_id)
            if current is None or not current.permissions_for(guild.me).manage_channels:
                raise ValueError("The parent category is unavailable or cannot be managed.")
            if len(current.channels) + len(children) > 50:
                raise ValueError("The category would exceed 50 channels.")
            existing_categories[name] = current
        new["categories"].append(dict(category, channels=children))
        for entry in (category, *children):
            needed.update(rule["role"] for rule in entry.get("permission_overwrites", [])
                          if rule["role"].lower() != "@everyone")
    needed.difference_update(role["name"] for role in new["roles"])
    for name in needed:
        role = existing_roles.get(name)
        if role is None or role.managed or role >= guild.me.top_role:
            raise ValueError(f"Cannot grant channel access using an unverified or protected role: {name}.")
    if (len(guild.roles) + len(new["roles"]) > 250 or
            len(guild.channels) + sum(1 + len(c["channels"]) for c in new["categories"])
            - len(existing_categories) > 500):
        raise ValueError("The planned additions exceed server capacity.")
    return Delta(new, {n: existing_roles[n] for n in needed}, existing_categories, report.counts[Status.KEEP])


def completed_state(state, schema, created, *, manager=False, cleanup=False):
    ids = {} if cleanup else dict(state.get("resource_ids", {}))
    ids.update(created)
    threads = {} if cleanup else dict(state.get("thread_specs", {}))
    for cat in schema.get("categories", []):
        for ch in cat.get("channels", []):
            key = resource_key(ch.get("type", "text"), ch["name"], cat["name"])
            if key in created and ch.get("threads"):
                threads[key] = ch["threads"]
    result = dict(resource_ids=ids, thread_specs=threads, build_status="complete")
    if not manager:
        result["last_build"] = copy.deepcopy(schema)
    return result


async def check_quarantine(service, guild, actor_id, delta):
    if service is None:
        return
    data = (await service.load()).get(str(guild.id), {})
    protected = {data.get(k) for k in ("role", "category", "room")}
    protected.update(int(k) for k in data.get("managed", {}))
    if (str(actor_id) in data.get("members", {}) or data.get("pending_creations")
            or any(r.id in protected for r in [*delta.roles.values(), *delta.categories.values()])):
        raise ValueError("Quarantine protections prevent these changes.")


@dataclass(frozen=True)
class Approval:
    snapshot: Snapshot
    schema: dict
    state: dict
    actor_id: int
    expires: float
    cleanup: bool

    @classmethod
    def capture(cls, guild, schema, state, actor_id, *, timeout=120, cleanup=False):
        return cls(Snapshot.capture(guild), copy.deepcopy(schema), copy.deepcopy(state),
                   actor_id, time.monotonic() + timeout, cleanup)

    def verify(self, guild, schema, state, actor_id, cleanup=False):
        if (self.actor_id != actor_id or self.cleanup != cleanup or time.monotonic() >= self.expires
                or self.schema != schema or self.state != state or self.snapshot != Snapshot.capture(guild)):
            raise ValueError("The preview expired or changed. Review a fresh plan.")


def reduced_permissions(schema):
    from engines.guild.permission_engine import permission_engine
    result = copy.deepcopy(schema)
    for role in result.get("roles", []):
        role["permissions"] = [p for p in role.get("permissions", []) if not permission_engine.is_dangerous(p)]
    for category in result.get("categories", []):
        for item in (category, *category.get("channels", [])):
            for rule in item.get("permission_overwrites", []):
                rule["allow"] = [p for p in rule.get("allow", []) if not permission_engine.is_dangerous(p)]
    return result
