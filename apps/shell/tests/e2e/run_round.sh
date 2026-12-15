#!/bin/zsh
# One QA round (track L): unit suite · API flows (local · deployed) · browser flows (local · deployed) · mockup diff.
#   [AS_E2E_WRITE=1] apps/shell/tests/e2e/run_round.sh <n> [--no-deployed] [--no-unit]
#   AS_E2E_WRITE=1 → write flows on zz-e2e-l (local dev-slice) · zz-e2e-d (deployed) — first API pass and browser pass only
# Output: /tmp/t190l/r<n>/*.txt|md — summarise into docs/impl-v3-l.md 4장.
cd "$(dirname "$0")/../../../.."
N=${1:?round number}; shift
OUT=/tmp/t190l/r$N; mkdir -p $OUT
PY=.venv311/bin/python
export DATABRICKS_CONFIG_PROFILE=<your-profile> AS_E2E_REPORT=$OUT/consistency.jsonl
DEP=1; UNIT=1
for a in "$@"; do [[ $a == --no-deployed ]] && DEP=0; [[ $a == --no-unit ]] && UNIT=0; done
stamp() { echo "$(date +%H:%M:%S) $*" | tee -a $OUT/log.txt; }

stamp "round $N start"
apps/shell/tests/e2e/restart_local.sh >> $OUT/log.txt 2>&1 || stamp "local server failed"
if [[ $UNIT == 1 ]]; then
  S=$(date +%s); $PY tests/run_tests.py -rfE --tb=line -p no:warnings > $OUT/unit.txt 2>&1
  stamp "unit rc=$? $(( $(date +%s)-S ))s $(grep -aE '[0-9]+ (passed|failed)' $OUT/unit.txt | tail -1)"
fi
for M in local deployed; do
  [[ $M == deployed && $DEP == 0 ]] && continue
  AS_E2E=$M $PY -m pytest tests/integration/test_v3_flows.py -p no:cacheprovider -rxXfs --tb=no > $OUT/api_$M.txt 2>&1
  # second pass = real failure text of xfail scenarios; write steps only once (first pass) so nothing is created twice
  AS_E2E=$M AS_E2E_WRITE=0 $PY -m pytest tests/integration/test_v3_flows.py -p no:cacheprovider --runxfail --tb=line > $OUT/api_${M}_real.txt 2>&1
  stamp "api $M: $(grep -aE '[0-9]+ (passed|failed|xfailed|xpassed)' $OUT/api_$M.txt | tail -1)"
  AS_E2E=$M $PY -m pytest apps/shell/tests/e2e -p no:cacheprovider --runxfail --tb=line > $OUT/ui_${M}_real.txt 2>&1
  stamp "ui $M (runxfail): $(grep -aE '[0-9]+ (passed|failed)' $OUT/ui_${M}_real.txt | tail -1)"
done
$PY apps/shell/tests/e2e/mockup_diff.py --app local --wait 3500 --out $OUT/mockup_diff_local.md > /dev/null 2>&1
stamp "mockup diff local → $OUT/mockup_diff_local.md"
stamp "round $N end"
