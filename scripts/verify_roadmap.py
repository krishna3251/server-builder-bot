"""Run the offline dependency graph, stopping at the first failed gate."""
import argparse
from graphlib import TopologicalSorter
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
CHECKS = {
    "dependencies": ((), ["-m", "pip", "check"]),
    "syntax": (("dependencies",), ["-m", "compileall", "-q", "server_builder_plans", "services",
                                    "cogs", "core", "engines", "scripts", "tests", "main.py", "config.py"]),
    "examples": (("syntax",), ["-m", "server_builder_plans", *sorted(map(str, ROOT.glob("examples/*-server.json")))]),
    "comparison": (("examples",), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_server_diff.py"]),
    "sync": (("comparison",), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_layout_sync.py"]),
    "history": (("sync",), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_structural_history.py"]),
    "catalog": (("examples",), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_architect.py"]),
    "storage": (("syntax",), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_builder_storage.py"]),
    "jobs": (("storage", "history"), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_inspection_jobs.py"]),
    "replay": (("catalog", "sync"), ["-m", "unittest", "discover", "-s", "tests", "-p", "test_replay.py"]),
    "regression": (("jobs", "replay"), ["-m", "unittest", "discover", "-s", "tests"]),
}


def run(rounds):
    order = list(TopologicalSorter({key: deps for key, (deps, _) in CHECKS.items()}).static_order())
    for index in range(rounds):
        for name in order:
            print(f"Round {index + 1}/{rounds} — {name}", flush=True)
            subprocess.run([sys.executable, *CHECKS[name][1]], cwd=ROOT, check=True)
        subprocess.run(["git", "diff", "--check", "HEAD"], cwd=ROOT, check=True)
    print("Offline gates passed. Live trials and releases require separate review.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, choices=range(1, 11), default=2)
    run(parser.parse_args().rounds)
