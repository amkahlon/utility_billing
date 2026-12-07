#!/usr/bin/env bash
# The regression a change needs (user, 2026-12-05: "only relevant areas need to be identified for regression"; "Yes, adopt it").
# Prints what e2e/impact.py found; with --run it runs it:
#   FULL      -> the full regression (e2e/regression.sh);
#   targeted  -> each chosen test module on test.localhost, then the whole end-to-end and browser suites on qa.localhost:8001
#                (regression.sh with PART=e2e). Ends "== targeted PASSED" or "== targeted FAILED".
# Never on ub.localhost. Needs `bench start` running.
# Usage (inside WSL, on the branch):  bash ~/frappe-bench/apps/utility_billing/e2e/impact.sh [--run] [base]
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
cd "$HOME/frappe-bench"
APPDIR=apps/utility_billing
RUN=""; BASE=main
for a in "$@"; do case "$a" in --run) RUN=1 ;; *) BASE="$a" ;; esac; done

env/bin/python "$APPDIR/e2e/impact.py" "$BASE"
[ -n "$RUN" ] || exit 0
names=$(env/bin/python "$APPDIR/e2e/impact.py" "$BASE" --names)
if [ "$names" = "FULL" ]; then
  echo; echo "== FULL: running the full regression"
  exec bash "$APPDIR/e2e/regression.sh"
fi

status=0
started=$(date +%s)
for m in $names; do
  out=$(bench --site test.localhost run-tests --module "$m" 2>&1 | sed "s/\x1b\[[0-9;]*m//g")
  ran=$(grep -E "^Ran [0-9]+ test" <<< "$out" | tail -1)
  if grep -qE "^OK" <<< "$out" && ! grep -qE "^FAILED" <<< "$out"; then
    echo "ok    $m: $ran"
  elif [ -z "$ran" ] && ! grep -qE "^(FAIL|ERROR)|Traceback|Error:" <<< "$out"; then
    echo "ok    $m: no tests in this module"  # e.g. a DocType's empty test file: nothing ran and nothing failed
  else
    echo "FAIL  $m: ${ran:-no result}"; grep -E "^(FAIL|ERROR):|Error:" <<< "$out" | head -10; status=1
  fi
done
echo "test modules: $(wc -w <<< "$names") in $(( $(date +%s) - started )) s"

PART=e2e bash "$APPDIR/e2e/regression.sh" || status=1
echo "== targeted $([ $status -eq 0 ] && echo PASSED || echo FAILED)"
exit $status
