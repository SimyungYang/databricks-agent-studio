"""ast.parse every Python file in the monorepo (excluding venvs / build outputs). Exit 1 on failure."""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".venv", ".venv311", "node_modules", "dist_app", ".build", ".databricks", "poc", "__pycache__"}


def main() -> int:
    bad, n = [], 0
    for p in ROOT.rglob("*.py"):
        if any(part in SKIP for part in p.relative_to(ROOT).parts):
            continue
        n += 1
        try:
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except SyntaxError as e:
            bad.append(f"{p.relative_to(ROOT)}:{e.lineno}: {e.msg}")
    for b in bad:
        print("SYNTAX ERROR", b)
    print(f"syntax_check: {n - len(bad)}/{n} files OK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
