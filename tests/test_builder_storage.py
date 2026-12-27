import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.builder_storage import BuilderDatabase, DatabaseSettings


class StorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "builder_tools.json"
        self.source.write_text(json.dumps({"10": {"delegates": [25]}, "20": {"delegates": []}}))
        self.url = "sqlite:///" + str(Path(folder.name) / "settings.db")
        self.db = BuilderDatabase(self.url)

    async def test_dry_run_interrupt_resume_and_restart(self):
        self.assertEqual(self.db.migrate(self.source), 2)
        self.assertEqual(self.db.load(), {})
        first = self.db.save

        def fail(key, *args):
            if key == "20":
                raise OSError
            return first(key, *args)

        with patch.object(self.db, "save", side_effect=fail), self.assertRaises(OSError):
            self.db.migrate(self.source, apply=True)
        settings = DatabaseSettings(self.source, self.url)
        with self.assertRaises(ValueError):
            await settings.load()
        self.assertEqual(self.db.migrate(self.source, apply=True), 1)
        self.assertEqual(self.db.migrate(self.source, apply=True), 0)
        await settings.load()
        await settings.update(10, build_status="pending")
        other = DatabaseSettings(self.source, self.url)
        await other.load()
        self.assertEqual(other.get(10), {"delegates": [25], "build_status": "pending"})
        self.assertEqual(other.get(20), {"delegates": []})
        with self.assertRaises(ValueError):
            self.db.migrate(self.source, apply=True)

    async def test_stale_writes_never_clobber_and_invalid_input_fails(self):
        self.db.migrate(self.source, apply=True)
        first, second = [DatabaseSettings(self.source, self.url) for _ in range(2)]
        await first.load()
        await second.load()
        await first.update(10, delegates=[])
        with self.assertRaises(ValueError):
            await second.update(10, delegates=[12])
        await second.load()
        self.assertEqual(second.get(10), {"delegates": []})
        for bad in ("{", "[]", '{"not-an-id":{}}', '{"1":[]}', '{"002":{}}'):
            self.source.write_text(bad)
            with self.assertRaises(ValueError):
                self.db.migrate(self.source, apply=True)

    async def test_bad_late_record_is_rejected_before_any_write(self):
        self.source.write_text('{"10":{}, "20":{"limit":NaN}}')
        for apply in (False, True):
            with self.assertRaises(ValueError):
                self.db.migrate(self.source, apply=apply)
            self.assertEqual(self.db.load(), {})
