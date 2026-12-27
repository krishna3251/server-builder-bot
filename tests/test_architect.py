import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from engines.builder.schema import schema_validator
from server_builder_plans import TITLES, catalog_plan, parse_plan
from services.architect import explain_view, propose


class ArchitectTests(unittest.IsolatedAsyncioTestCase):
    def test_bundled_layouts_match_the_published_catalog(self):
        for key in TITLES:
            with self.subTest(key=key):
                self.assertEqual(catalog_plan(key), parse_plan(
                    Path(f"examples/{key}-server.json").read_text(encoding="utf-8")))
        for version in [0, True, 2, "1"]:
            with self.assertRaises(ValueError):
                parse_plan(json.dumps({"schema_version": version, "roles": [{"name": "R"}]}))
        with self.assertRaises(ValueError):
            catalog_plan("../.env")

    async def test_hinglish_and_english_use_same_plan_without_provider(self):
        with patch("services.architect.intelligence_planner.plan_request") as ai:
            a = await propose(None, None, "ek voice channel lounge banao")
            b = await propose(None, None, "create voice channel lounge")
            self.assertEqual(a, b)
            esports, source, _ = await propose(None, None, "Valorant ka server bana do")
            self.assertEqual(source, "LOCAL")
            self.assertEqual(esports["server_name"], "Cench HQ")
            self.assertFalse(schema_validator.check_security(esports))
            self.assertEqual(esports["categories"][1]["permission_overwrites"][0]["deny"], ["view_channel"])
            ai.assert_not_awaited()

    async def test_provider_failure_returns_reduced_local_template(self):
        with patch("services.ai_service.get_ai_response", new_callable=AsyncMock, side_effect=TimeoutError):
            draft, tier, warnings = await propose(None, SimpleNamespace(id=2), "gaming server", True)
        self.assertTrue(warnings)
        self.assertNotEqual(tier, "AI_PLANNER")
        self.assertFalse(schema_validator.check_security(draft))

    async def test_visibility_uses_actual_overwrite_only_for_current_server(self):
        guild = SimpleNamespace(id=10, owner_id=100)
        target = SimpleNamespace(id=20, guild=guild, roles=[])
        channel = SimpleNamespace(guild=guild, permissions_for=lambda _: discord.Permissions.none(),
                                  overwrites_for=lambda _: discord.PermissionOverwrite(view_channel=False))
        status, reason = await explain_view(guild, channel, target, True)
        self.assertEqual(status, "Denied")
        self.assertIn("Member overwrite", reason)
        self.assertIn("check karo", reason)
        with self.assertRaises(ValueError):
            await explain_view(SimpleNamespace(id=11), channel, target)

    async def test_failed_provider_preserves_single_channel_intent(self):
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            draft, source, warnings = await propose(None, SimpleNamespace(id=1), "channel scrims banao", True)
            self.assertEqual(source, "LOCAL")
            self.assertTrue(warnings)
            self.assertEqual(draft, (await propose(None, None, "create channel scrims"))[0])
            with self.assertRaises(ValueError):
                await propose(None, SimpleNamespace(id=1), "unclear brief", True)

    async def test_offline_planner_keeps_named_category_and_channel(self):
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            for brief, category, room in [
                ("create category named Events", "events", "general"),
                ("add voice channel called Team Lounge", "CHANNELS", "team-lounge"),
            ]:
                with self.subTest(brief=brief):
                    draft, source, warnings = await propose(None, SimpleNamespace(id=1), brief, True)
                    self.assertEqual(source, "RULE_BASED")
                    self.assertTrue(warnings)
                    self.assertEqual(len(draft["categories"]), 1)
                    cat = draft["categories"][0]
                    self.assertEqual(cat["name"], category)
                    self.assertEqual([ch["name"] for ch in cat["channels"]], [room])

    async def test_offline_template_is_explicit_and_reduced(self):
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            actor = SimpleNamespace(id=1)
            draft, source, warnings = await propose(None, actor, "setup a gaming server", True)
            self.assertEqual(source, "TEMPLATE_PRESET")
            self.assertTrue(warnings)
            self.assertFalse(schema_validator.check_security(draft))
            self.assertNotIn("auto_assign", draft)
            professional, _, _ = await propose(None, actor, "setup a professional server", True)
            self.assertEqual(professional, (await propose(None, actor, "business server"))[0])
            for brief in ["analyze my server", "change channel settings", "create channel named gaming-server lobby",
                          "in my gaming server add channel scrims"]:
                with self.subTest(brief=brief), self.assertRaises(ValueError):
                    await propose(None, actor, brief, True)

    async def test_offline_channel_preserves_posting_and_visibility_limits(self):
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            for name, denied in [("announcements", "send_messages"), ("mod-chat", "view_channel")]:
                draft, _, _ = await propose(None, SimpleNamespace(id=1), f"create channel {name}", True)
                rule = draft["categories"][0]["permission_overwrites"][0]
                self.assertEqual(rule["role"], "@everyone")
                self.assertIn(denied, rule["deny"])

    async def test_channel_intent_beats_template_keywords(self):
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            draft, source, _ = await propose(None, SimpleNamespace(id=1), "create channel gaming-server", True)
            self.assertEqual(source, "LOCAL")
            self.assertEqual(draft, (await propose(None, None, "create channel gaming-server"))[0])

    async def test_template_can_mention_a_single_resource(self):
        actor = SimpleNamespace(id=1)
        with patch("services.ai_service.get_ai_response", side_effect=TimeoutError):
            for topic, detail, ai in [
                ("setup a gaming server", "with a voice channel for scrims", True),
                ("Valorant server", "with a voice channel", False),
                ("Valorant server", "with a voice channel", True),
                ("study server", "with a homework category", True),
            ]:
                with self.subTest(topic=topic, detail=detail, ai=ai):
                    expected, _, _ = await propose(None, actor, topic, ai)
                    draft, _, warnings = await propose(None, actor, f"{topic} {detail}", ai)
                    self.assertEqual(draft, expected)
                    self.assertTrue(any("template" in w.lower() for w in warnings))
