"""Private structural backups. Never copy messages, member rosters or credentials."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from utils.storage import write_json_atomic

LIMIT = 10


def capture(guild):
    from services.server_diff import Snapshot
    snapshot = Snapshot.capture(guild)
    positions = {r.id: r.position for r in [*guild.roles, *guild.channels]}
    return {
        "version": 1, "guild": guild.id, "name": guild.name,
        "timestamp": datetime.now(timezone.utc).isoformat(), "id": uuid4().hex,
        "everyone_permissions": guild.default_role.permissions.value,
        "resources": [
            {"id": r.id, "kind": r.kind, "name": r.name, "parent": r.parent,
             "position": positions[r.id], "settings": dict(r.settings), "managed": r.managed,
             "access": [list(row) for row in sorted(r.access)]}
            for r in snapshot.resources
        ],
    }


class History:
    """Callers hold the same per-guild build reservation as Discord writes."""

    def __init__(self, directory, guild_id):
        self.guild_id = guild_id
        self.path = Path(directory) / "history" / f"{int(guild_id)}.json"

    async def read(self):
        try:
            data = json.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
        except FileNotFoundError:
            return []
        if not isinstance(data, list) or any(
            not isinstance(item, dict) or item.get("version") != 1 or item.get("guild") != self.guild_id
            or not isinstance(item.get("resources"), list) for item in data
        ):
            raise ValueError("Invalid or foreign snapshot history.")
        return data

    async def save(self, guild):
        if guild.id != self.guild_id:
            raise ValueError("Snapshot belongs to another server.")
        record = capture(guild)
        updated = [record, *(await self.read())][:LIMIT]
        await write_json_atomic(str(self.path), updated)
        if await self.read() != updated:
            raise ValueError("Snapshot readback failed. Cleanup stopped.")
        return record


def deletion_list(guild, keep):
    if guild.get_channel(keep) is None:
        raise ValueError("The protected channel is missing.")
    channels = [("channel", item.id, item.name) for item in guild.channels if item.id != keep]
    roles = [("role", item.id, item.name) for item in guild.roles
             if not item.is_default() and not item.managed and item < guild.me.top_role]
    return tuple(channels + roles)


def restore_preview(snapshot, guild):
    """Map IDs only within this server. Name candidates always need manual review."""
    if snapshot["guild"] != guild.id:
        raise ValueError("Snapshot belongs to another server.")
    current = capture(guild)
    live = {item["id"]: item for item in current["resources"]}
    reserved = {item["id"] for item in snapshot["resources"]}
    names = Counter((item["kind"], item["parent"], item["name"].casefold())
                    for item in snapshot["resources"])
    mapping = {guild.id: guild.id}
    rows = []
    order = {"role": 0, "category": 1}
    for old in sorted(snapshot["resources"], key=lambda item: order.get(item["kind"], 2)):
        identifier = old["id"]
        parent = mapping.get(old["parent"])
        target = live.get(identifier)
        if target:
            status = "keep" if old == target else "review settings, position or access"
        elif old["managed"]:
            status = "protected integration role"
        elif old["parent"] and parent is None:
            status = "resolve parent first"
        else:
            matches = [r for r in live.values() if r["kind"] == old["kind"] and r["parent"] == parent
                       and r["name"].casefold() == old["name"].casefold()]
            if (len(matches) == 1 and not matches[0]["managed"] and matches[0]["id"] not in reserved
                    and names[old["kind"], old["parent"], old["name"].casefold()] == 1):
                target = matches[0]
                status = "review suggested replacement"
            else:
                status = "conflict" if matches else "missing"
        if target:
            mapping[identifier] = target["id"]
        rows.append({"old": identifier, "candidate": mapping.get(identifier), "status": status,
                     "name": old["name"], "kind": old["kind"],
                     "access_targets": [{"old": source, "candidate": mapping.get(source)}
                                        for source, _, _ in old["access"]]})
    return {"advisory": "No changes. Verify replacements and member overrides manually. Messages, "
            "original IDs and integrations cannot be recovered.", "resources": rows,
            "rename": snapshot["name"] != guild.name,
            "everyone_changed": snapshot["everyone_permissions"] != current["everyone_permissions"],
            "outside_snapshot": sorted(set(live) - set(mapping.values()))}


def require_review(state):
    if state.get("build_status") == "pending":
        raise ValueError("Previous build interrupted. Review /server_history before retrying.")


async def begin(settings, guild_id, operations):
    if settings is None:
        return
    require_review(settings.get(guild_id))
    await settings.update(guild_id, build_status="pending", journal={
        "id": uuid4().hex, "time": datetime.now(timezone.utc).isoformat(),
        "operations": operations, "created": {},
    })


async def record(settings, guild_id, created):
    if settings is not None:
        journal = settings.get(guild_id)["journal"]
        await settings.update(guild_id, journal={**journal, "created": dict(created)})


def reconcile(guild, state):
    live = {resource.id for resource in [*guild.roles, *guild.channels]}
    journal = state.get("journal", {})
    return {"status": state.get("build_status", "none"), "journal": journal,
            "observed": {key: "present" if value in live else "missing"
                         for key, value in journal.get("created", {}).items()},
            "review": "Unrecorded writes are uncertain. Check Discord manually. No automatic undo or retry."}
