#!/usr/bin/env bash
# Regression gate for each increment (user's decision 2026-11-15): migrate all sites, check our DocTypes don't clash with
# ERPNext's on the test site, run the unit + integration tests once, split three ways across qa.localhost, qa2.localhost and the
# ERPNext site test.localhost (2026-12-05, releases too), then the HTTP end-to-end suite (once, on one society) against a freshly
# restarted QA server on port 8001.
# The whole suite on named sites, one after the other, is still possible:  TEST_SITES="test.localhost qa.localhost" bash regression.sh
# Needs `bench start` running (Redis and the background worker).
# Usage (inside WSL):  bash ~/frappe-bench/apps/utility_billing/e2e/regression.sh
set -uo pipefail
cd "$HOME/frappe-bench"
export PATH="$HOME/.local/bin:$PATH"
status=0
PIDFILE="$HOME/qa-serve.pid"

# The background worker makes notifications and runs loads; without it (WSL stops `bench start` when the laptop sleeps) cases
# fail for no fault of the code (QA-24 on 2026-11-21). Checked now and again before the end-to-end suite.
workers_up() { bench --site qa.localhost doctor 2>/dev/null | grep -qE "Workers online: [1-9]"; }
workers_up || { echo "== regression NOT RUN: no background worker; start the bench (bench start) and run again"; exit 2; }

# qa2.localhost is the second test site (increment 88): where it exists, the tests are split across qa.localhost and it.
# Make it once with:  SITE=qa2.localhost bash server/wsl-6-qa-site.sh
SECOND=qa2.localhost
[ -d "sites/$SECOND" ] || SECOND=""
# PART=e2e (e2e/impact.sh, a targeted run, 2026-12-05): only the end-to-end and browser suites below
PART="${PART:-all}"
if [ "$PART" != e2e ]; then
for site in ub.localhost test.localhost qa.localhost $SECOND; do
  echo "== migrate $site"
  # the test sites skip the search index: migrate queues its rebuild as background jobs, which ran during the tests and filled
  # the shared cache with saved settings a test had changed (v1.4.7, 2026-12-05). The dev site keeps its index.
  skip=""; [ "$site" != ub.localhost ] && skip="--skip-search-index"
  bench --site "$site" migrate $skip > "$HOME/migrate-$site.log" 2>&1 || { echo "migrate failed, see ~/migrate-$site.log"; status=1; }
done

echo "== DocType clash check on test.localhost (with ERPNext)"
(cd sites && ../env/bin/python ../apps/utility_billing/e2e/check_clash.py test.localhost 2>/dev/null) || status=1

# Never on ub.localhost (the dev site with the user's demo data): allow_tests is off there.
# With the second test site and no TEST_SITES asked for, the test files are split in two by their number of tests and the halves
# run at the same time, one on each site (user, 2026-12-03: "make the test runs faster"; 17 minutes became 10.5). Each half
# prints "Tests: N, Failing: 0, Errors: 0" and exits 0 only when all passed.
# Since 2026-12-05 (user: "yes adopt the 3-way split", releases included) the ERPNext site test.localhost takes a third share, so
# a third of the tests run beside ERPNext on every run. It replaces running the whole suite on both sites before a release (about
# 35 minutes); the user will revisit it once a real society uses ERPNext.
if [ -n "$SECOND" ] && [ -z "${TEST_SITES:-}" ]; then
  PARTS=(qa.localhost "$SECOND" test.localhost)
  echo "== unit + integration, split across ${PARTS[*]}"
  started=$(date +%s)
  pids=()
  for i in "${!PARTS[@]}"; do
    # On the ERPNext site, --lightmode: the parallel runner otherwise builds the platform's sample records for every DocType
    # test file, and there the chain Society > User > Email Account > Company > ... reaches ERPNext's "Payment Gateway",
    # whose app isn't installed, so the whole part stopped (2026-12-05). Our tests make their own data; the other two parts
    # keep the runner's type checks.
    light=""; [ "${PARTS[$i]}" = test.localhost ] && light="--lightmode"
    bench --site "${PARTS[$i]}" run-parallel-tests --app utility_billing --build-number $(( i + 1 )) --total-builds ${#PARTS[@]} $light \
      > "$HOME/tests-half$(( i + 1 )).log" 2>&1 &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p" || status=1; done
  total=0
  for half in $(seq 1 ${#PARTS[@]}); do
    line=$(sed "s/\x1b\[[0-9;]*m//g" "$HOME/tests-half$half.log" | grep -E "^Tests: [0-9]+, Failing: [0-9]+, Errors: [0-9]+" | tail -1)
    echo "half $half: ${line:-NO RESULT, see ~/tests-half$half.log}"
    grep -qE "^Tests: [0-9]+, Failing: 0, Errors: 0" <<< "$line" || status=1
    total=$(( total + $(sed -E "s/^Tests: ([0-9]+).*/\1/" <<< "${line:-Tests: 0}") ))
    sed "s/\x1b\[[0-9;]*m//g" "$HOME/tests-half$half.log" | grep -E "^ *(ERROR|FAIL) +test_" | cut -c1-200 | head -20  # the failing tests' names
  done
  echo "unit + integration: $total tests in $(( $(date +%s) - started )) s"
  TEST_SITES_RUN=""
else
  TEST_SITES_RUN="${TEST_SITES:-qa.localhost}"
fi
for site in $TEST_SITES_RUN; do
  echo "== unit + integration on $site"
  out=$(bench --site "$site" run-tests --app utility_billing 2>&1 | sed "s/\x1b\[[0-9;]*m//g")
  grep -E "✖|FAIL|ERROR|^Ran |^OK" <<< "$out"
  # a here-string, not `echo | grep -q`: grep -q stops at the first match, echo then dies of a broken pipe and, with pipefail,
  # the pipeline counts as false, so a failed run was reported as PASSED (found 2026-11-17). Every "Ran" must be followed by OK.
  if grep -qE "FAILED|ERROR" <<< "$out" || [ "$(grep -c '^Ran ' <<< "$out")" -ne "$(grep -c '^OK' <<< "$out")" ]; then
    status=1
  fi
done
fi  # PART

workers_up || { echo "== no background worker now (did the laptop sleep?): the end-to-end results below can't be trusted"; status=1; }
echo "== restarting QA server on :8001"
if [ -f "$PIDFILE" ]; then kill "$(cat "$PIDFILE")" 2>/dev/null; sleep 2; fi
nohup bench --site qa.localhost serve --port 8001 --noreload > "$HOME/qa-serve.log" 2>&1 &
echo $! > "$PIDFILE"
for _ in $(seq 1 30); do curl -s -o /dev/null http://127.0.0.1:8001/api/method/ping && break; sleep 1; done

# One run on one society is enough for a regression (each run adds a society with a full set of test data); set E2E_RUNS=2
# to check that the suite can be repeated on the same site.
RUNS="${E2E_RUNS:-1}"
echo "== end-to-end on qa.localhost:8001 ($RUNS run)"
for run in $(seq 1 "$RUNS"); do
  E2E_URL=http://127.0.0.1:8001 env/bin/python apps/utility_billing/e2e/run_e2e.py > "$HOME/e2e-run$run.log" 2>&1 || status=1
  grep -E "^FAIL" "$HOME/e2e-run$run.log" | cut -c1-300
  tail -1 "$HOME/e2e-run$run.log"
done

# Browser tests of the main screens (real Chromium, Playwright in ~/e2e-venv: server/wsl-10-browser-tests.sh installs it).
if [ -x "$HOME/e2e-venv/bin/python" ]; then
  echo "== browser tests on qa.localhost:8001"
  "$HOME/e2e-venv/bin/python" apps/utility_billing/e2e/run_browser.py > "$HOME/browser-run.log" 2>&1 || status=1
  grep -E "^FAIL" "$HOME/browser-run.log" | cut -c1-300
  tail -1 "$HOME/browser-run.log"
else
  echo "== browser tests SKIPPED: ~/e2e-venv is missing (run server/wsl-10-browser-tests.sh)"; status=1
fi

echo "== stopping QA server"
kill "$(cat "$PIDFILE")" 2>/dev/null; rm -f "$PIDFILE"

echo "== regression $([ $status -eq 0 ] && echo PASSED || echo FAILED)"
exit $status
