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
