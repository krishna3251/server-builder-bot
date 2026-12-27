"""Summarize existing command counters locally without disclosing server IDs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def summarize(data: dict) -> dict[str, int]:
    if not isinstance(data, dict):
        raise ValueError("Expected analytics keyed by server ID.")
    servers = total = 0
    for key, record in data.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdigit() or not isinstance(record, dict):
            raise ValueError("Invalid server record.")
        commands = record.get("commands", {})
        if not isinstance(commands, dict) or any(type(n) is not int or n < 0 for n in commands.values()):
            raise ValueError("Expected non-negative integer command counters.")
        count = sum(commands.values())
        if count:
            servers += 1
            total += count
    return {
        "servers_with_recorded_commands": servers,
        "recorded_command_completions": total,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analytics", type=Path, help="Path to this deployment's analytics.json")
    args = parser.parse_args()
    try:
        result = summarize(json.loads(args.analytics.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        parser.error("Cannot read valid analytics. Check the file path, encoding and counter format.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
