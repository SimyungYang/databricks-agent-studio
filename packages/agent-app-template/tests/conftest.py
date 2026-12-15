import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
for p in ("packages/agent-app-template/src", "packages/agent-spec/src", "packages/harness/src",
          "packages/platform-core/src", "packages/provisioner/src"):
    sys.path.insert(0, str(ROOT / p))
