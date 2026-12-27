"""End-to-end checks for the public examples, CLI and local usage summary."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import server_builder_plans as plans
from scripts.usage_summary import summarize
from services import template_service

ROOT = Path(__file__).resolve().parents[1]


class PlanTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "server_builder_plans", *args],
            capture_output=True, text=True, cwd=ROOT, timeout=15,
        )

    def test_published_examples_match_bot_and_validate(self):
        self.assertIs(plans.parse_plan, template_service.parse_plan)
        for path in sorted((ROOT / "examples").glob("*-server.json")):
            with self.subTest(path=path):
                kind = path.stem.removesuffix("-server")
                self.assertEqual(plans.parse_plan(path.read_text(encoding="utf-8")),
                                 template_service.example_plan(kind))

    def test_minimal_demo(self):
        result = self.run_cli("examples/minimal-server.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("roles=1 categories=1 channels=2 threads=0", result.stdout)

    def test_batch_continues_after_failures_and_does_not_modify_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            data = b'{"roles":[{"name":"Admin","permissions":["administrator"]}],"auto_assign":"Admin"}'
            path.write_bytes(data)
            result = self.run_cli("--json", path, Path(tmp) / "missing.json", "examples/minimal-server.json")
            self.assertEqual(result.returncode, 1)
            items = json.loads(result.stdout)
            self.assertEqual([item["valid"] for item in items], [False, False, True])
            self.assertIn("Privileged", items[0]["error"])
            self.assertEqual(items[2]["channels"], 2)
            self.assertEqual(path.read_bytes(), data)

    def test_byte_limit_bom_and_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.json" for i in range(3)]
            data = '{"roles":[{"name":"Study"}]}'.encode("utf-8-sig").ljust(plans.MAX_PLAN_BYTES)
            for path, raw in zip(paths, (data, data + b" ", b"\xff")):
                path.write_bytes(raw)
            result = self.run_cli("--json", *paths)
            self.assertEqual(result.returncode, 1)
            valid, large, invalid = json.loads(result.stdout)
            self.assertTrue(valid["valid"])
            self.assertIn("256000", large["error"])
            self.assertIn("UTF-8", invalid["error"])

    def test_excessive_nesting_has_a_readable_error(self):
        with self.assertRaisesRegex(ValueError, "nesting"):
            plans.parse_plan("[" * 10000 + "]" * 10000)

    def test_human_errors_go_to_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.json"
            path.write_text('{"roles":,}', encoding="utf-8")
            result = self.run_cli(path)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, "")
            self.assertIn("line 1, column", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


class UsageSummaryTests(unittest.TestCase):
    def test_only_totals_are_returned(self):
        data = {
            "101": {"commands": {"help": 3, "poll": 2}},
            "102": {"commands": {"help": 1}},
            "103": {"messages": {"2026-12-26": 900}},
            "104": {"commands": {"help": 0}},
        }
        self.assertEqual(summarize(data), {
            "servers_with_recorded_commands": 2,
            "recorded_command_completions": 6,
        })

    def test_reject_malformed_counters(self):
        for value in (True, -1, 0.5, "3", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                summarize({"123": {"commands": {"help": value}}})

    def test_wrong_shape_rejected(self):
        for value in ([], {"wrong": {}}, {"1": []}, {"1": {"commands": []}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                summarize(value)
