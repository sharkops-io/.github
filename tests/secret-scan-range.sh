#!/usr/bin/env bash
# Tests the "Choose the commits to scan" step of secret-scan.yml: the step's own
# script is read out of the workflow and run against a throwaway repository.
#
# Besides the commits the event brings, the fixture's checkout holds refs the
# scan must not reach: another branch's head (fetch-depth 0 fetches every branch,
# so another open PR's commits are there) and an old pull/N/merge, as a reused
# runner workspace could hold. gitleaks runs `git log -p -U0
# <log-opts>`, so the commits that `git log <log-opts>` lists are exactly the
# commits it scans.
#
# Needs: git, yq (mikefarah, v4). Run: tests/secret-scan-range.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$here/.github/workflows/secret-scan.yml"
step_name="Choose the commits to scan"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

yq -e ".jobs.gitleaks.steps[] | select(.name == \"$step_name\") | .run" "$workflow" > "$tmp/step.sh"

fail=0
pass() { echo "ok   - $1"; }
bad()  { echo "FAIL - $1"; fail=1; }

export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com
export GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

repo="$tmp/repo"
git init -q -b main "$repo"
cd "$repo"
commit() { echo "$1" > "$1.txt"; git add "$1.txt"; git commit -q -m "$1"; git rev-parse HEAD; }

old=$(commit main-old)          # history already on main
main_tip=$(commit main-tip)

git checkout -q -b feature "$old"
pr1=$(commit pr-one)            # the pull request's own commits
pr2=$(commit pr-two)

git checkout -q --detach "$old"
stale=$(commit stale)           # e.g. another PR's not-yet-squashed commit
git update-ref refs/remotes/origin/stale "$stale"
git update-ref refs/remotes/pull/1/merge "$stale"
git branch -q -D feature 2>/dev/null || true
git update-ref refs/remotes/origin/feature "$pr2"

# What actions/checkout leaves for a pull_request: refs/pull/N/merge, detached.
git checkout -q --detach "$main_tip"
git merge -q --no-ff -m "Merge pr2 into main_tip" "$pr2"
merge=$(git rev-parse HEAD)

# Runs the step for an event; prints the commits its log-opts select.
scanned() {
  : > "$tmp/out"
  GITHUB_EVENT_NAME="$1" GITHUB_OUTPUT="$tmp/out" bash -euo pipefail "$tmp/step.sh" > "$tmp/log"
  opts=$(sed -n 's/^log-opts=//p' "$tmp/out")
  [ -n "$opts" ] || { echo "step wrote no log-opts" >&2; return 1; }
  # Unquoted on purpose: gitleaks splits --log-opts on spaces the same way.
  # shellcheck disable=SC2086
  git log --format=%H $opts
}
has()  { grep -qx "$2" <<<"$1"; }

# Control: the old command (gitleaks' default, `--all`) reaches the stale ref,
# so the fixture can show the bug.
all=$(git log --format=%H --full-history --all)
has "$all" "$stale" && pass "control: --all reaches the stale ref" || bad "control: --all misses the stale ref"

# pull_request: only the PR's own commits.
got=$(scanned pull_request)
has "$got" "$pr1" && has "$got" "$pr2" && pass "pull_request scans the PR's commits" || bad "pull_request misses a PR commit"
has "$got" "$stale" && bad "pull_request scans the stale ref" || pass "pull_request skips the stale ref"
has "$got" "$old" && bad "pull_request rescans main's history" || pass "pull_request skips main's history"
has "$got" "$merge" && bad "pull_request scans the test merge commit" || pass "pull_request skips the test merge commit"
grep -q "2 commits" "$tmp/log" && pass "pull_request logs its commit count" || bad "pull_request log: $(cat "$tmp/log")"

# push (and any other event): everything reachable from the checked-out commit.
git checkout -q --detach "$main_tip"
got=$(scanned push)
has "$got" "$old" && has "$got" "$main_tip" && pass "push scans main's full history" || bad "push misses main's history"
has "$got" "$stale" && bad "push scans the stale ref" || pass "push skips the stale ref"
has "$got" "$pr2" && bad "push scans another branch" || pass "push skips other branches"

got=$(scanned workflow_dispatch)
has "$got" "$old" && ! has "$got" "$stale" && pass "workflow_dispatch: full history, no stale ref" || bad "workflow_dispatch selection"

# A pull_request whose checkout is not a merge commit falls back to the full
# scan from HEAD rather than scanning nothing.
got=$(scanned pull_request)
has "$got" "$old" && ! has "$got" "$stale" && pass "pull_request without a merge commit: full history" || bad "pull_request fallback"

exit "$fail"
