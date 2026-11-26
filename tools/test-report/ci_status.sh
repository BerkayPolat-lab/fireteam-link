#!/usr/bin/env bash
# Reports the GitHub Actions CI result for the checked-out commit.
#
# Exit codes follow the test-report convention: 0 every CI run for HEAD succeeded, 1 a run failed
# or was cancelled, 77 not run here (uncommitted changes, HEAD not pushed, CI still running, or gh
# not signed in), because CI results only describe a commit that exists on GitHub.
set -uo pipefail

if [[ -n "$(git status --porcelain)" ]]; then
  echo "not run: the working tree has uncommitted changes, so CI cannot have tested it"
  exit 77
fi
head="$(git rev-parse HEAD)"
if ! runs="$(gh run list --commit "$head" --json workflowName,status,conclusion \
  --jq '.[] | "\(.workflowName) \(.status) \(.conclusion)"' 2>/dev/null)"; then
  echo "not run: gh could not list runs (sign in with 'gh auth login')"
  exit 77
fi
if [[ -z "$runs" ]]; then
  echo "not run: no CI run for ${head:0:7}; push the branch first"
  exit 77
fi
echo "$runs"
if grep -qv " completed " <<<"$runs"; then
  echo "not run: CI is still running for ${head:0:7}"
  exit 77
fi
if grep -qvE " completed success$" <<<"$runs"; then
  exit 1
fi
echo "CI passed for ${head:0:7}"
