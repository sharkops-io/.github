#!/usr/bin/env bash
# Tests push_chart from chart.yml's "Package and push" step: the function is
# read out of the workflow (between its marker comments) and run against a
# stubbed `helm` and `sleep`.
#
# Cases: success first try; two ghcr tag races then success; a race every
# time (gives up after 4); a 401 (not retried); a different not-found, a blob
# (not retried).
#
# Needs: yq (mikefarah, v4). Run: tests/chart-push-retry.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$here/.github/workflows/chart.yml"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

yq -e '.jobs.publish.steps[] | select(.name == "Package and push") | .run' "$workflow" \
  | sed -n '/^# --- push_chart/,/^# --- end push_chart/p' > "$tmp/fn.sh"
grep -q '^push_chart()' "$tmp/fn.sh" || { echo "push_chart not found in $workflow"; exit 1; }

RACE='Error: failed to perform "Tag" on destination: sha256:aa2f4e: not found'
fail=0

# run_case <name> <expected exit> <expected helm calls> <outputs...>
# Each helm call prints the next output; "OK" means success.
run_case() {
  local name=$1 want_rc=$2 want_calls=$3
  shift 3
  printf '%s\n' "$@" > "$tmp/outputs"
  : > "$tmp/calls"
  local rc=0
  (
    export TMPDIR_T="$tmp"
    # shellcheck disable=SC2329  # called by the sourced push_chart
    helm() {
      echo x >> "$TMPDIR_T/calls"
      local n line
      n=$(wc -l < "$TMPDIR_T/calls")
      line=$(sed -n "${n}p" "$TMPDIR_T/outputs")
      if [ "$line" = OK ]; then echo "Pushed: chart"; return 0; fi
      echo "$line" >&2
      return 1
    }
    # shellcheck disable=SC2329  # called by the sourced push_chart
    sleep() { :; }
    # shellcheck disable=SC1091
    source "$TMPDIR_T/fn.sh"
    push_chart chart.tgz oci://ghcr.io/example/charts
  ) >/dev/null 2>&1 || rc=$?
  local calls
  calls=$(wc -l < "$tmp/calls" | tr -d ' ')
  if [ "$rc" = "$want_rc" ] && [ "$calls" = "$want_calls" ]; then
    echo "ok   - $name"
  else
    echo "FAIL - $name: exit $rc (want $want_rc), helm calls $calls (want $want_calls)"
    fail=1
  fi
}

run_case "first try succeeds"            0 1 OK
run_case "two tag races, then success"   0 3 "$RACE" "$RACE" OK
run_case "tag race every time: gives up" 1 4 "$RACE" "$RACE" "$RACE" "$RACE" "$RACE"
run_case "401 is not retried"            1 1 "Error: unexpected status from POST request: 401 Unauthorized"
run_case "blob not found is not retried" 1 1 "Error: blob sha256:bb not found"

exit "$fail"
