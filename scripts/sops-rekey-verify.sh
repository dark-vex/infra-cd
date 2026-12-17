#!/usr/bin/env bash
# Evidence helper for the SOPS re-key runbook (docs/sops-rekey-runbook.md, CODE-139).
# It prints only file names and good/BAD, never a decrypted value and never key material.
#
#   scripts/sops-rekey-verify.sh list <git pathspec>...
#       the tracked REGULAR files that match, NUL-separated (symlinks are skipped: re-key their
#       targets). Use it to feed xargs -0 instead of `git ls-files`.
#   scripts/sops-rekey-verify.sh decrypt ok|fail <age key file> <git pathspec>...
#       every matching file must (ok) or must not (fail) decrypt with exactly that key file. sops is
#       run with an empty HOME and without SOPS_AGE_KEY*, because sops also reads the default key file
#       (e.g. ~/Library/Application Support/sops/age/keys.txt), which would make the proof lie.
#       Phase A: the old and the new key must both be "ok". Phase B: new "ok", old "fail".
#   scripts/sops-rekey-verify.sh rotated <base git revision> <git pathspec>...
#       every matching file must exist at the base revision and have a different sops mac AND a
#       different lastmodified than there, i.e. `sops rotate` really produced a new data key.
#
# Exit 0: every file as expected. Exit 1: at least one file differs. Exit 2: bad usage or no file.
# Needs bash >= 3.2, git, sops. Run from the repository root.
set -euo pipefail

usage() {
  sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

# NUL-separated regular tracked files matching the pathspecs.
regular_files() {
  local rec mode path
  while IFS= read -r -d '' rec; do
    mode="${rec%% *}"
    path="${rec#*$'\t'}"
    case "$mode" in 100644 | 100755) printf '%s\0' "$path" ;; esac
  done < <(git ls-files -z -s -- "$@")
}

# The mac and lastmodified of the sops block of a file's text (read from stdin), YAML or JSON, parsed
# and not grepped: a plain body key that happens to be called "mac" must not count. Prints two lines,
# empty ones when the block or the field is missing. python3 with PyYAML is a runbook prerequisite.
sops_meta() {
  python3 -c '
import json, sys, yaml
text = sys.stdin.read()
try:
    try:
        doc = json.loads(text)          # sops JSON is tab-indented, which a YAML parser refuses
    except ValueError:
        doc = yaml.safe_load(text)
    meta = (doc or {}).get("sops") or {}
except Exception:
    meta = {}
for k in ("mac", "lastmodified"):
    print(meta.get(k, "") if isinstance(meta, dict) else "")
'
}

[ "$#" -ge 2 ] || usage
mode="$1"
shift

case "$mode" in
  list)
    regular_files "$@"
    ;;
  decrypt)
    [ "$#" -ge 3 ] || usage
    expect="$1"
    keyfile="$2"
    shift 2
    case "$expect" in ok | fail) ;; *) usage ;; esac
    [ -f "$keyfile" ] || { echo "key file not found: $keyfile" >&2; exit 2; }
    keyfile="$(cd "$(dirname "$keyfile")" && pwd)/$(basename "$keyfile")"
    n=0
    bad=0
    while IFS= read -r -d '' f; do
      n=$((n + 1))
      empty_home="$(mktemp -d)"
      # Only this key file may be used; the output is discarded, only the exit status counts.
      if env -u SOPS_AGE_KEY -u SOPS_AGE_KEY_CMD -u SOPS_AGE_SSH_PRIVATE_KEY_FILE \
        HOME="$empty_home" XDG_CONFIG_HOME="$empty_home" SOPS_AGE_KEY_FILE="$keyfile" \
        sops -d "$f" > /dev/null 2>&1; then
        got=ok
      else
        got=fail
      fi
      rm -rf "$empty_home"
      if [ "$got" = "$expect" ]; then
        echo "  good  $f: decrypt=$got"
      else
        echo "  BAD   $f: decrypt=$got, expected $expect"
        bad=$((bad + 1))
      fi
    done < <(regular_files "$@")
    [ "$n" -gt 0 ] || { echo "no tracked regular file matches" >&2; exit 2; }
    echo "$n file(s) checked, $bad unexpected"
    [ "$bad" -eq 0 ]
    ;;
  rotated)
    base="$1"
    shift
    [ "$#" -ge 1 ] || usage
    git rev-parse --verify --quiet "$base^{commit}" > /dev/null || { echo "not a commit: $base" >&2; exit 2; }
    n=0
    bad=0
    while IFS= read -r -d '' f; do
      n=$((n + 1))
      if ! old_text="$(git show "$base:$f" 2> /dev/null)"; then
        echo "  BAD   $f: does not exist at $base, nothing to compare with"
        bad=$((bad + 1))
        continue
      fi
      { read -r mac_new; read -r lm_new; } < <(sops_meta < "$f")
      { read -r mac_old; read -r lm_old; } < <(printf '%s\n' "$old_text" | sops_meta)
      if [ -z "$mac_new" ] || [ -z "$lm_new" ]; then
        echo "  BAD   $f: no sops mac or lastmodified found"
        bad=$((bad + 1))
      elif [ "$mac_new" = "$mac_old" ] || [ "$lm_new" = "$lm_old" ]; then
        what=""
        [ "$mac_new" = "$mac_old" ] && what="mac "
        [ "$lm_new" = "$lm_old" ] && what="${what}lastmodified"
        echo "  BAD   $f: unchanged since $base: ${what} (not rotated)"
        bad=$((bad + 1))
      else
        echo "  good  $f: mac and lastmodified both changed"
      fi
    done < <(regular_files "$@")
    [ "$n" -gt 0 ] || { echo "no tracked regular file matches" >&2; exit 2; }
    echo "$n file(s) checked, $bad unexpected"
    [ "$bad" -eq 0 ]
    ;;
  *) usage ;;
esac
