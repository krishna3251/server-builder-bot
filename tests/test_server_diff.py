"""Offline guild simulation. No Discord client or external services."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.builder_tools import BuilderTools
from services.server_diff import Snapshot, Status, compare
from services.json_builder import build_server, _build_server_unlocked
from services.template_service import parse_plan


def minimal():
    return parse_plan(Path("examples/minimal-server.json").read_text(encoding="utf-8"))


def fake_guild():
    guild = MagicMock(spec=discord.Guild, id=10, roles=[], channels=[], bitrate_limit=96000)
    guild.name = "My Community"
    guild.default_role = MagicMock(id=guild.id)
    guild.me = MagicMock(id=20, guild_permissions=discord.Permissions.all())

    def create(kind):
        def add(**kwargs):
            resource = MagicMock(id=100 + len(guild.roles) + len(guild.channels))
            resource.name = kwargs.pop("name")
            if kind == "role":
                resource.managed = False
                guild.roles.append(resource)
            else:
                resource.type = discord.ChannelType[kind]
                resource.category_id = getattr(kwargs.pop("category", None), "id", None)
                guild.channels.append(resource)
            for key, value in kwargs.items():
                setattr(resource, key, value)
            return resource
        return AsyncMock(side_effect=add)

    guild.create_role = create("role")
    guild.create_category = create("category")
    guild.create_text_channel = create("text")
    guild.create_voice_channel = create("voice")
    return guild


class RepeatedBuildTests(unittest.IsolatedAsyncioTestCase):
    async def test_replay_has_no_writes(self):
        guild = fake_guild()
        await build_server(guild, minimal())
        guild.reset_mock()
        logs, roles = await build_server(guild, minimal())
        self.assertIn("No server changes", logs[0])
        self.assertFalse(roles)
        self.assertEqual(guild.method_calls, [])
        self.assertEqual([r.name for r in guild.roles], ["Member"])
        self.assertEqual([c.name for c in guild.channels], ["COMMUNITY", "general", "Lounge"])


class ComparisonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.guild = fake_guild()
        self.plan = minimal()
        await build_server(self.guild, self.plan)

    def report(self, **kwargs):
        return compare(Snapshot.capture(self.guild), self.plan, **kwargs)

    async def test_exact_snapshot_is_detached_and_has_no_changes(self):
        snapshot = Snapshot.capture(self.guild)
        self.guild.channels.pop()
        self.assertEqual(compare(snapshot, self.plan).counts, {Status.KEEP: 4})
        self.assertEqual(self.report().counts, {Status.KEEP: 3, Status.CREATE: 1})

    async def test_other_parent_does_not_match(self):
        await self.guild.create_category(name="Other", overwrites={})
        await self.guild.create_text_channel(name="general", category=self.guild.channels[-1],
                                             topic="", nsfw=False, slowmode_delay=0, overwrites={})
        self.assertEqual(self.report().counts, {Status.KEEP: 4, Status.UNRELATED: 2})
        self.guild.channels.pop(1)
        self.assertEqual(self.report().counts, {Status.KEEP: 3, Status.CREATE: 1, Status.UNRELATED: 2})

    async def test_duplicate_build_is_ambiguous_including_children(self):
        await _build_server_unlocked(self.guild, self.plan)
        self.assertEqual(self.report().counts[Status.CONFLICT], 4)

    async def test_incompatible_channel_and_duplicate_names(self):
        self.plan["categories"][0]["channels"][0]["type"] = "voice"
        self.assertIn("Existing type", self.report().findings[2].reason)
        self.guild.channels[2].name = "GENERAL"
        self.assertIn("share this name", self.report().findings[2].reason)

    async def test_duplicate_rendered_plan_names(self):
        self.plan["roles"].append({"name": "MEMBER"})
        self.assertEqual(self.report().counts[Status.CONFLICT], 2)

    async def test_missing_parent_and_stale_mapping(self):
        self.guild.channels.pop(0)
        self.assertIn("Parent category", self.report().findings[2].reason)
        ids = {json.dumps(["category", None, "COMMUNITY"]): 999}
        self.assertEqual(self.report(saved_ids=ids).counts[Status.CONFLICT], 3)

    async def test_id_tracks_external_rename_and_rejects_wrong_parent(self):
        channel = self.guild.channels[1]
        channel.name = "staff"
        ids = {json.dumps(["text", "COMMUNITY", "general"]): channel.id}
        self.assertEqual(self.report().counts[Status.CREATE], 1)
        item = self.report(saved_ids=ids).findings[2]
        self.assertEqual(item.status, Status.REVIEW)
        self.assertIn("rename from staff", item.reason)
        channel.category_id = None
        self.assertEqual(self.report(saved_ids=ids).findings[2].status, Status.CONFLICT)

    async def test_managed_elevated_and_changed_permissions(self):
        role = self.guild.roles[0]
        role.managed = True
        self.assertEqual(self.report().findings[0].status, Status.CONFLICT)
        role.managed = False
        role.permissions.administrator = True
        self.assertIn("administrator", self.report().findings[0].reason)
        role.permissions = discord.Permissions.none()
        self.assertEqual(self.report().findings[0].status, Status.REVIEW)

    async def test_conflicting_role_blocks_dependent_access(self):
        self.guild.roles[0].managed = True
        self.plan["categories"][0]["permission_overwrites"] = [{"role": "Member", "allow": ["connect"]}]
        self.assertEqual(self.report().counts[Status.CONFLICT], 4)

    async def test_styled_build_and_merged_overwrites(self):
        self.guild = fake_guild()
        self.plan.update(font="bold", role_font="italic", server_font="script")
        category = self.plan["categories"][0]
        category["permission_overwrites"] = [{"role": "Member", "deny": ["send_messages", "connect"]}]
        category["channels"][0]["permission_overwrites"] = [{"role": "Member", "allow": ["send_messages"]}]
        await build_server(self.guild, self.plan)
        self.guild.name = self.guild.edit.await_args.kwargs["name"]
        self.assertEqual(self.report().counts, {Status.KEEP: 4})
        channel = self.guild.channels[1]
        channel.overwrites[self.guild.roles[0]].connect = True
        self.assertIn("access rules", self.report().findings[2].reason)
        self.guild.channels[2].overwrites[self.guild.default_role] = discord.PermissionOverwrite(view_channel=True)
        self.assertEqual(self.report().counts[Status.REVIEW], 2)

    async def test_rename_settings_and_side_effects(self):
        self.guild.name = "Old"
        self.guild.channels[2].user_limit = 10
        self.plan["roles"].append({"name": "Owner", "permissions": ["administrator"]})
        report = self.report()
        self.assertEqual(report.counts[Status.REVIEW], 2)
        for word in ("administrator", "requester", "Mass assignment", "Cleanup"):
            self.assertIn(word, " ".join(report.warnings))

    async def test_manager_supports_forum_and_stage_without_custom_styling(self):
        self.plan = {"font": "bold", "categories": [{"name": "COMMUNITY", "channels": [
            {"name": "general", "type": "forum"}, {"name": "Lounge", "type": "stage"}]}]}
        for resource in self.guild.channels:
            resource.overwrites = {}
        self.guild.channels[1].type = discord.ChannelType.forum
        self.guild.channels[1].topic = None
        self.guild.channels[1].slowmode_delay = 0
        self.guild.channels[2].type = discord.ChannelType.stage_voice
        self.guild.channels[2].nsfw = False
        self.assertEqual(self.report(manager=True).counts, {Status.KEEP: 3, Status.UNRELATED: 1})
        with self.assertRaises(ValueError):
            self.report()

    async def test_invalid_inputs_and_thread_limitations(self):
        snapshot = Snapshot.capture(self.guild)
        for invalid in ({}, {"roles": [42]}, {"roles": [{"name": "@everyone"}]}):
            for manager in (True, False):
                with self.assertRaises(ValueError):
                    compare(snapshot, invalid, manager=manager)
        self.plan["categories"][0]["channels"][0]["threads"] = [{"name": "intro"}]
        self.assertIn("threads", " ".join(self.report().warnings))
        with self.assertRaises(ValueError):
            self.report(manager=True)


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = BuilderTools(None)
        self.guild = fake_guild()
        self.actor = SimpleNamespace(id=1, guild_permissions=discord.Permissions.all())
        self.interaction = SimpleNamespace(
            guild=self.guild, guild_id=self.guild.id, user=self.actor, permissions=discord.Permissions.all(),
            response=SimpleNamespace(is_done=lambda: False, defer=AsyncMock(),
                                     send_message=AsyncMock(), edit_message=AsyncMock()))
        self.cog.settings.update = AsyncMock()

    async def run_command(self, **kwargs):
        await BuilderTools.server_diff.callback(self.cog, self.interaction, **kwargs)
        self.interaction.response.defer.assert_awaited_with(ephemeral=True, thinking=True)
        return self.interaction.response.send_message.await_args

    async def test_non_admin_denied_before_file_read(self):
        self.actor.guild_permissions = discord.Permissions.none()
        file = SimpleNamespace(read=AsyncMock())
        reply = await self.run_command(json_file=file)
        self.assertIn("administrators", reply.kwargs["content"])
        file.read.assert_not_awaited()

    async def test_private_navigation_export_and_permission_recheck_without_writes(self):
        plan = {"roles": [{"name": "role_" + str(i) + "x" * 90} for i in range(40)]}
        self.cog.settings.records["10"] = {"last_build": plan}
        reply = await self.run_command()
        self.assertTrue(reply.kwargs["ephemeral"])
        view = reply.kwargs["view"]
        self.assertEqual({b.label for b in view.children}, {"Previous", "Next", "Download report"})
        self.assertTrue(await view.interaction_check(self.interaction))
        await view.next_page.callback(self.interaction)
        self.assertEqual(view.index, 1)
        await view.previous.callback(self.interaction)
        self.assertEqual(view.index, 0)
        await view.download.callback(self.interaction)
        sent = self.interaction.response.send_message.await_args.kwargs
        self.assertTrue(sent["ephemeral"])
        self.assertIn(b"role_39", sent["file"].fp.read())
        self.actor.id = 2
        self.assertFalse(await view.interaction_check(self.interaction))
        self.actor.id = 1
        self.interaction.guild_id = 11
        self.assertFalse(await view.interaction_check(self.interaction))
        self.interaction.guild_id = 10
        self.actor.guild_permissions = discord.Permissions.none()
        self.assertFalse(await view.interaction_check(self.interaction))
        self.assertEqual(self.guild.mock_calls, [])
        self.cog.settings.update.assert_not_awaited()

    async def test_populated_preview_does_not_mutate_resources(self):
        await build_server(self.guild, minimal())
        self.guild.reset_mock()
        for resource in self.guild.roles + self.guild.channels:
            resource.reset_mock()
        reply = await self.run_command(json_text=json.dumps(minimal()))
        self.assertIn("Keep 4", reply.kwargs["embed"].description)
        for resource in [self.guild, *self.guild.roles, *self.guild.channels]:
            self.assertEqual(resource.method_calls, [])
        self.cog.settings.update.assert_not_awaited()

    async def test_saved_ids_are_guild_scoped_and_plan_ids_ignored(self):
        plan = minimal()
        plan["resource_ids"] = {json.dumps(["role", None, "Member"]): 999}
        self.cog.settings.records["11"] = plan
        reply = await self.run_command(json_text=json.dumps(plan))
        self.assertIn("Create 4", reply.kwargs["embed"].description)
        self.cog.settings.records["10"] = {"resource_ids": plan["resource_ids"]}
        reply = await self.run_command(json_text=json.dumps(plan))
        self.assertIn("Conflict 1", reply.kwargs["embed"].description)

    async def test_bad_input_is_private_and_manager_file_is_supported(self):
        reply = await self.run_command(json_text="{")
        self.assertTrue(reply.kwargs["ephemeral"])
        self.assertNotIn("view", reply.kwargs)
        raw = b'{"categories":[{"name":"Info","channels":[{"type":"forum","name":"help"}]}]}'
        file = SimpleNamespace(filename="test.json", size=len(raw), read=AsyncMock(return_value=raw))
        reply = await self.run_command(json_file=file, manager=True)
        self.assertIn("Create 2", reply.kwargs["embed"].description)


class AccessDeltaTests(unittest.TestCase):
    def test_unchanged_bits_do_not_appear_in_access_changes(self):
        from services.server_diff import _access_changes
        old = discord.Permissions(send_messages=True)
        new = discord.Permissions(send_messages=True, manage_channels=True)
        message = _access_changes({(10, old.value, 0)}, {(10, new.value, 0)})
        self.assertIn("manage channels", message)
        self.assertNotIn("send messages", message)
