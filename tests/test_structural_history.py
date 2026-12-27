import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from services.guild_settings import GuildSettings
from services.json_builder import build_server
from services.layout_sync import Approval
from services.quarantine_service import QuarantineService
from services.structural_history import History, deletion_list, reconcile, restore_preview
from test_server_diff import fake_guild, minimal


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.history = History(tmp.name, 10)
        self.settings = GuildSettings(str(Path(tmp.name) / "settings.json"))
        self.journal = QuarantineService(Path(tmp.name) / "quarantine.json")
        self.guild = fake_guild()
        self.guild.default_role.permissions = discord.Permissions.none()
        self.guild.get_channel.side_effect = lambda key: next((c for c in self.guild.channels if c.id == key), None)
        await build_server(self.guild, minimal())
        for i, item in enumerate(self.guild.roles + self.guild.channels):
            item.position = i
            item.delete = AsyncMock()
        self.guild.roles[0].is_default.return_value = False
        self.guild.roles[0].__lt__.return_value = False
        self.guild.roles[0].__ge__.return_value = True
        self.keep = self.guild.channels[1].id

    async def test_retention_private_fields_and_foreign_history(self):
        with patch("services.structural_history.LIMIT", 2):
            for _ in range(3):
                saved = await self.history.save(self.guild)
        rows = await self.history.read()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], saved)
        self.assertEqual(saved["resources"][1]["position"], 1)
        self.assertNotIn("members", saved)
        self.assertNotIn("messages", saved)
        rows[0]["guild"] = 11
        self.history.path.write_text(json.dumps(rows))
        with self.assertRaises(ValueError):
            await self.history.save(self.guild)

    async def test_restore_suggestions_are_read_only_and_ambiguous_names_block(self):
        saved = await self.history.save(self.guild)
        self.guild.channels[1].id = 700
        result = restore_preview(saved, self.guild)
        self.assertEqual(result["resources"][2]["candidate"], 700)
        self.guild.channels[2].name = "general"
        self.guild.channels[2].type = discord.ChannelType.text
        self.guild.channels[2].topic = ""
        self.guild.channels[2].nsfw = False
        self.guild.channels[2].slowmode_delay = 0
        result = restore_preview(saved, self.guild)
        self.assertEqual(result["resources"][2]["status"], "conflict")
        for item in self.guild.channels:
            item.delete.assert_not_awaited()

    async def cleanup_build(self, targets):
        schema = {"roles": [{"name": "New"}]}
        approval = Approval.capture(self.guild, schema, {}, 1, cleanup=True)
        await build_server(self.guild, schema, settings=self.settings, actor_id=1,
                           approval=approval, authorize=lambda: True, clean_existing=True,
                           quarantine=self.journal, safe_channel_id=self.keep, approved_deletions=targets)

    async def test_cleanup_refuses_unconfirmed_or_failed_backup(self):
        with self.assertRaises(ValueError):
            await self.cleanup_build(None)
        targets = deletion_list(self.guild, self.keep)
        with patch("services.structural_history.write_json_atomic", side_effect=OSError):
            with self.assertRaises(OSError):
                await self.cleanup_build(targets)
        with patch("services.structural_history.write_json_atomic", new_callable=AsyncMock):
            with self.assertRaisesRegex(ValueError, "readback"):
                await self.cleanup_build(targets)
        for item in self.guild.channels:
            item.delete.assert_not_awaited()

    async def test_backup_before_cleanup_and_protected_resources(self):
        await self.cleanup_build(deletion_list(self.guild, self.keep))
        self.assertEqual(len(await self.history.read()), 1)
        self.guild.channels[0].delete.assert_awaited_once()
        self.guild.channels[1].delete.assert_not_awaited()
        self.guild.roles[0].delete.assert_not_awaited()
        self.assertEqual(self.settings.get(10)["build_status"], "complete")

    async def test_second_click_requires_separate_button(self):
        from cogs.server_builder import CustomBuildConfirmView, ServerBuilderCog
        from test_command_workflows import FakeInteraction
        interaction = FakeInteraction()
        interaction.guild = self.guild
        interaction.user.guild_permissions = discord.Permissions.all()
        cog = ServerBuilderCog(SimpleNamespace(get_cog=lambda _: SimpleNamespace(settings=self.settings)))
        view = CustomBuildConfirmView(cog, minimal(), guild=self.guild, clean_existing=True,
                                      owner_id=1, command_channel_id=self.keep)
        with patch.object(cog, "_execute_custom_build", new_callable=AsyncMock) as execute:
            await view.confirm.callback(interaction)
            await view.confirm.callback(interaction)
            execute.assert_not_awaited()
            await view.final_button.callback(interaction)
            execute.assert_awaited_once()

    async def test_interrupted_build_blocks_retry_across_restart(self):
        self.guild.create_category.side_effect = RuntimeError("network")
        schema = {"roles": [{"name": "New"}], "categories": [{"name": "Other"}]}
        with self.assertRaises(RuntimeError):
            await build_server(self.guild, schema, settings=self.settings)
        restarted = GuildSettings(self.settings.filename)
        await restarted.load()
        report = reconcile(self.guild, restarted.get(10))
        self.assertEqual(report["status"], "pending")
        self.assertEqual(len(report["observed"]), 1)
        self.guild.reset_mock()
        with self.assertRaisesRegex(ValueError, "interrupted"):
            await build_server(self.guild, schema, settings=restarted)
        self.guild.create_role.assert_not_awaited()

    async def test_announcement_settings_and_changed_topic(self):
        news = self.guild.channels[1]
        news.type = discord.ChannelType.news
        news.topic, news.slowmode_delay, news.nsfw = "Releases", 10, True
        saved = await self.history.save(self.guild)
        self.assertEqual(saved["resources"][2]["settings"], {"topic": "Releases", "slowmode": 10, "NSFW": True})
        news.topic = "Updates"
        self.assertIn("review", restore_preview(saved, self.guild)["resources"][2]["status"])

    async def test_restore_cannot_reuse_another_recorded_id(self):
        saved = await self.history.save(self.guild)
        channel = self.guild.channels.pop(1)
        channel.id = self.guild.channels[1].id
        self.guild.channels[1] = channel
        report = restore_preview(saved, self.guild)["resources"]
        self.assertIsNone(report[2]["candidate"])
        self.assertEqual(report[3]["candidate"], channel.id)

    async def test_cleanup_stops_before_deletion_on_normalized_duplicate(self):
        schema = {"categories": [{"name": "Test", "channels": [{"name": "Role Info"}, {"name": "role-info"}]}]}
        approval = Approval.capture(self.guild, schema, {}, 1, cleanup=True)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            await build_server(self.guild, schema, settings=self.settings, actor_id=1, approval=approval,
                               authorize=lambda: True, clean_existing=True, quarantine=self.journal,
                               safe_channel_id=self.keep, approved_deletions=deletion_list(self.guild, self.keep))
        self.assertEqual(self.settings.get(10), {})
        for item in self.guild.channels:
            item.delete.assert_not_awaited()
