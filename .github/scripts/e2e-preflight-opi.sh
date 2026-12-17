#!/usr/bin/env bash
# Refuse, before an e2e run deploys any app, an app that would put a OnePasswordItem in the cluster
# (CODE-152). The validate-* e2e jobs have no 1Password operator and no token, so such an item can
# never resolve there; without this check a non-excluded app that still ships one only fails (if at
# all) at the 30-minute `kubectl wait kustomization --all`.
#
# For every app given, it starts from what the per-app loop of the workflow would hand to Flux:
#   - the mirror directory <mirror_root>/<app> if it exists, otherwise
#   - the real <real_root>/<app>/deploy.y*ml (plus namespace.y*ml, which the k8s-vms fallback applies),
# then follows, transitively:
#   - every `path: ./clusters/...` of a Flux Kustomization found in the files it scans, and
#   - every local `resources:` / `components:` / `bases:` entry of a kustomization.y*ml (block lists, and
#     single-line flow lists such as `resources: [a, b]`).
# It looks for a `kind: OnePasswordItem` line (optionally quoted, optionally a `- kind:` list item or
# followed by a comment) in every .yaml/.yml file reached. Conservative on purpose: a whole directory
# is scanned, not only what its kustomization.yaml lists, and a patch that deletes an item still trips it.
#
# It is a fast tripwire for recognised, committed YAML, NOT a renderer. NOT seen: items rendered by
# Helm; JSON or flow-style manifests; remote kustomize bases; multi-line flow lists; a Flux `path:` in
# flow style or containing spaces; symlinked files and directories (they are not followed); names with
# newlines; and the generic top-level resources the workflows apply before this runs. If one still gets
# through, the missing CRD should fail the run, possibly only at the 30-minute wait: no guarantee.
# A read or parse error while scanning aborts the run (fail closed).
#
# usage (run from the repository root): e2e-preflight-opi.sh <mirror_root> <real_root> [app...]
# Pass only the apps that are NOT in EXCLUDED_APPS. An app that resolves to nothing is ignored here
# (the workflow loop reports it). Exit 0: clean; 1: at least one offender, or a read error aborted the scan
# (the message says which); 2: bad usage.
set -euo pipefail
# Keep `set -e` active inside $(...) so a failing find/grep/awk aborts instead of reading as "no match".
shopt -s inherit_errexit

if [ "$#" -lt 2 ]; then
  echo "usage: $0 <mirror_root> <real_root> [app...]" >&2
  exit 2
fi
mirror_root="$1"
real_root="$2"
shift 2

OPI_PATTERN='^[[:space:]]*(-[[:space:]]+)?kind:[[:space:]]*["'"'"']?OnePasswordItem["'"'"']?[[:space:]]*(#.*)?$'
FLUX_PATH_PATTERN='^[[:space:]]*path:[[:space:]]*["'"'"']?/?(\./)?clusters/[^"'"'"'[:space:]#]+'

# Collapse ./ and ../ and duplicate or trailing slashes, in pure bash (no realpath -m, which is not
# portable). Never globs the path (read -a, not an unquoted expansion).
norm() {
  local part
  local -a out=() parts=()
  IFS=/ read -r -a parts <<< "$1"
  for part in "${parts[@]+"${parts[@]}"}"; do
    case "$part" in
      '' | .) ;;
      ..) if [ "${#out[@]}" -gt 0 ]; then unset 'out[${#out[@]}-1]'; fi ;;
      *) out+=("$part") ;;
    esac
  done
  local IFS=/
  echo "${out[*]-}"
}

# Print the entries of the resources:/components:/bases: lists of a kustomization file.
kustomize_refs() {
  awk '
    { sub(/\r$/, "") }
    /^[[:space:]]*#/ { next }
    /^(resources|components|bases):[[:space:]]*\[/ {
      line = $0
      sub(/^[^[]*\[/, "", line)
      sub(/\].*$/, "", line)
      n = split(line, arr, ",")
      for (i = 1; i <= n; i++) {
        v = arr[i]
        gsub(/["'"'"']/, "", v)
        sub(/^[[:space:]]+/, "", v)
        sub(/[[:space:]]+$/, "", v)
        if (v != "") print v
      }
      inlist = 0
      next
    }
    /^(resources|components|bases):[[:space:]]*(#.*)?$/ { inlist = 1; next }
    /^[^[:space:]#-]/ { inlist = 0 }
    inlist && /^[[:space:]]*-[[:space:]]+/ {
      sub(/^[[:space:]]*-[[:space:]]+/, "")
      sub(/[[:space:]]+#.*$/, "")
      sub(/[[:space:]]+$/, "")
      gsub(/["'"'"']/, "")
      print
    }
  ' "$1"
}

# Scan one app; print offending files, one per line, on stdout.
scan_app() {
  local app="$1" start="" item next file ref candidate listing paths refs rc i=0
  local -a queue=() starts=() files=()
  local -A seen=() hit=()

  if [ -d "$mirror_root/$app" ]; then
    starts+=("$mirror_root/$app")
  else
    for candidate in "$real_root/$app/deploy.yaml" "$real_root/$app/deploy.yml"; do
      if [ -f "$candidate" ]; then start="$candidate"; break; fi
    done
    # An app that resolves to nothing is reported by the workflow loop, not here.
    [ -n "$start" ] || return 0
    starts+=("$start")
    for candidate in "$real_root/$app/namespace.yaml" "$real_root/$app/namespace.yml"; do
      if [ -f "$candidate" ]; then starts+=("$candidate"); fi
    done
  fi

  queue=("${starts[@]}")
  while [ "$i" -lt "${#queue[@]}" ]; do
    item="$(norm "${queue[$i]}")"
    i=$((i + 1))
    [ -n "$item" ] || continue
    if [[ -v seen["$item"] ]]; then continue; fi
    seen["$item"]=1

    files=()
    if [ -d "$item" ]; then
      listing="$(find "$item" -type f \( -name '*.yaml' -o -name '*.yml' \) | sort)"
      if [ -n "$listing" ]; then
        while IFS= read -r file; do files+=("$file"); done <<< "$listing"
      fi
    elif [ -f "$item" ]; then
      files+=("$item")
    fi

    for file in "${files[@]+"${files[@]}"}"; do
      rc=0
      grep -qE "$OPI_PATTERN" "$file" || rc=$?
      case "$rc" in
        0) hit["$file"]=1 ;;
        1) ;;
        *) echo "preflight: cannot read $file" >&2; exit 2 ;;
      esac

      # Flux Kustomization paths (grep exits 1 on no match: fine; any other failure aborts)
      paths="$(grep -hoE "$FLUX_PATH_PATTERN" "$file" || [ "$?" -eq 1 ])"
      if [ -n "$paths" ]; then
        while IFS= read -r next; do
          next="$(norm "$next")"
          [ -n "$next" ] || continue
          if [ -e "$next" ]; then queue+=("$next"); fi
        done < <(printf '%s\n' "$paths" | sed -E 's/^[[:space:]]*path:[[:space:]]*["'"'"']?//')
      fi

      # kustomize resources / components / bases (local entries only)
      case "$(basename "$file")" in
        kustomization.yaml | kustomization.yml)
          refs="$(kustomize_refs "$file")"
          if [ -n "$refs" ]; then
            while IFS= read -r ref; do
              [ -n "$ref" ] || continue
              case "$ref" in *:* | git@*) continue ;; esac
              next="$(norm "$(dirname "$file")/$ref")"
              if [ -e "$next" ]; then queue+=("$next"); fi
            done <<< "$refs"
          fi
          ;;
      esac
    done
  done

  for file in "${!hit[@]}"; do echo "$file"; done | sort
}

failed=0
for app in "$@"; do
  offenders="$(scan_app "$app")"
  if [ -n "$offenders" ]; then
    echo "ERROR: '$app' would put a OnePasswordItem in this cluster:"
    while IFS= read -r line; do echo "  $line"; done <<< "$offenders"
    failed=1
  fi
done

if [ "$failed" -ne 0 ]; then
  echo "This e2e has no 1Password operator and no token (CODE-152), so such an item can never resolve."
  echo "Give the app static test credentials (the pattern of the kubenuc-test forgejo, harbor and nextcloud mirrors:"
  echo "SOPS-encrypted files under clusters/kubenuc-test/test-credentials/) or add a documented EXCLUDED_APPS entry."
  exit 1
fi
echo "Preflight: no OnePasswordItem found for the $# app(s) to deploy."
