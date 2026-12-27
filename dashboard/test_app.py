import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import discord
from fastapi.testclient import TestClient

from dashboard.app import create_app


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "history").mkdir()
        view = discord.Permissions(view_channel=True).value
        snapshot = {"version": 1, "guild": 10, "timestamp": "now", "everyone_permissions": view,
                    "resources": [
                        {"id": 123456789012345678, "kind": "role", "name": "Staff", "settings": {"permissions": 0},
                         "position": 1, "parent": None, "access": []},
                        {"id": 20, "kind": "text", "name": "staff", "position": 1, "parent": None,
                         "access": [[10, 0, view], [123456789012345678, view, 0], [42, 0, view]]}]}
        (self.root / "history/10.json").write_text(json.dumps([snapshot]))
        self.provider = Mock()
        self.provider.login.side_effect = lambda state: "/start?state=" + state
        self.provider.exchange = AsyncMock(return_value=("synthetic", 300))
        self.provider.guilds = AsyncMock(return_value=[{"id": "10", "name": "Mock", "permissions": "8"}])
        self.client = TestClient(create_app(self.provider, self.root), base_url="https://testserver",
                                 follow_redirects=False)
        self.addCleanup(self.client.close)

    def login(self):
        state = self.client.get("/login").headers["location"].split("=")[1]
        path = f"/callback?state={state}&code=mock"
        self.assertEqual(self.client.get(path).status_code, 303)
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_isolation_revocation_and_logout(self):
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)
        self.client.get("/login")
        self.assertEqual(self.client.get("/callback?state=bad&code=bad").status_code, 403)
        self.provider.exchange.assert_not_awaited()
        self.login()
        self.assertEqual(self.client.get("/api/guilds/12").status_code, 403)
        data = self.client.get("/api/guilds/10")
        self.assertEqual(data.json()["resources"][0]["id"], "123456789012345678")
        self.assertNotIn("access", data.text)
        self.assertEqual(data.headers["cache-control"], "no-store")
        self.provider.guilds.return_value = []
        for suffix in ("", "/simulate?channel=20", "/progress"):
            self.assertEqual(self.client.get("/api/guilds/10" + suffix).status_code, 403)
        self.client.post("/logout")
        self.assertEqual(self.client.get("/api/guilds").status_code, 401)

    def test_role_overrides_and_draft_validation(self):
        self.login()
        path = "/api/guilds/10/simulate?channel=20"
        self.assertFalse(self.client.get(path).json()["view"])
        self.assertTrue(self.client.get(path + "&roles=123456789012345678").json()["view"])
        self.assertEqual(self.client.get(path + "&roles=42").status_code, 400)
        self.assertEqual(self.client.post("/api/validate", json={}).status_code, 400)
        self.assertEqual(self.client.post("/api/validate", content=b"x" * 256001).status_code, 413)
        data = self.client.get("/api/catalog/esports").json()
        self.assertEqual(self.client.post("/api/validate", json=data).json(), data)

    def test_text_channels_do_not_offer_voice_and_invalid_drafts_are_rejected(self):
        self.login()
        source = self.root / "history/10.json"
        snapshot = json.loads(source.read_text())
        snapshot[0]["everyone_permissions"] = discord.Permissions.all().value
        source.write_text(json.dumps(snapshot))
        self.assertFalse(self.client.get("/api/guilds/10/simulate?channel=20").json()["connect"])
        for body in (br'{"roles":[{"name":"test"}],"extra":NaN}', br'{"roles":[{"name":"\ud800"}]}'):
            self.assertEqual(self.client.post("/api/validate", content=body).status_code, 400)
