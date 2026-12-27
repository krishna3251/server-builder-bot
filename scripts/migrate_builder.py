"""Run as python -m scripts.migrate_builder PATH [--apply] with bot stopped."""
import argparse
import os
from services.builder_storage import BuilderDatabase


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        count = BuilderDatabase(os.environ["BUILDER_DATABASE_URL"]).migrate(args.path, apply=args.apply)
    except Exception:
        parser.exit(1, "Migration stopped. Check configuration, source integrity and database access.\n")
    print("Copied and verified" if args.apply else "Would copy", count, "guild records.")


if __name__ == "__main__":
    main()
