#!/bin/sh
# Runs INSIDE the built infra-cd-arc-runner image (see .github/workflows/build-arc-runner.yml).
# Fails on the first problem.
set -eu

test "$(id -u)" = "1001" || { echo "expected uid 1001, got $(id -u)" >&2; exit 1; }
test "$(id -un)" = "runner" || { echo "expected user runner, got $(id -un)" >&2; exit 1; }
test "$(id -g)" = "1001" || { echo "expected gid 1001, got $(id -g)" >&2; exit 1; }

groups="$(id -Gn)"
for forbidden in sudo docker; do
  case " $groups " in
    *" $forbidden "*) echo "runner must not belong to group $forbidden (got: $groups)" >&2; exit 1 ;;
  esac
done

if command -v sudo >/dev/null 2>&1; then
  echo "sudo binary must not be present in image" >&2
  exit 1
fi

test -w /home/runner || { echo "/home/runner is not writable" >&2; exit 1; }
test -x /home/runner/run.sh || { echo "/home/runner/run.sh is not executable" >&2; exit 1; }

node --version
jq --version
python3 --version
curl --version >/dev/null
git --version
unzip -v >/dev/null
python3 -c 'import json, hashlib'

guard=/usr/local/lib/github-runner/job-guard.sh
test "${ACTIONS_RUNNER_HOOK_JOB_STARTED:-}" = "$guard" || { echo "job-started hook not set to $guard" >&2; exit 1; }
test -x "$guard" || { echo "$guard is not executable" >&2; exit 1; }
test ! -w "$guard" || { echo "$guard must not be writable by the runner user" >&2; exit 1; }
"$(dirname "$0")/job-guard-test.sh" "$guard"

echo "smoke test OK"
