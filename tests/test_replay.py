"""Release evidence from synthetic guilds only."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server_builder_plans import TITLES, catalog_plan
from services.guild_settings import GuildSettings
from services.json_builder import build_server
from test_server_diff import fake_guild


class CatalogReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_layout_replays_after_restart_without_server_or_storage_writes(self):
        with tempfile.TemporaryDirectory() as root:
            for key in TITLES:
                with self.subTest(layout=key):
                    guild = fake_guild()
                    settings = GuildSettings(str(Path(root) / f"{key}.json"))
                    schema = catalog_plan(key)
                    await build_server(guild, schema, settings=settings)
                    if guild.edit.await_args:
                        guild.name = guild.edit.await_args.kwargs["name"]
                    reopened = GuildSettings(settings.filename)
                    await reopened.load()
                    guild.reset_mock()
                    created_text = set()
                    finalize = AsyncMock()
                    with patch.object(reopened, "update", new_callable=AsyncMock) as writes:
                        logs, assignments = await build_server(guild, schema, created_channel_ids=created_text,
                                                               settings=reopened, finalize=finalize)
                        writes.assert_not_awaited()
                    finalize.assert_not_awaited()
                    self.assertIn("No server changes", logs[0])
                    self.assertEqual(assignments, {})
                    self.assertEqual(created_text, set())
                    for operation in (guild.edit, guild.create_role, guild.create_category,
                                      guild.create_text_channel, guild.create_voice_channel):
                        operation.assert_not_awaited()

    async def test_finalization_runs_once_and_reports_partial_completion(self):
        with tempfile.TemporaryDirectory() as root:
            settings = GuildSettings(str(Path(root) / "state.json"))
            guild = fake_guild()
            schema = catalog_plan("minimal")
            finalize = AsyncMock(return_value=(["Missed assignment"], True))
            logs, _ = await build_server(guild, schema, settings=settings, finalize=finalize)
            self.assertIn("Missed assignment", logs)
            self.assertEqual(settings.get(guild.id)["build_status"], "partial")
            await build_server(guild, schema, settings=settings, finalize=finalize)
            finalize.assert_awaited_once()

    async def test_failed_finalization_blocks_retry_without_repeating_effects(self):
        with tempfile.TemporaryDirectory() as root:
            settings = GuildSettings(str(Path(root) / "state.json"))
            guild = fake_guild()
            schema = catalog_plan("minimal")
            finalize = AsyncMock(side_effect=RuntimeError("interrupted"))
            with self.assertRaises(RuntimeError):
                await build_server(guild, schema, settings=settings, finalize=finalize)
            with self.assertRaisesRegex(ValueError, "interrupted"):
                await build_server(guild, schema, settings=settings, finalize=finalize)
            finalize.assert_awaited_once()
