import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from cogs.server_builder import TEMPLATES
from core.context import ExecutionContext
from core.engine import DamuEngine
from engines.builder.planner import builder_planner
from engines.builder.schema import schema_validator
from services.guild_settings import GuildSettings
from services.json_builder import build_server
from services.layout_sync import Approval, reduced_permissions
from test_command_workflows import FakeInteraction
from test_server_diff import fake_guild, minimal


class SyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = GuildSettings(str(Path(folder.name) / "settings.json"))
        self.guild = fake_guild()
        self.guild.get_channel.side_effect = lambda key: next((c for c in self.guild.channels if c.id == key), None)
        self.guild.get_role.side_effect = lambda key: next((r for r in self.guild.roles if r.id == key), None)
        self.actor = SimpleNamespace(id=1, guild_permissions=discord.Permissions.all())
        self.plan = minimal()

    async def test_restart_replay_and_add_only_missing_child(self):
        await build_server(self.guild, self.plan, settings=self.settings)
        settings = GuildSettings(self.settings.filename)
        await settings.load()
        self.assertEqual(len(settings.get(10)["resource_ids"]), 4)
        self.guild.reset_mock()
        with patch.object(settings, "update", new_callable=AsyncMock) as write:
            await build_server(self.guild, self.plan, settings=settings)
            write.assert_not_awaited()
        self.guild.create_role.assert_not_awaited()
        self.guild.create_category.assert_not_awaited()
        self.guild.create_text_channel.assert_not_awaited()
        self.plan["categories"][0]["channels"].append({"name": "extra"})
        await build_server(self.guild, self.plan, settings=settings)
        self.guild.create_text_channel.assert_awaited_once()
        self.assertIs(self.guild.create_text_channel.await_args.kwargs["category"], self.guild.channels[0])
        self.guild.create_category.assert_not_awaited()

    async def test_conflicts_and_unauthorized_access_block_before_writes(self):
        await build_server(self.guild, self.plan)
        self.guild.reset_mock()
        self.plan["categories"].append({"name": "Private", "permission_overwrites": [
            {"role": "Member", "allow": ["view_channel"]}]})
        with self.assertRaisesRegex(ValueError, "unverified"):
            await build_server(self.guild, self.plan)
        self.guild.roles[0].managed = True
        with self.assertRaisesRegex(ValueError, "manages"):
            await build_server(self.guild, self.plan)
        self.guild.create_category.assert_not_awaited()

    async def test_expiry_actor_schema_live_drift_and_permission_loss(self):
        approval = Approval.capture(self.guild, self.plan, {}, 1)
        for key in ("actor", "schema", "expired", "live", "revoked"):
            schema = dict(self.plan, server_name="Changed") if key == "schema" else self.plan
            self.guild.name = "Changed" if key == "live" else "My Community"
            with self.subTest(key=key), self.assertRaises(ValueError):
                await build_server(self.guild, schema, actor_id=2 if key == "actor" else 1,
                                   approval=Approval.capture(self.guild, schema, {}, 1, timeout=-1)
                                   if key == "expired" else approval, authorize=lambda: key != "revoked")
        self.guild.edit.assert_not_awaited()
        self.guild.create_role.assert_not_awaited()

    async def test_concurrent_change_and_cancellation_release_lock(self):
        entered = asyncio.Event()

        async def wait(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.guild.create_role.side_effect = wait
        task = asyncio.create_task(build_server(self.guild, self.plan))
        await asyncio.wait_for(entered.wait(), timeout=2)
        with self.assertRaises(RuntimeError):
            await build_server(self.guild, self.plan)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await build_server(self.guild, {"categories": [{"name": "After"}]})
        self.guild.create_category.assert_awaited_once()

    async def test_manager_noop_and_tampered_action(self):
        schema = {"roles": [{"name": "Example"}]}
        ctx = ExecutionContext(self.guild, self.actor)
        engine = DamuEngine()
        plan = builder_planner.create_plan_from_schema(self.guild, self.actor, schema)
        plan.actions[0].parameters["name"] = "Other"
        self.assertFalse((await engine.execute(plan, ctx, confirmed=True)).success)
        self.guild.create_role.assert_not_awaited()
        for count in (1, 0):
            plan = builder_planner.create_plan_from_schema(self.guild, self.actor, schema)
            self.assertEqual(len(plan.actions), count)
            self.assertTrue((await engine.execute(plan, ctx, confirmed=True)).success)
        self.guild.create_role.assert_awaited_once()

    async def test_ai_false_remains_private_and_never_executes(self):
        from cogs.server_builder import ServerBuilderCog
        interaction = FakeInteraction()
        interaction.guild = self.guild
        interaction.channel_id = 23
        interaction.channel = SimpleNamespace(id=23)
        cog = ServerBuilderCog(SimpleNamespace(get_cog=lambda _: SimpleNamespace(settings=self.settings)))
        with patch("cogs.ai._rate_limited", return_value=False), patch(
                "cogs.server_builder.generate_plan", return_value=self.plan), patch.object(
                cog, "_execute_custom_build", new_callable=AsyncMock) as execute:
            await cog.generate_server.callback(cog, interaction, theme="Community", preview=False)
            interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
            view = interaction.edit_original_response.await_args.kwargs["view"]
            self.assertFalse(view.confirm.disabled)
            view.stop()
            execute.assert_not_awaited()

    async def test_reduced_presets_remove_grants_without_mutating_originals(self):
        for schema in TEMPLATES.values():
            reduced = reduced_permissions(schema)
            self.assertEqual(schema_validator.check_security(reduced), [])
            self.assertTrue(schema_validator.check_security(schema))

    async def test_impact_export_is_actor_bound_and_excludes_quarantine(self):
        import json
        from services.layout_sync import impact_report
        from services.quarantine_service import QuarantineService
        interaction = FakeInteraction()
        interaction.guild = self.guild
        interaction.user = self.actor
        self.guild.chunked = True
        self.guild.filesize_limit = 4096
        self.guild.members = [SimpleNamespace(id=i, bot=i == 2) for i in range(1, 5)]
        journal = QuarantineService(self.settings.filename.parent / "quarantine.json")
        journal.state = {"10": {"members": {"3": {}}}}
        security = SimpleNamespace(quarantine_service=journal)
        interaction.client = SimpleNamespace(get_cog=lambda name: security if name == "Security"
                                             else SimpleNamespace(settings=self.settings))
        approval = Approval.capture(self.guild, self.plan, {}, 1)
        await impact_report(interaction, approval)
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        file = interaction.edit_original_response.await_args.kwargs["attachments"][0]
        self.assertEqual(json.loads(file.fp.read())["new_role_candidates"], {"Member": ["4"]})
        interaction.user.id = 99
        await impact_report(interaction, approval)
        self.assertNotIn("attachments", interaction.edit_original_response.await_args.kwargs)
        self.guild.create_role.assert_not_awaited()

    async def test_unsupported_settings_are_never_silently_ignored(self):
        self.plan["categories"][0]["channels"][1]["topic"] = "ignored voice topic"
        with self.assertRaisesRegex(ValueError, "topic"):
            await build_server(self.guild, self.plan)
        self.guild.create_role.assert_not_awaited()

    async def test_normalized_text_names_replay_with_legacy_receipts(self):
        import json
        channels = self.plan["categories"][0]["channels"]
        channels[0]["name"] = "General Chat"
        await build_server(self.guild, self.plan, settings=self.settings)
        self.assertEqual(self.guild.channels[1].name, "general-chat")
        ids = dict(self.settings.get(10)["resource_ids"])
        key = json.dumps(["text", "COMMUNITY", "general-chat"])
        ids[json.dumps(["text", "COMMUNITY", "General Chat"])] = ids.pop(key)
        await self.settings.update(10, resource_ids=ids)
        self.guild.reset_mock()
        await build_server(self.guild, self.plan, settings=self.settings)
        self.guild.create_text_channel.assert_not_awaited()
        channels[0]["name"] = "general-chat"
        channels.append({"name": "New Room"})
        await build_server(self.guild, self.plan, settings=self.settings)
        self.guild.create_text_channel.assert_awaited_once()
        self.assertEqual(self.guild.channels[-1].name, "new-room")
        self.assertEqual(self.settings.get(10)["resource_ids"][key], self.guild.channels[1].id)

    async def test_manager_denied_preflight_does_not_create_interruption(self):
        schema = {"roles": [{"name": "Helper"}]}
        client = SimpleNamespace(get_cog=lambda _: SimpleNamespace(settings=self.settings))
        ctx = ExecutionContext(self.guild, self.actor, SimpleNamespace(client=client))
        plan = builder_planner.create_plan_from_schema(self.guild, self.actor, schema)
        self.guild.me.guild_permissions = discord.Permissions.none()
        result = await DamuEngine().execute(plan, ctx, confirmed=True)
        self.assertFalse(result.success)
        self.assertEqual(self.settings.get(10), {})
        self.guild.create_role.assert_not_awaited()

    async def test_channel_summaries_do_not_ping(self):
        from cogs.server_builder import ServerBuilderCog
        self.plan["categories"][0]["channels"][0].update(name="General Chat", topic="@everyone")
        await build_server(self.guild, self.plan)
        channel = self.guild.channels[1]
        channel.category = self.guild.channels[0]
        channel.send = AsyncMock()
        self.guild.text_channels = [channel]
        result = await ServerBuilderCog(None)._post_created_channel_summaries(
            self.guild, self.plan, "<@1>", {channel.id})
        self.assertEqual(result, (1, 0))
        self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})

    async def test_same_receipt_with_different_fonts_stops_the_build(self):
        self.plan["categories"][0]["channels"].append({"name": "General", "font": "small_caps"})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            await build_server(self.guild, self.plan, settings=self.settings)
        self.guild.create_role.assert_not_awaited()

    async def test_changed_role_stops_assignment_between_members(self):
        from cogs.server_builder import ServerBuilderCog
        cog = ServerBuilderCog(SimpleNamespace(get_cog=lambda _: SimpleNamespace(settings=self.settings)))
        members = [SimpleNamespace(id=i, bot=False, add_roles=AsyncMock()) for i in (2, 3)]
        self.guild.members = members
        interaction = SimpleNamespace(guild=self.guild, user=self.actor)
        def elevate(*args, **kwargs):
            self.guild.roles[0].permissions = discord.Permissions(manage_events=True)
        members[0].add_roles.side_effect = elevate
        with patch("cogs.server_builder.has_quarantine_record", return_value=False), patch(
                "cogs.server_builder.can_assign_role", return_value=True), patch(
                "cogs.server_builder.report_error", return_value="test") as report:
            await cog._execute_custom_build(interaction, self.plan, clean_existing=False, safe_channel_id=10,
                                            approval=Approval.capture(self.guild, self.plan, {}, 1),
                                            authorize=lambda: True, approved_deletions=None, progress_msg=AsyncMock())
        members[0].add_roles.assert_awaited_once()
        members[1].add_roles.assert_not_awaited()
        self.assertIn("assignment authority changed", str(report.call_args.args[0]))
        self.assertEqual(self.settings.get(10)["build_status"], "pending")
