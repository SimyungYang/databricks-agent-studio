#!/usr/bin/env bash
# Vendor shared packages into the runtime app source (agentbricks deploy uploads the project dir).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RT="$ROOT/apps/harness-runtime"
rm -rf "$RT/vendor" && mkdir -p "$RT/vendor"
for pkg in agent-spec/src/agent_spec harness/src/harness; do
  cp -R "$ROOT/packages/$pkg" "$RT/vendor/"
done
find "$RT/vendor" -name "__pycache__" -type d -prune -exec rm -rf {} +
echo "vendored: $(ls "$RT/vendor" | tr '\n' ' ')"
