#!/usr/bin/env bash
# One phase of the re-key of one Terraform stack, fail-closed (docs/sops-rekey-terraform-runbook.md, CODE-139).
#
#   K=<key directory> scripts/sops-rekey-phase.sh a <stack>      phase A: add the new recipient
#   K=<key directory> scripts/sops-rekey-phase.sh b <stack>      phase B: remove the old one, new data key
#
# Reads the old private key from $K/<stack>-old.txt and the new one from $K/<stack>-new.txt (one
# AGE-SECRET-KEY per file). `scripts/sops-rekey-stacks.sh list` names the stacks.
#
# Preconditions, all checked BEFORE anything is changed: a branch (not main, not detached) that contains the
# base revision (default origin/main); no change in the working tree other than .sops.yaml and the files of
# the stacks of the table (a two-stack split edits two of them); for phase B, a base that already has phase A.
# Then it validates the keys, the rule and the file, and acts, each action only if not already done, so an
# interrupted run just continues. Phase B always ends with a data key that was replaced by THIS run unless the
# file already equals the base (then the phase was merged earlier and there is nothing to do). Finally it
# proves the result: the guardrail, which keys decrypt, that no private key is in the diff or in an untracked
# file. It prints only file names and good/BAD.
#
# SOPS_REKEY_BASE=<git revision> overrides the base (default origin/main).
# Exit 0: the phase is done and proven. Exit 1: refused or a check failed. Exit 2: bad usage.
# Needs bash >= 3.2, git, sops, age-keygen, python3 with PyYAML. Run from anywhere inside the repository.
set -euo pipefail

usage() {
  sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}
die() {
  echo "sops-rekey-phase: $*" >&2
  exit 1
}

[ "$#" -eq 2 ] || usage
phase="$1"
stack="$2"
case "$phase" in a | b) ;; *) usage ;; esac
: "${K:?set K to the directory that holds the key files}"
[ -d "$K" ] || die "K is not a directory: $K"
K="$(cd "$K" && pwd)"

here="$(cd "$(dirname "$0")" && pwd)"
cd "$(git -C "$here" rev-parse --show-toplevel)"
base="${SOPS_REKEY_BASE:-origin/main}"
stacks="$here/sops-rekey-stacks.sh"
rules="$here/sops-rekey-rules.py"
verify="$here/sops-rekey-verify.sh"

row="$("$stacks" show "$stack")" || die "unknown stack $stack"
IFS=$'\t' read -r rule file secret wf backend <<< "$row"

# ---- preconditions on the repository
branch="$(git branch --show-current)"
[ -n "$branch" ] || die "detached HEAD: work on a branch"
[ "$branch" != main ] || die "you are on main: create a branch first (git switch -c chore/sops-rekey-$stack-phase-$phase)"
git rev-parse --verify --quiet "$base^{commit}" > /dev/null || die "base revision $base is not available (git fetch it, or set SOPS_REKEY_BASE)"
git merge-base --is-ancestor "$base" HEAD || die "this branch does not contain $base: start from an up to date main"
allowed=" .sops.yaml "
for s in $("$stacks" list); do
  r="$("$stacks" show "$s")"
  allowed="$allowed$(printf '%s' "$r" | cut -f2) .github/workflows/$(printf '%s' "$r" | cut -f4) "
done
while IFS= read -r line; do
  [ -n "$line" ] || continue
  path="${line:3}"
  case "$allowed" in
    *" $path "*) ;;
    *) die "unexpected change in the working tree: $path (only .sops.yaml and the stack files may change; commit or stash the rest)" ;;
  esac
done < <(git status --porcelain --untracked-files=all)
[ -f "$file" ] || die "$file does not exist (run from a checkout of main)"

# ---- the keys
old_key="$K/$stack-old.txt"
new_key="$K/$stack-new.txt"
for f in "$old_key" "$new_key"; do
  [ -f "$f" ] || die "key file not found: $f"
  [ "$(grep -c '^AGE-SECRET-KEY-' "$f")" -eq 1 ] || die "$f must hold exactly one private key"
done
old_pub="$(age-keygen -y "$old_key")"
new_pub="$(age-keygen -y "$new_key")"
[ "$old_pub" != "$new_pub" ] || die "the old and the new key are the same key"

rule_keys="$(python3 "$rules" show --rule "$rule")" || die "cannot read the rule of $stack"
file_has() { grep -q "$1" "$file"; }
base_file_has() { git show "$base:$file" 2> /dev/null | grep -q "$1"; }
sops_as() { # sops with exactly one key file, nothing from the environment or the machine's default key file
  local keyfile="$1" empty_home rc=0
  shift
  empty_home="$(mktemp -d)"
  env -u SOPS_AGE_KEY -u SOPS_AGE_KEY_CMD -u SOPS_AGE_SSH_PRIVATE_KEY_FILE \
    HOME="$empty_home" XDG_CONFIG_HOME="$empty_home" SOPS_AGE_KEY_FILE="$keyfile" sops "$@" || rc=$?
  rm -rf "$empty_home"
  return "$rc"
}

echo "stack $stack ($file, backend $backend, workflow $wf), phase $phase, branch $branch, base $base"

if [ "$phase" = a ]; then
  file_has "$old_pub" || die "the old key is not a recipient of $file (wrong key file, or phase B already done)"
  case "$rule_keys" in
    "$old_pub" | "$old_pub,$new_pub" | "$new_pub,$old_pub") ;;
    *) die "the rule of $stack must list exactly the old key (or old and new when resuming); it lists $(printf '%s' "$rule_keys" | tr ',' '\n' | wc -l | tr -d ' ') recipient(s)" ;;
  esac
  if [ "$rule_keys" = "$old_pub" ]; then
    python3 "$rules" add --rule "$rule" --old "$old_pub" --new "$new_pub"
  else
    echo "  rule already lists old and new"
  fi
  if file_has "$new_pub"; then
    echo "  $file already has the new recipient"
  else
    sops_as "$old_key" rotate -i --add-age "$new_pub" "$file"
    echo "  $file now has the new recipient"
  fi
else
  file_has "$new_pub" || die "the new key is not a recipient of $file: do phase A first"
  base_file_has "$new_pub" || die "$base does not have phase A of $stack yet (merge phase A and fetch, or set SOPS_REKEY_BASE)"
  case "$rule_keys" in
    "$old_pub,$new_pub" | "$new_pub,$old_pub" | "$new_pub") ;;
    *) die "the rule of $stack must list exactly old and new (or only new when resuming); it lists $(printf '%s' "$rule_keys" | tr ',' '\n' | wc -l | tr -d ' ') recipient(s)" ;;
  esac
  if [ "$rule_keys" = "$new_pub" ]; then
    echo "  rule already lists only the new key"
  else
    python3 "$rules" remove --rule "$rule" --old "$old_pub" --new "$new_pub"
  fi
  if file_has "$old_pub"; then
    sops_as "$new_key" rotate -i --rm-age "$old_pub" "$file"
    echo "  $file lost the old recipient and has a new data key"
  elif git diff --quiet "$base" -- "$file"; then
    echo "  $file already has no old recipient and equals $base: this phase is already merged"
  else
    # The old recipient is already gone but the file differs from the base: it may have been changed by
    # something that keeps the data key (sops updatekeys), and a changed mac proves nothing. Replace the data
    # key now, with the only recipient left.
    sops_as "$new_key" rotate -i "$file"
    echo "  $file had no old recipient but is not the base: its data key was replaced again"
  fi
fi

# ---- prove it
echo "proof:"
python3 .github/scripts/check-sops-recipients.py --base-ref "$base" | sed 's/^/  /'
if [ "$phase" = a ]; then
  "$verify" decrypt ok "$old_key" "$file" | sed 's/^/  old key: /'
else
  "$verify" decrypt fail "$old_key" "$file" | sed 's/^/  old key: /'
fi
"$verify" decrypt ok "$new_key" "$file" | sed 's/^/  new key: /'
if git diff --quiet "$base" -- "$file"; then
  echo "  data key: $file equals $base, the phase is already merged there; nothing to rotate"
else
  "$verify" rotated "$base" "$file" | sed 's/^/  data key: /'
fi
# No `grep -q` on a pipe: it can close the pipe early, git diff then dies of SIGPIPE and pipefail turns a
# match into "no match".
if git diff HEAD | grep -F 'AGE-SECRET-KEY' > /dev/null; then
  die "a private key is in the diff; do not commit"
fi
untracked="$(git ls-files --others --exclude-standard -z | xargs -0 grep -l -F 'AGE-SECRET-KEY' 2> /dev/null || true)"
[ -z "$untracked" ] || die "a private key is in an untracked file: $untracked"
echo "  no private key in the diff or in an untracked file"
changed="$(git diff HEAD --name-only | tr '\n' ' ')"
if [ -z "$changed" ]; then
  echo "  no change in the working tree (nothing to commit)"
else
  echo "  changed: $changed"
fi

echo "OK: phase $phase of $stack is done and proven."
if [ "$phase" = a ]; then
  echo "next: grep -h '^AGE-SECRET-KEY-' \"\$K/$stack-old.txt\" \"\$K/$stack-new.txt\" | gh secret set $secret --env terraform-prod --repo dark-vex/infra-cd"
else
  echo "next (when the plan is proven, or after the migration for an hcp stack): grep -h '^AGE-SECRET-KEY-' \"\$K/$stack-new.txt\" | gh secret set $secret --env terraform-prod --repo dark-vex/infra-cd"
fi
