"""Verify the production health server and optional audio notices without Discord."""
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.startup.health_server import create_health_app, serve_health_app
from utils.logger import keep_client_log


class HostingTests(unittest.TestCase):
    def test_only_audio_dependency_notices_are_excluded(self):
        def record(message, level=logging.WARNING, name="discord.client"):
            return logging.LogRecord(name, level, "", 0, message, (), None)

        for lib in ("PyNaCl", "davey"):
            notice = f"{lib} is not installed, voice will NOT be supported"
            self.assertFalse(keep_client_log(record(notice)))
            self.assertTrue(keep_client_log(record(notice, level=logging.ERROR)))
            self.assertTrue(keep_client_log(record(notice, name="discord.gateway")))
        self.assertTrue(keep_client_log(record("Discord connection failed")))
        self.assertTrue(keep_client_log(record("Voice channel creation failed")))

    def test_serve_uses_waitress_and_leaves_flask_debug_server_off(self):
        app = create_health_app()
        with patch("core.startup.health_server.create_server") as factory, patch.object(app, "run") as dev:
            thread = serve_health_app(app, "127.0.0.1", 8123)
            thread.join(timeout=2)
            self.assertIs(factory.call_args.args[0], app)
            self.assertEqual(factory.call_args.kwargs["port"], 8123)
            self.assertEqual(factory.call_args.kwargs["host"], "127.0.0.1")
            factory.return_value.run.assert_called_once_with()
            dev.assert_not_called()

    def test_status_excludes_raw_errors(self):
        payload = {"last_error": "private-detail", "state": "STARTING"}
        manager = SimpleNamespace(get_health_status=Mock(return_value=payload))
        with create_health_app(manager).test_client() as client:
            self.assertEqual(client.get("/status").get_json(), {"state": "STARTING"})
        self.assertIn("last_error", payload)
