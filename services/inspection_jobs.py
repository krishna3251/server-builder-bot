"""Durable, read-only inspection jobs with one active lease per guild."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4


@dataclass(frozen=True)
class LayoutItem:
    kind: str
    name: str
    parent: int | None
    managed: bool


class Inspector(Protocol):
    """Trusted local code only. Never provide a guild object or Discord client."""

    def __call__(self, items: tuple[LayoutItem, ...]) -> dict: ...


def inventory(items):
    names = Counter((item.kind, item.parent, item.name.casefold()) for item in items)
    return {"counts": dict(Counter(item.kind for item in items)),
            "duplicate_groups": sum(n > 1 for n in names.values()),
            "integration_roles": sum(item.managed for item in items)}


class Inspections:
    def __init__(self, path, plugins: dict[str, Inspector] | None = None):
        self.path = Path(path)
        self.plugins = {"inventory": inventory} if plugins is None else dict(plugins)

    def _transaction(self, fn, *args):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS inspections (
                guild INTEGER NOT NULL, id TEXT PRIMARY KEY, plugin TEXT NOT NULL,
                status TEXT NOT NULL, changed REAL NOT NULL, result TEXT)""")
            return fn(db, *args)

    @staticmethod
    def _claim(db, guild, plugin, now):
        db.execute("UPDATE inspections SET status='interrupted' WHERE guild=? AND status='running' AND changed<?",
                   (guild, now - 60))
        if db.execute("SELECT 1 FROM inspections WHERE guild=? AND status='running'", (guild,)).fetchone():
            raise ValueError("An inspection is already running.")
        if db.execute("SELECT COUNT(*) FROM inspections WHERE changed>?", (now - 10,)).fetchone()[0] >= 20:
            raise ValueError("Inspection limit reached. Retry shortly.")
        identifier = uuid4().hex
        db.execute("INSERT INTO inspections VALUES (?,?,?,'running',?,NULL)", (guild, identifier, plugin, now))
        db.execute("""DELETE FROM inspections WHERE guild=? AND id NOT IN (
            SELECT id FROM inspections WHERE guild=? ORDER BY changed DESC, rowid DESC LIMIT 20)""", (guild, guild))
        return identifier

    @staticmethod
    def _finish(db, guild, identifier, status, output):
        now = time.time()
        cursor = db.execute("""UPDATE inspections SET status=?,result=?,changed=?
            WHERE guild=? AND id=? AND status='running' AND changed>=?""",
                            (status, output, now, guild, identifier, now - 60))
        if cursor.rowcount != 1:
            raise ValueError("Inspection expired. Discarding stale result.")

    @staticmethod
    def _list(db, guild):
        db.execute("UPDATE inspections SET status='interrupted' WHERE guild=? AND status='running' AND changed<?",
                   (guild, time.time() - 60))
        return [{"id": ident, "plugin": name, "status": status, "updated": changed,
                 "result": json.loads(result) if result else None}
                for ident, name, status, changed, result in db.execute(
                    "SELECT id,plugin,status,changed,result FROM inspections WHERE guild=? ORDER BY changed DESC",
                    (guild,))]

    async def history(self, guild):
        return await asyncio.to_thread(self._transaction, self._list, guild)

    async def run(self, snapshot, plugin="inventory"):
        guild = snapshot.guild_id
        inspect = self.plugins[plugin]
        items = tuple(LayoutItem(r.kind, r.name, r.parent, r.managed) for r in snapshot.resources)
        identifier = await asyncio.to_thread(self._transaction, self._claim, guild, plugin, time.time())
        try:
            output = await asyncio.wait_for(asyncio.to_thread(inspect, items), timeout=10)
            encoded = json.dumps(output, allow_nan=False)
            if not isinstance(output, dict) or len(encoded) > 16000:
                raise ValueError("Invalid inspection result.")
        except (Exception, asyncio.CancelledError):
            await asyncio.to_thread(self._transaction, self._finish, guild, identifier, "failed", None)
            raise
        await asyncio.to_thread(self._transaction, self._finish, guild, identifier, "complete", encoded)
        return {"id": identifier, "result": output}
