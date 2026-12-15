#!/usr/bin/env bash
# 디자인 목업(docs/ui-v2-mockups-design)을 Databricks App 하나(agent-studio-mockup)로 재배포한다. (T110)
# 번들(DAB) 미사용 — apps CLI 만. 몇 번을 돌려도 같은 앱 하나만 쓴다.
# 사용: scripts/deploy_mockup.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DBX="databricks"
PROFILE="${DATABRICKS_CONFIG_PROFILE:-DEFAULT}"
APP="agent-studio-mockup"
SRC="$ROOT/docs/ui-v2-mockups-design"
APP_DIR="$ROOT/apps/mockup-site"
BUILD="$APP_DIR/build"
db() { "$DBX" -p "$PROFILE" "$@"; }

# 1) 빌드 폴더 다시 만들기 (원본 목업은 읽기만)
if grep -qE '(href|src)="\.\./' "$SRC"/*.html 2>/dev/null; then
  echo "목업이 상위 폴더(../)를 참조합니다 — 형제 폴더 복사 규칙을 추가하세요." >&2; exit 1
fi
rm -rf "$BUILD"
mkdir -p "$BUILD/site/png"
cp "$APP_DIR/app.yaml" "$APP_DIR/server.py" "$BUILD/"
rsync -a --exclude '_build/' --exclude 'png/' --exclude '.DS_Store' "$SRC/" "$BUILD/site/"
# png 폴더는 크므로(약 60MB) 화면에서 직접 참조하는 파일만 복사
grep -ohE 'png/[A-Za-z0-9._-]+\.png' "$SRC"/*.html "$SRC"/*.js 2>/dev/null | sort -u | while read -r p; do
  [ -f "$SRC/$p" ] && cp "$SRC/$p" "$BUILD/site/$p"
done
echo "빌드: $(du -sh "$BUILD" | cut -f1) ($BUILD)"

# 2) 앱이 없으면 만들고, 있으면 그대로 쓴다
if db apps get "$APP" -o json >/dev/null 2>&1; then
  echo "앱 재사용: $APP"
else
  echo "앱 만들기: $APP"
  db apps create "$APP" --description "Agent Studio 디자인 목업 (정적)" >/dev/null
fi
COMPUTE="$(db apps get "$APP" -o json | python3 -c 'import sys,json; print((json.load(sys.stdin).get("compute_status") or {}).get("state",""))')"
if [ "$COMPUTE" = "STOPPED" ]; then
  echo "앱 컴퓨트 시작"; db apps start "$APP" >/dev/null
fi

# 3) 워크스페이스로 업로드
ME="$(db current-user me -o json | python3 -c 'import sys,json; print(json.load(sys.stdin)["userName"])')"
WS="/Workspace/Users/$ME/apps/$APP"
db workspace mkdirs "$WS"
db workspace import-dir "$BUILD" "$WS" --overwrite >/dev/null
echo "업로드: $WS"

# 4) 배포 (완료까지 대기)
db apps deploy "$APP" --source-code-path "$WS" -o json | python3 -c '
import sys,json; d=json.load(sys.stdin); s=d.get("status") or {}
print("배포:", d.get("deployment_id"), s.get("state"), s.get("message",""))'

# 5) 상태 확인 · 주소 출력 · 같은 이름 앱 개수 점검
db apps get "$APP" -o json | python3 -c '
import sys,json; d=json.load(sys.stdin)
print("앱 상태:", (d.get("app_status") or {}).get("state"), "/ 컴퓨트:", (d.get("compute_status") or {}).get("state"))
print("배포 상태:", ((d.get("active_deployment") or {}).get("status") or {}).get("state"))
print("주소:", d.get("url")); print("설명 모드:", (d.get("url") or "") + "/?explain=1")'
N="$(db apps list -o json | python3 -c "import sys,json; print(sum(1 for a in json.load(sys.stdin) if a['name']=='$APP'))")"
echo "같은 이름 앱 개수: $N"
[ "$N" = "1" ] || { echo "앱 개수 이상" >&2; exit 1; }
