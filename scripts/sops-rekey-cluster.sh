#!/usr/bin/env bash
# The production clusters' SOPS files and their re-key phases, fail-closed (docs/sops-rekey-clusters-runbook.md,
# CODE-139 and CODE-136). One age key pair per cluster covers all of that cluster's files.
#
#   scripts/sops-rekey-cluster.sh list                          the cluster names
#   scripts/sops-rekey-cluster.sh show <cluster>                one line per file: kind<TAB>rule_regex<TAB>file
#   K=<key dir> scripts/sops-rekey-cluster.sh a <cluster>       phase A: add the new recipient to EVERY file
#   K=<key dir> scripts/sops-rekey-cluster.sh b-vars <cluster>  phase B for the `vars` files only: drop the old
#                                                               recipient and make a new data key
#
# kind `vars` files are re-encrypted by this script; kind `connect` files (the 1Password Connect credentials and
# token Secrets) are REPLACED with a new server's credentials by scripts/sops-rekey-connect-replace.py, because
# the old server's credentials must be treated as exposed. Old key: $K/<cluster>-old.txt, new key:
# $K/<cluster>-new.txt (one AGE-SECRET-KEY each).
#
# Preconditions (all checked before anything is changed): a branch that is not main and contains the base
# (default origin/main, SOPS_REKEY_BASE overrides it); no change in the working tree other than .sops.yaml and
# this cluster's files; keys and rules in the expected state; for b-vars, phase A already in the base. Each
# action is skipped when already done, so an interrupted run resumes. b-vars never certifies a data key it did
# not replace (see scripts/sops-rekey-phase.sh). It ends with a proof and prints only file names and good/BAD.
#
# Exit 0: done and proven. Exit 1: refused or a check failed. Exit 2: bad usage.
# Needs bash >= 3.2, git, sops, age-keygen, python3 with PyYAML.
set -euo pipefail

names="k3s-rabbit k8s-vms-daniele kubenuc oc-ampere"

vars_rule() { printf 'clusters/%s/vars/.*\\.sops\\.yaml$' "$1"; }
secrets_rule() { printf 'clusters/%s/apps/1password/secrets/.*\\.sops\\.yaml$' "$1"; }

table() {
  case "$1" in
    kubenuc)
      printf 'vars\t%s\t%s\n' "$(vars_rule kubenuc)" clusters/kubenuc/vars/cluster-vars.sops.yaml
      printf 'connect\t%s\t%s\n' "$(secrets_rule kubenuc)" clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml
      ;;
    k8s-vms-daniele)
      printf 'vars\t%s\t%s\n' "$(vars_rule k8s-vms-daniele)" clusters/k8s-vms-daniele/vars/cluster-vars.sops.yaml
      printf 'connect\t%s\t%s\n' "$(secrets_rule k8s-vms-daniele)" clusters/k8s-vms-daniele/apps/1password/secrets/1password-connect-credentials.sops.yaml
      ;;
    k3s-rabbit)
      printf 'vars\t%s\t%s\n' "$(vars_rule k3s-rabbit)" clusters/k3s-rabbit/vars/cluster-vars.sops.yaml
      printf 'connect\t%s\t%s\n' "$(secrets_rule k3s-rabbit)" clusters/k3s-rabbit/apps/1password/secrets/op-credentials.sops.yaml
      printf 'connect\t%s\t%s\n' "$(secrets_rule k3s-rabbit)" clusters/k3s-rabbit/apps/1password/secrets/onepassword-token.sops.yaml
      ;;
    oc-ampere)
      printf 'vars\t%s\t%s\n' "$(vars_rule oc-ampere)" clusters/oc-ampere/vars/cluster-vars.sops.yaml
      ;;
    *) return 1 ;;
  esac
}

usage() {
  sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}
die() {
  echo "sops-rekey-cluster: $*" >&2
  exit 1
}

case "${1:-}" in
  list)
    for n in $names; do echo "$n"; done
    exit 0
    ;;
  show)
    [ "$#" -eq 2 ] || usage
    table "$2" || { echo "unknown cluster: $2 (see: $0 list)" >&2; exit 2; }
    exit 0
    ;;
  a | b-vars) ;;
  *) usage ;;
esac

[ "$#" -eq 2 ] || usage
phase="$1"
cluster="$2"
table "$cluster" > /dev/null || { echo "unknown cluster: $cluster (see: $0 list)" >&2; exit 2; }
: "${K:?set K to the directory that holds the key files}"
[ -d "$K" ] || die "K is not a directory: $K"
K="$(cd "$K" && pwd)"

here="$(cd "$(dirname "$0")" && pwd)"
top="$(git -C "$here" rev-parse --show-toplevel)"
cd "$top"
base="${SOPS_REKEY_BASE:-origin/main}"
rules="$here/sops-rekey-rules.py"
verify="$here/sops-rekey-verify.sh"

# ---- preconditions on the repository
branch="$(git branch --show-current)"
[ -n "$branch" ] || die "detached HEAD: work on a branch"
[ "$branch" != main ] || die "you are on main: create a branch first (git switch -c chore/sops-rekey-$cluster-phase-$phase)"
git rev-parse --verify --quiet "$base^{commit}" > /dev/null || die "base revision $base is not available (git fetch it, or set SOPS_REKEY_BASE)"
git merge-base --is-ancestor "$base" HEAD || die "this branch does not contain $base: start from an up to date main"
allowed=" .sops.yaml "
while IFS=$'\t' read -r _kind _rule f; do allowed="$allowed$f "; done < <(table "$cluster")
while IFS= read -r line; do
  [ -n "$line" ] || continue
  path="${line:3}"
  case "$allowed" in *" $path "*) ;; *) die "unexpected change in the working tree: $path (only .sops.yaml and this cluster's files may change)" ;; esac
done < <(git status --porcelain --untracked-files=all)

# ---- the keys
old_key="$K/$cluster-old.txt"
new_key="$K/$cluster-new.txt"
for f in "$old_key" "$new_key"; do
  [ -f "$f" ] || die "key file not found: $f"
  [ "$(grep -c '^AGE-SECRET-KEY-' "$f")" -eq 1 ] || die "$f must hold exactly one private key"
done
perm_err="$(python3 -c '
import os, stat, sys
top, kdir, files = os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2]), sys.argv[3:]
if kdir == top or kdir.startswith(top + os.sep):
    print(f"K must be outside the repository: {kdir}")
    sys.exit(1)
for p in [kdir, *files]:
    if os.path.islink(p):
        print(f"refusing symlinked key path: {p}")
        sys.exit(1)
    mode = stat.S_IMODE(os.stat(p).st_mode)
    if mode & 0o077:
        print(f"{p}: permissions {oct(mode)} are group/world accessible (chmod 700 on K, chmod 600 on key files)")
        sys.exit(1)
' "$top" "$K" "$old_key" "$new_key")" || die "$perm_err"
old_pub="$(age-keygen -y "$old_key")"
new_pub="$(age-keygen -y "$new_key")"
[ "$old_pub" != "$new_pub" ] || die "the old and the new key are the same key"

sops_as() { # sops with exactly one key file, no SOPS_* from the environment and no machine default key file
  local keyfile="$1"
  shift
  python3 -c '
import os, shutil, subprocess, sys, tempfile
keyfile, args = sys.argv[1], sys.argv[2:]
home = tempfile.mkdtemp()
try:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_")}
    env.update(HOME=home, XDG_CONFIG_HOME=home, SOPS_AGE_KEY_FILE=keyfile)
    sys.exit(subprocess.run(["sops", *args], env=env).returncode)
finally:
    shutil.rmtree(home, ignore_errors=True)
' "$keyfile" "$@"
}

# Parse sops.age recipients from YAML on stdin; prints sorted comma-separated list.
# Exit 1 if malformed, exit 3 if duplicates exist.
parse_recips() {
  python3 -c '
import sys, yaml
try:
    doc = yaml.safe_load(sys.stdin.read())
    age = doc["sops"]["age"]
    if not isinstance(age, list) or not age:
        sys.exit(1)
    recs = [e["recipient"] for e in age]
except Exception:
    sys.exit(1)
if len(recs) != len(set(recs)):
    sys.exit(3)
print(",".join(sorted(recs)))
'
}

file_has() {
  local want="$1" f="$2" recs
  recs="$(parse_recips < "$f")" || return 1
  case ",$recs," in *,"$want",*) return 0 ;; *) return 1 ;; esac
}
base_recips() {
  local f="$1" content
  content="$(git show "$base:$f" 2> /dev/null)" || return 1
  printf '%s\n' "$content" | parse_recips
}

# the rows this phase works on: all for A, only `vars` for b-vars
rows="$(table "$cluster" | { if [ "$phase" = b-vars ]; then awk -F'\t' '$1=="vars"'; else cat; fi; })"
[ -n "$rows" ] || die "no files for $cluster in phase $phase"
files=""
distinct_rules=""
while IFS=$'\t' read -r _kind rule f; do
  [ -f "$f" ] || die "$f does not exist (run from a checkout of main)"
  files="$files$f"$'\n'
  case "$distinct_rules" in *"$rule"$'\n'*) ;; *) distinct_rules="$distinct_rules$rule"$'\n' ;; esac
done <<< "$rows"

echo "cluster $cluster, phase $phase, branch $branch, base $base"

# ---- validate the whole starting state first, then act
while IFS= read -r rule; do
  [ -n "$rule" ] || continue
  keys="$(python3 "$rules" show --rule "$rule")" || die "cannot read the rule $rule"
  if [ "$phase" = a ]; then
    case "$keys" in "$old_pub" | "$old_pub,$new_pub" | "$new_pub,$old_pub") ;; *) die "rule $rule must list exactly the old key (or old and new when resuming)" ;; esac
  else
    case "$keys" in "$old_pub,$new_pub" | "$new_pub,$old_pub" | "$new_pub") ;; *) die "rule $rule must list exactly old and new (or only new when resuming)" ;; esac
  fi
done <<< "$distinct_rules"
if [[ "$old_pub" < "$new_pub" ]]; then pair_sorted="$old_pub,$new_pub"; else pair_sorted="$new_pub,$old_pub"; fi
while IFS= read -r f; do
  [ -n "$f" ] || continue
  rc=0
  recs="$(parse_recips < "$f")" || rc=$?
  [ "$rc" -ne 3 ] || die "$f lists a recipient more than once (duplicate recipient; fix or reset the file first)"
  [ "$rc" -eq 0 ] || die "$f: cannot parse sops.age recipients"
  if [ "$phase" = a ]; then
    case "$recs" in
      "$old_pub" | "$pair_sorted") ;;
      *) die "$f must list exactly the old key (or old and new when resuming; refusing unexpected/third recipient or phase B state)" ;;
    esac
  else
    case "$recs" in
      "$pair_sorted" | "$new_pub") ;;
      *) die "$f must list exactly old and new (or only new when resuming; do phase A first and remove any unexpected recipient)" ;;
    esac
    b_rc=0
    brecs="$(base_recips "$f")" || b_rc=$?
    [ "$b_rc" -eq 0 ] || die "$base does not have phase A of $f yet (merge phase A and fetch, or set SOPS_REKEY_BASE)"
    case "$brecs" in
      "$pair_sorted" | "$new_pub") ;;
      *) die "$base does not have phase A of $f yet (expected old+new or new-only at $base; merge phase A and fetch, or set SOPS_REKEY_BASE)" ;;
    esac
  fi
done <<< "$files"

while IFS= read -r rule; do
  [ -n "$rule" ] || continue
  keys="$(python3 "$rules" show --rule "$rule")"
  if [ "$phase" = a ]; then
    if [ "$keys" = "$old_pub" ]; then python3 "$rules" add --rule "$rule" --old "$old_pub" --new "$new_pub"; else echo "  rule already lists old and new"; fi
  else
    if [ "$keys" = "$new_pub" ]; then echo "  rule already lists only the new key"; else python3 "$rules" remove --rule "$rule" --old "$old_pub" --new "$new_pub"; fi
  fi
done <<< "$distinct_rules"
while IFS= read -r f; do
  [ -n "$f" ] || continue
  if [ "$phase" = a ]; then
    if file_has "$new_pub" "$f"; then echo "  $f already has the new recipient"; else sops_as "$old_key" rotate -i --add-age "$new_pub" "$f"; echo "  $f now has the new recipient"; fi
  else
    if file_has "$old_pub" "$f"; then
      sops_as "$new_key" rotate -i --rm-age "$old_pub" "$f"
      echo "  $f lost the old recipient and has a new data key"
    elif git diff --quiet "$base" -- "$f"; then
      echo "  $f already has no old recipient and equals $base: already merged"
    else
      # old recipient already gone but the file differs from the base: it may have been changed by something
      # that keeps the data key (sops updatekeys); a changed mac proves nothing, replace the data key now
      sops_as "$new_key" rotate -i "$f"
      echo "  $f had no old recipient but is not the base: its data key was replaced again"
    fi
  fi
done <<< "$files"

# ---- prove it
echo "proof:"
python3 .github/scripts/check-sops-recipients.py --base-ref "$base" | sed 's/^/  /'
fail=0
while IFS= read -r f; do
  [ -n "$f" ] || continue
  if [ "$phase" = a ]; then
    "$verify" decrypt ok "$old_key" "$f" | sed 's/^/  old key: /' || fail=1
  else
    "$verify" decrypt fail "$old_key" "$f" | sed 's/^/  old key: /' || fail=1
  fi
  "$verify" decrypt ok "$new_key" "$f" | sed 's/^/  new key: /' || fail=1
  if git diff --quiet "$base" -- "$f"; then
    echo "  data key: $f equals $base, the phase is already merged there; nothing to rotate"
  else
    "$verify" rotated "$base" "$f" | sed 's/^/  data key: /' || fail=1
  fi
done <<< "$files"
[ "$fail" -eq 0 ] || die "a proof step failed (see above)"
# No `grep -q` on a pipe: it can close the pipe early and, with pipefail, turn a match into "no match".
if git diff HEAD | grep -F 'AGE-SECRET-KEY' > /dev/null; then die "a private key is in the diff; do not commit"; fi
untracked_err="$(python3 -c '
import os, subprocess, sys
r = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z"], capture_output=True, check=True)
for raw in r.stdout.split(b"\0"):
    if not raw:
        continue
    p = os.fsdecode(raw)
    if os.path.isfile(p) and not os.path.islink(p):
        with open(p, "rb") as fh:
            if b"AGE-SECRET-KEY" in fh.read():
                print(f"a private key is in an untracked file: {p}")
                sys.exit(1)
')" || die "$untracked_err"
echo "  no private key in the diff or in an untracked file"
changed="$(git diff HEAD --name-only | tr '\n' ' ')"
if [ -z "$changed" ]; then echo "  no change in the working tree (nothing to commit)"; else echo "  changed: $changed"; fi

echo "OK: phase $phase of $cluster is done and proven."
if [ "$phase" = b-vars ] && table "$cluster" | awk -F'\t' '$1=="connect"{f=1} END{exit !f}'; then
  echo "next: the Connect secrets of $cluster are still old+new; replace them: K=\"\$K\" python3 scripts/sops-rekey-connect-replace.py $cluster"
fi
