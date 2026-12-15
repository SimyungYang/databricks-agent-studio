#!/usr/bin/env bash
# Assemble apps/shell/dist_app: backend + shared packages + templates + skills + built SPA + app.yaml.
# Static build only — no package.json in the app source (avoids npm install at app start, plan 2장).
# Integration gate: only modules listed in apps/shell/integrated.txt are shipped (frontend · backend · migrations).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SH="$ROOT/apps/shell"
OUT="$SH/dist_app"
ALLOW="$(grep -vE '^\s*(#|$)' "$SH/integrated.txt" | tr -d ' ')"
allowed() { echo "$ALLOW" | grep -qx "$1"; }
allowed_fe() { allowed "$1" || allowed "fe:$1"; }

# deploy gate (사용자 규칙: 시험 미통과 = 미완료) — every backend · package · job unit test must pass first
PY="${AS_PYTHON:-$ROOT/.venv311/bin/python}"
if [ "${AS_SKIP_UNIT:-0}" != "1" ]; then
  "$PY" "$ROOT/tests/run_tests.py" -p no:warnings >/tmp/as_build_unit.log 2>&1 || { tail -20 /tmp/as_build_unit.log; echo "unit tests failed — not building"; exit 1; }
  echo "unit tests: $(grep -Eo '[0-9]+ passed' /tmp/as_build_unit.log | tail -1)"
fi

# frontend: build from a gated copy
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
rsync -a --exclude node_modules --exclude dist "$SH/frontend/" "$TMP/fe/"
ln -s "$SH/frontend/node_modules" "$TMP/fe/node_modules"
for d in "$TMP"/fe/src/modules/*/; do
  m="$(basename "$d")"; allowed_fe "$m" && continue
  rm -rf "$d"
  if [ -d "$SH/frontend/placeholders/$m" ]; then   # integrator-owned stand-in until the owner's integration
    cp -R "$SH/frontend/placeholders/$m" "$TMP/fe/src/modules/$m"; echo "placeholder frontend module: $m"
  else
    echo "skip frontend module: $m"
  fi
done
# UI v2 objects (src/objects/<name>/): shipped only when listed as obj:<name>; otherwise the shell's interim
# screen (src/shell/fallbacks.tsx) serves that menu
for d in "$TMP"/fe/src/objects/*/; do
  [ -d "$d" ] || continue
  o="$(basename "$d")"; allowed "obj:$o" && continue
  rm -rf "$d"; echo "skip frontend object: $o"
done
rm -rf "$TMP/fe/placeholders"
(cd "$TMP/fe" && npx tsc --noEmit && npx vitest run --reporter=dot >/dev/null && npx vite build >/dev/null)

rm -rf "$OUT" && mkdir -p "$OUT"
cp -R "$SH/backend" "$OUT/backend"
for f in "$OUT"/backend/modules/*.py; do
  m="$(basename "$f" .py)"; [ "$m" = "__init__" ] && continue
  allowed "$m" || { echo "skip backend module: $m"; rm -f "$f"; }
done
cp -R "$ROOT/packages/agent-spec/src/agent_spec" "$OUT/agent_spec"
cp -R "$ROOT/packages/platform-core/src/platform_core" "$OUT/platform_core"
# agent-app template helpers (release.py 에이전트 앱 비용 정책 API — 트랙 D 요청 2026-12-16)
cp -R "$ROOT/packages/agent-app-template/src/agent_app_template" "$OUT/agent_app_template"
# shared search module (data connect · same code as the harness tool and the search-eval Job) — deps: sdk · httpx
mkdir -p "$OUT/harness" && cp "$ROOT/packages/harness/src/harness/__init__.py" "$ROOT/packages/harness/src/harness/knowledge.py" "$ROOT/packages/harness/src/harness/skill_search.py" "$ROOT/packages/harness/src/harness/workspace_tool.py" "$ROOT/packages/harness/src/harness/a2a.py" "$OUT/harness/"
for f in "$OUT"/platform_core/migrations/versions/*.py; do
  b="$(basename "$f" .py)"; case "$b" in 0*) continue;; esac
  m="${b%%_0*}"; allowed "$m" || { echo "skip migration: $b"; rm -f "$f"; }
done
cp -R "$ROOT/templates" "$OUT/templates"
cp -R "$ROOT/skills_std" "$OUT/skills_std"
cp -R "$TMP/fe/dist" "$OUT/static"
cp "$SH/app.yaml" "$SH/requirements.txt" "$OUT/"
find "$OUT" -name "__pycache__" -type d -prune -exec rm -rf {} +
echo "dist_app: $(find "$OUT" -type f | wc -l | tr -d ' ') files, $(du -sh "$OUT" | cut -f1)"
