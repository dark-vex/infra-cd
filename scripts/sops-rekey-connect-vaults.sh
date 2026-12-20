#!/usr/bin/env bash
# Which vaults does a cluster's 1Password operator read? (docs/sops-rekey-clusters-runbook.md, CODE-136/139)
#
#   scripts/sops-rekey-connect-vaults.sh <cluster> [--consumers]
#
# Prints, one per line, "<number of OnePasswordItem objects> <vault>" for the vaults that the cluster's
# OnePasswordItem manifests in git reference (`itemPath: vaults/<vault>/items/<item>`). The new Connect
# server of that cluster must be granted AT LEAST these vaults, or the operator will fail to sync the items
# of a vault it cannot read. The output goes to your terminal only; do not paste or commit it.
#
# With --consumers it also lists literal vault values that terraform/ and ansible/ name (`vault = "..."`,
# `vault: ...`), because the tokens of Terraform CI and Ansible need vaults too. These are CANDIDATES ONLY:
# variables, locals, Jinja expressions and JSON-quoted keys are NOT resolved, so values may be missing as well
# as extra (check the code and the 1Password console). This script only scans clusters/<cluster>/ for
# OnePasswordItem `itemPath:` lines; any future annotation-based items or shared bases outside that tree would
# need to be checked separately.
#
# Fail-closed: if any `itemPath` line cannot be read as vaults/<vault>/items/<item> the script stops (printing
# file:line only, never values), because a vault would be missing from the answer. Exit 0: ok (also when the
# cluster has no items: it says so). Exit 1: an unreadable itemPath. Exit 2: bad usage or unknown cluster.
# Needs bash >= 3.2 and git. Run from anywhere inside the repository.
set -euo pipefail

[ "$#" -ge 1 ] && [ "$#" -le 2 ] || { sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
cluster="$1"
consumers=0
if [ "$#" -eq 2 ]; then
  [ "$2" = "--consumers" ] || { echo "unknown option: $2" >&2; exit 2; }
  consumers=1
fi
case "$cluster" in */* | '' | .*) echo "bad cluster name: $cluster" >&2; exit 2 ;; esac

here="$(cd "$(dirname "$0")" && pwd)"
cd "$(git -C "$here" rev-parse --show-toplevel)"
[ -d "clusters/$cluster" ] || { echo "unknown cluster: $cluster" >&2; exit 2; }

consumer_candidates() {
  [ "$consumers" -eq 1 ] || return 0
  echo "-- literal vault values in terraform/ and ansible/ (candidates; variables are not resolved):"
  git grep -hioE "vault[a-z_0-9]*[[:space:]]*[:=][[:space:]]*[\"']?[A-Za-z0-9_.-]+" -- terraform ansible \
    | sed -E "s/^[Vv][Aa][Uu][Ll][Tt][A-Za-z_0-9]*[[:space:]]*[:=][[:space:]]*[\"']?//" \
    | grep -vE '^(local|var|data|true|false|null|each)(\.|$)' | sort | uniq -c | sed -E 's/^[[:space:]]+//' || true
}

lines="$(git grep -h 'itemPath' -- "clusters/$cluster" || true)"
if [ -z "$lines" ]; then
  echo "no OnePasswordItem references in clusters/$cluster"
  consumer_candidates
  exit 0
fi

total="$(printf '%s\n' "$lines" | grep -c .)"
parsed="$(printf '%s\n' "$lines" | sed -nE 's/^[[:space:]]*itemPath:[[:space:]]*"?vaults\/([^\/" ]+)\/items\/[^\/" ]+"?[[:space:]]*(#.*)?$/\1/p')"
n="$(printf '%s\n' "$parsed" | grep -c . || true)"
if [ "$n" -ne "$total" ]; then
  echo "$((total - n)) of $total itemPath line(s) in clusters/$cluster are not of the form vaults/<vault>/items/<item>; fix or list them by hand:" >&2
  git grep -n 'itemPath' -- "clusters/$cluster" \
    | grep -vE '^[^:]+:[0-9]+:[[:space:]]*itemPath:[[:space:]]*"?vaults/[^/" ]+/items/[^/" ]+"?[[:space:]]*(#.*)?$' \
    | cut -d: -f1,2 | sed 's/^/  /' >&2 || true
  exit 1
fi
printf '%s\n' "$parsed" | sort | uniq -c | sed -E 's/^[[:space:]]+//'
consumer_candidates
