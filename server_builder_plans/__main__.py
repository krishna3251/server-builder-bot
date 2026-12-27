"""Check server templates without a bot token or network access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import MAX_PLAN_BYTES, parse_plan


def check_file(path: Path) -> dict:
    """Read only a bounded UTF-8 document and return counts, never its contents."""
    with path.open("rb") as source:
        data = source.read(MAX_PLAN_BYTES + 1)
    if len(data) > MAX_PLAN_BYTES:
        raise ValueError(f"File exceeds {MAX_PLAN_BYTES} bytes.")
    try:
        plan = parse_plan(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise ValueError("Save the file as UTF-8.") from None
    categories = plan.get("categories", [])
    channels = [ch for category in categories for ch in category.get("channels", [])]
    return {
        "roles": len(plan.get("roles", [])),
        "categories": len(categories),
        "channels": len(channels),
        "threads": sum(len(ch.get("threads", [])) for ch in channels),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, prog="server-plan")
    parser.add_argument("files", nargs="+", type=Path, help="UTF-8 JSON layout files")
    parser.add_argument("--json", action="store_true", help="Print one JSON array of results")
    args = parser.parse_args(argv)
    results = []
    for path in args.files:
        try:
            result = {"file": str(path), "valid": True, **check_file(path)}
        except (OSError, ValueError) as exc:
            result = {"file": str(path), "valid": False, "error": str(exc)}
        results.append(result)
        if not args.json:
            if result["valid"]:
                print("OK", ascii(str(path)), "roles={roles} categories={categories} "
                      "channels={channels} threads={threads}".format(**result))
            else:
                print("ERROR", ascii(str(path)), ascii(result["error"]), file=sys.stderr)
    if args.json:
        print(json.dumps(results))
    return 0 if all(item["valid"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
