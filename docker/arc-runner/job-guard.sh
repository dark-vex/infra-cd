#!/bin/bash
# ACTIONS_RUNNER_HOOK_JOB_STARTED guard (CODE-187): refuses jobs from forks on the runner itself.
# One file for both runner kinds: baked into the ARC image, and installed by ansible/github-runner.
#
# Exiting non-zero is NOT enough: the runner still runs the steps marked `if: always()` after a
# failed hook (actions/runner#2811), and a fork writes its own workflow. So a refused job has its
# Runner.Worker killed; the listener then fails the job and no step runs. If that is not
# possible, the guard never returns.
#
# Everything read here comes from GitHub (the github context and the payload file); a workflow's
# `env:` is not passed to hooks. Anything unreadable or unexpected refuses the job.
#
#   job-guard.sh                check the current job
#   job-guard.sh refuse WHY     refuse it outright

allowed() {
  case "${GITHUB_EVENT_NAME:-}" in
    push | schedule | workflow_dispatch | pull_request) ;;
    *) return 1 ;;
  esac
  /usr/bin/python3 -I - "$GITHUB_EVENT_NAME" "${GITHUB_EVENT_PATH:-}" "${GITHUB_REPOSITORY:-}" <<'PY'
import json
import sys

name, path, repo = sys.argv[1:4]
with open(path, encoding="utf-8") as handle:
    event = json.load(handle)
if not isinstance(event, dict):
    sys.exit(1)
if name != "pull_request" and "pull_request" not in event:
    sys.exit(0)
head = event["pull_request"]["head"]["repo"]  # null once a fork is deleted: raises, refused
base_id = event["repository"]["id"]
same = type(base_id) is int and head["id"] == base_id and head["full_name"].lower() == repo.lower()
sys.exit(0 if same else 1)
PY
}

# Basename of the program a process runs; an updated binary shows as "name (deleted)".
program() {
  local exe
  exe=$(readlink "/proc/$1/exe" 2>/dev/null)
  exe=${exe% (deleted)}
  printf '%s' "${exe##*/}"
}

parent() {
  local key value
  while read -r key value; do
    if [ "$key" = "PPid:" ]; then
      printf '%s' "$value"
      return
    fi
  done 2>/dev/null <"/proc/$1/status"
}

refuse() {
  set +e
  local reason="Refused by the runner: $1"
  echo "::error::$reason"
  # The runner's report of a killed worker does not carry a hook's output, so also leave the
  # reason in the host's journal (VMs) or the pod log (ARC). Both are best effort.
  logger -t job-guard -- "$reason" 2>/dev/null
  { echo "job-guard: $reason" >/proc/1/fd/2; } 2>/dev/null
  local pid=$PPID
  while [ -n "$pid" ] && [ "$pid" -gt 1 ]; do
    if [ "$(program "$pid")" = "Runner.Worker" ] && kill -KILL "$pid"; then
      exit 1
    fi
    pid=$(parent "$pid")
  done
  # The worker was not found or could not be killed. Returning would let `if: always()` steps
  # run, so never return: no later step starts while the hook is running.
  echo "::error::$reason (the worker could not be stopped, holding the job here)"
  while :; do
    sleep 60
  done
}

if [ "${1:-}" = "refuse" ]; then
  refuse "${2:-no reason given}"
fi
if allowed; then
  exit 0
fi
refuse "this runner only takes jobs from the repository itself (event: ${GITHUB_EVENT_NAME:-unknown})"
