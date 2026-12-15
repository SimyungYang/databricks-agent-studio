"""Run every unit-test suite in the monorepo (packages · apps · jobs). Exit code = pytest's.

Usage: .venv311/bin/python tests/run_tests.py [-k expr]
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITES = [
    "packages/agent-spec/tests",
    "packages/platform-core/tests",
    "packages/provisioner/tests",
    "packages/harness/tests",
    "packages/agent-app-template/tests",
    "apps/shell/tests",
    "apps/harness-runtime/tests_studio",
    "jobs/tests",
]


def main() -> int:
    paths = [str(ROOT / s) for s in SUITES if (ROOT / s).exists()]
    rc = subprocess.call([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *paths, *sys.argv[1:]],
                         cwd=ROOT)
    return rc


if __name__ == "__main__":
    sys.exit(main())
