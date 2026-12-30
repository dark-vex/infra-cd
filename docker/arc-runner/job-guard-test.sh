#!/bin/bash
# Behaviour test for job-guard.sh, run by the ARC smoke test and by Molecule. It kills processes
# named Runner.Worker: run it only in a throwaway container. Usage: job-guard-test.sh <guard>
set -u
guard=$1
work=$(mktemp -d -p /var/tmp) # not /tmp: often mounted noexec
trap 'rm -rf "$work"' EXIT
# A stand-in for the worker: a shell whose program name is Runner.Worker. It runs the guard the
# way the runner runs a hook (bash -e), records that the "steps" would run, and exits with the
# hook's status.
cp /bin/bash "$work/Runner.Worker"
export STEPS="$work/steps-ran"
failures=0
"$work/Runner.Worker" -c true || { echo "cannot run the stand-in worker in $work" >&2; exit 1; }

payload() { printf '%s' "$2" >"$work/$1.json"; }
payload same '{"repository":{"id":1},"pull_request":{"head":{"repo":{"id":1,"full_name":"owner/repo"}}}}'
payload fork '{"repository":{"id":1},"pull_request":{"head":{"repo":{"id":2,"full_name":"other/repo"}}}}'
payload gone '{"repository":{"id":1},"pull_request":{"head":{"repo":null}}}'
payload samename '{"repository":{"id":1},"pull_request":{"head":{"repo":{"id":2,"full_name":"owner/repo"}}}}'
payload push '{"repository":{"id":1}}'
payload broken '{"repository":'
payload list '[]'

check() { # <expected: run|refused> <event> <payload> [guard arguments]
  local expected=$1 event=$2 file=$3 got status
  shift 3
  rm -f "$STEPS"
  # shellcheck disable=SC2016 # expanded by the stand-in worker, not here
  { GITHUB_EVENT_NAME=$event GITHUB_EVENT_PATH="$work/$file.json" GITHUB_REPOSITORY=owner/repo \
    timeout 30 "$work/Runner.Worker" -c 'bash --noprofile --norc -e -o pipefail "$0" "$@"; s=$?; : >"$STEPS"; exit $s' \
    "$guard" "$@"; } >/dev/null 2>&1
  status=$?
  # "run" needs a successful hook, "refused" a killed worker: anything else is a failure.
  if [ -e "$STEPS" ] && [ "$status" -eq 0 ]; then
    got=run
  elif [ ! -e "$STEPS" ] && [ "$status" -eq 137 ]; then
    got=refused
  else
    got="hook status $status"
  fi
  if [ "$got" = "$expected" ]; then
    echo "ok   $event $file $* -> $got"
  else
    echo "FAIL $event $file $* -> $got, expected $expected" >&2
    failures=$((failures + 1))
  fi
}

check run pull_request same
check run push push
check run schedule push
check run workflow_dispatch push
check refused pull_request fork
check refused pull_request gone
check refused pull_request samename
check refused pull_request push
check refused pull_request broken
check refused pull_request list
check refused pull_request missing
check refused push broken
check refused push fork
check refused pull_request_target same
check refused pull_request_review same
check refused "" same
check refused push push refuse "asked to"

# With no Runner.Worker to kill, the guard must hold the job (timeout ends it: status 124).
rm -f "$STEPS"
# shellcheck disable=SC2016 # expanded by the inner shell
timeout 5 bash -c '"$0" refuse "no worker here"; : >"$STEPS"' "$guard" >/dev/null 2>&1
status=$?
if [ ! -e "$STEPS" ] && [ "$status" -eq 124 ]; then
  echo "ok   no worker -> held"
else
  echo "FAIL no worker -> status $status, expected the guard to block" >&2
  failures=$((failures + 1))
fi

[ "$failures" -eq 0 ] || { echo "$failures job-guard case(s) failed" >&2; exit 1; }
echo "job-guard test OK"
