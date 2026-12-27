"""Optional SQL store for builder settings. Migrations never replace mismatched rows."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path

from services.guild_settings import GuildSettings


class BuilderDatabase:
    def __init__(self, url):
        self.url = url
        self.local = url.startswith("sqlite:///")
        if not self.local and not url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Unsupported builder database.")
        self.param = "?" if self.local else "%s"

    def connect(self):
        if self.local:
            return sqlite3.connect(self.url[len("sqlite:///"):], timeout=5)
        import psycopg
        return psycopg.connect(self.url, connect_timeout=5)

    def load(self):
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS builder_settings_v1 "
                       "(guild_id BIGINT PRIMARY KEY, payload TEXT NOT NULL, revision BIGINT NOT NULL)")
            result = {}
            for guild, payload, revision in db.execute("SELECT guild_id,payload,revision FROM builder_settings_v1"):
                row = json.loads(payload)
                if not isinstance(row, dict):
                    raise ValueError("Invalid builder settings.")
                result[str(guild)] = (row, revision)
            return result

    def save(self, key, record, expected):
        payload = json.dumps(record, ensure_ascii=False, allow_nan=False)
        p = self.param
        with closing(self.connect()) as db, db:
            if expected == 0:
                cursor = db.execute(f"INSERT INTO builder_settings_v1 VALUES ({p},{p},1) "
                                    "ON CONFLICT(guild_id) DO NOTHING", (int(key), payload))
            else:
                cursor = db.execute(f"UPDATE builder_settings_v1 SET payload={p},revision=revision+1 "
                                    f"WHERE guild_id={p} AND revision={p}", (payload, int(key), expected))
            if cursor.rowcount != 1:
                raise ValueError("Builder settings changed. Reload before proceeding.")
        return expected + 1

    def migrate(self, source, *, apply=False):
        records = json.loads(Path(source).read_text(encoding="utf-8"))
        if not isinstance(records, dict) or any(
            not key.isdecimal() or str(int(key)) != key or not 0 < int(key) < 2**63
            or not isinstance(record, dict) for key, record in records.items()
        ):
            raise ValueError("Invalid guild settings export.")
        # Reject non-finite numbers and unencodable strings before the first insert.
        json.dumps(records, ensure_ascii=False, allow_nan=False).encode("utf-8")
        existing = self.load()
        if any(key in existing and existing[key][0] != row for key, row in records.items()):
            raise ValueError("Conflicting destination. No existing records were replaced.")
        todo = [key for key in records if key not in existing]
        if apply:
            for key in todo:
                self.save(key, records[key], 0)
            after = self.load()
            if any(after[key][0] != row for key, row in records.items()):
                raise ValueError("Migration verification failed.")
        return len(todo)


class DatabaseSettings(GuildSettings):
    def __init__(self, filename, url):
        super().__init__(filename)
        self.db = BuilderDatabase(url)
        self.revisions = {}

    async def load(self):
        async with self.lock:
            rows = await asyncio.to_thread(self.db.load)
            if self.filename.exists():
                local = json.loads(await asyncio.to_thread(self.filename.read_text, encoding="utf-8"))
                if not isinstance(local, dict) or not local.keys() <= rows.keys():
                    raise ValueError("Migrate existing builder settings before enabling SQL.")
            self.records = {k: v[0] for k, v in rows.items()}
            self.revisions = {k: v[1] for k, v in rows.items()}

    async def update(self, guild_id, **changes):
        async with self.lock:
            key = str(guild_id)
            row = {**self.records.get(key, {}), **changes}

            async def commit():
                revision = await asyncio.to_thread(self.db.save, key, row, self.revisions.get(key, 0))
                self.revisions[key] = revision
                self.records[key] = row

            task = asyncio.create_task(commit())
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise

    @asynccontextmanager
    async def reservation(self, guild_id):
        if self.db.local:
            yield
            return
        # Session lock is released on disconnect, even if this process stops.
        import psycopg
        async with await psycopg.AsyncConnection.connect(self.db.url, autocommit=True, connect_timeout=5) as db:
            cursor = await db.execute("SELECT pg_try_advisory_lock(%s)", (guild_id,))
            if not (await cursor.fetchone())[0]:
                raise RuntimeError("Another process is building this server.")
            await self.load()
            yield


@asynccontextmanager
async def shared_reservation(settings, guild_id):
    if isinstance(settings, DatabaseSettings):
        async with settings.reservation(guild_id):
            yield
    else:
        yield
