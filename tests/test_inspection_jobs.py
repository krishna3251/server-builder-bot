import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from services.inspection_jobs import Inspections
from services.server_diff import Resource, Snapshot


def layout(guild):
    return Snapshot(guild, "Community", 2, 96000, (
        Resource(10, "text", "General", 5, ()), Resource(11, "text", "general", 5, ()),
        Resource(12, "text", "General", 7, ())))


class JobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "jobs.sqlite"
        self.store = Inspections(self.path)

    async def test_two_workers_isolate_guilds_and_discard_stale_results(self):
        now = time.time()
        first = self.store._transaction(self.store._claim, 1, "inventory", now)
        worker = Inspections(self.path)
        with self.assertRaisesRegex(ValueError, "already"):
            await worker.run(layout(1))
        result = await worker.run(layout(2))
        self.assertEqual(result["result"]["duplicate_groups"], 1)
        self.assertEqual((await worker.history(1))[0]["status"], "running")
        worker._transaction(worker._claim, 1, "inventory", now + 61)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.store._transaction(self.store._finish, 1, first, "complete", "{}")
        self.assertEqual((await worker.history(1))[1]["status"], "interrupted")
        self.assertEqual(len(await worker.history(2)), 1)

    async def test_simultaneous_guilds_and_failure_are_independent(self):
        broken = Inspections(self.path, {"bad": lambda _: 1 / 0})
        with self.assertRaises(ZeroDivisionError):
            await broken.run(layout(10), "bad")
        self.assertEqual((await self.store.history(10))[0]["status"], "failed")
        results = await asyncio.gather(*(self.store.run(layout(guild)) for guild in range(10, 16)))
        self.assertEqual(len({r["id"] for r in results}), 6)
        self.assertEqual(await self.store.history(50), [])

    async def test_shared_rate_budget(self):
        now = time.time()
        for key in range(20):
            self.store._transaction(self.store._claim, key, "inventory", now)
        with self.assertRaisesRegex(ValueError, "limit"):
            await Inspections(self.path).run(layout(50))

    async def test_expired_job_needs_no_replacement_worker(self):
        ident = self.store._transaction(self.store._claim, 7, "inventory", time.time() - 61)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.store._transaction(self.store._finish, 7, ident, "complete", "{}")
        job = (await Inspections(self.path).history(7))[0]
        self.assertEqual(job["status"], "interrupted")
        self.assertIsNone(job["result"])
