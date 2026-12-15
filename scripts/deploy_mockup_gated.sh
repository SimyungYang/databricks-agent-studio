cd "$(dirname "$0")/.."
node -e "require('vm').runInNewContext(require('fs').readFileSync('docs/ui-v2-mockups-design/help.js','utf8'),{window:{}})" || { echo HELP-FAIL; exit 1; }
n=$(python3 scripts/mockup_render_check.py 2>&1 | grep "root len" | awk '{print $3}')
[ "${n:-0}" -gt 5000 ] || { echo RENDER-FAIL $n; exit 1; }
echo "render ok $n"
bash scripts/deploy_mockup.sh 2>&1 | grep -E "배포 상태|Error" | head -2
