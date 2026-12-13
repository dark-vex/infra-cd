#!/usr/bin/env bash
# Tests for e2e-preflight-opi.sh (CODE-152). Builds a throwaway repository skeleton in a temp
# directory, so it needs nothing from the real tree. Run: .github/scripts/test-e2e-preflight-opi.sh
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")" && pwd)/e2e-preflight-opi.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cd "$TMP"

MIRROR=clusters/kubenuc-test/apps
REAL=clusters/kubenuc/apps
passed=0
failed=0

# mk <path> [content]: create a file (content defaults to a harmless ConfigMap)
mk() {
  mkdir -p "$(dirname "$1")"
  printf '%s' "${2-$'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: c\n'}" > "$1"
}
OPI=$'apiVersion: onepassword.com/v1\nkind: OnePasswordItem\nmetadata:\n  name: x\n  namespace: x\nspec:\n  itemPath: vaults/v/items/i\n'
kust() { # kust <name> <path>
  printf 'apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: %s\n  namespace: flux-system\nspec:\n  interval: 15m\n  sourceRef:\n    kind: GitRepository\n    name: flux-system\n  path: %s\n  prune: true\n' "$1" "$2"
}

# check <label> <expected rc> <text the output must contain or ""> <app...>
check() {
  local label="$1" want="$2" needle="$3" rc=0 out
  shift 3
  out="$(bash "$SCRIPT" "$MIRROR" "$REAL" "$@" 2>&1)" || rc=$?
  if [ "$rc" -eq "$want" ] && { [ -z "$needle" ] || grep -qF -- "$needle" <<< "$out"; }; then
    passed=$((passed + 1))
    echo "PASS $label"
  else
    failed=$((failed + 1))
    echo "FAIL $label (rc=$rc, wanted $want, needle '$needle')"
    echo "$out" | sed 's/^/     /' | head -8
  fi
}

# --- clean cases
mk "$MIRROR/clean/deploy.yaml" "$(kust clean ./clusters/kubenuc/apps/clean/manifests)"
mk "$REAL/clean/manifests/cm.yml"
check "clean mirror passes" 0 "" clean
check "no apps given passes" 0 ""
check "unknown app is left to the workflow loop" 0 "" does-not-exist

# --- offenders reached through a Flux path
mk "$MIRROR/viaflux/deploy.yaml" "$(kust a ./clusters/kubenuc/apps/viaflux/secrets)"
mk "$REAL/viaflux/secrets/item.yml" "$OPI"
check "mirror -> path ./ to a dir with an item" 1 "viaflux/secrets/item.yml" viaflux

mk "$MIRROR/noprefix/deploy.yaml" "$(kust a clusters/kubenuc/apps/noprefix/secrets)"
mk "$REAL/noprefix/secrets/item.yml" "$OPI"
check "path without ./" 1 "noprefix/secrets/item.yml" noprefix

mk "$MIRROR/slash/deploy.yaml" "$(kust a '/clusters/kubenuc/apps/slash/secrets/')"
mk "$REAL/slash/secrets/item.yml" "$OPI"
check "path with leading and trailing slash" 1 "slash/secrets/item.yml" slash

mk "$MIRROR/quotedpath/deploy.yaml" "$(kust a '"./clusters/kubenuc/apps/quotedpath/secrets"')"
mk "$REAL/quotedpath/secrets/item.yml" "$OPI"
check "quoted path" 1 "quotedpath/secrets/item.yml" quotedpath

mk "$MIRROR/chain/deploy.yaml" "$(kust a ./clusters/kubenuc/apps/chain-a)"
mk "$REAL/chain-a/nested.yaml" "$(kust b ./clusters/kubenuc/apps/chain-b)"
mk "$REAL/chain-b/item.yml" "$OPI"
check "transitive: mirror -> A -> B holds the item" 1 "chain-b/item.yml" chain

# --- offenders in the start set itself
mk "$MIRROR/direct/item.yml" "$OPI"
check "item directly in the mirror dir" 1 "direct/item.yml" direct

mk "$REAL/realapp/deploy.yaml" "$(kust r ./clusters/kubenuc/apps/realapp/secrets)"
mk "$REAL/realapp/secrets/item.yml" "$OPI"
check "real fallback deploy.yaml -> secrets dir" 1 "realapp/secrets/item.yml" realapp

mk "$REAL/realyml/deploy.yml" "$(kust r ./clusters/kubenuc/apps/realyml/secrets)"
mk "$REAL/realyml/secrets/item.yml" "$OPI"
check "real fallback deploy.yml variant" 1 "realyml/secrets/item.yml" realyml

mk "$REAL/withns/deploy.yaml" "$(kust r ./clusters/kubenuc/apps/withns/manifests)"
mk "$REAL/withns/manifests/cm.yml"
mk "$REAL/withns/namespace.yaml" "$OPI"
check "real fallback namespace file holding an item" 1 "withns/namespace.yaml" withns

# --- kustomize references that leave the scanned directory
mk "$MIRROR/komp/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/komp/manifests)"
mk "$REAL/komp/manifests/kustomization.yaml" $'apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources:\n  - cm.yml\ncomponents:\n  - ../../../components/shared\n'
mk "$REAL/komp/manifests/cm.yml"
mk "clusters/kubenuc/components/shared/item.yml" "$OPI"
check "kustomize components: ../ outside the dir" 1 "components/shared/item.yml" komp

mk "$MIRROR/kres/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/kres/manifests)"
mk "$REAL/kres/manifests/kustomization.yml" $'resources:\n- ../other.yml\n# - ../ignored.yml\n'
mk "$REAL/kres/other.yml" "$OPI"
check "kustomize resources: file reference, list at column 0, .yml name" 1 "kres/other.yml" kres

mk "$MIRROR/kremote/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/kremote/manifests)"
mk "$REAL/kremote/manifests/kustomization.yaml" $'resources:\n  - https://example.invalid/base.yaml\n  - git@example.invalid:o/r.git//p\n  - cm.yml\n'
mk "$REAL/kremote/manifests/cm.yml"
check "remote kustomize bases are skipped, not crashed on" 0 "" kremote

# --- kustomize reference parsing edge cases (all found in review)
mk "$MIRROR/kcrlf/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/kcrlf/manifests)"
mk "$REAL/kcrlf/manifests/kustomization.yaml" $'resources:\r\n  - ../secrets\r\n'
mk "$REAL/kcrlf/secrets/item.yml" "$OPI"
check "kustomization with CRLF line endings" 1 "kcrlf/secrets/item.yml" kcrlf

mk "$MIRROR/khdr/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/khdr/manifests)"
mk "$REAL/khdr/manifests/kustomization.yaml" $'resources: # local ones\n  - ../secrets\n'
mk "$REAL/khdr/secrets/item.yml" "$OPI"
check "resources: header followed by a comment" 1 "khdr/secrets/item.yml" khdr

mk "$MIRROR/ktrail/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/ktrail/manifests)"
mk "$REAL/ktrail/manifests/kustomization.yaml" $'resources:\n  - ../secrets   \n'
mk "$REAL/ktrail/secrets/item.yml" "$OPI"
check "trailing spaces after a resources entry" 1 "ktrail/secrets/item.yml" ktrail

mk "$MIRROR/kflow/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/kflow/manifests)"
mk "$REAL/kflow/manifests/kustomization.yaml" $'resources: [cm.yml, "../secrets"]\n'
mk "$REAL/kflow/manifests/cm.yml"
mk "$REAL/kflow/secrets/item.yml" "$OPI"
check "single-line flow list resources: [a, b]" 1 "kflow/secrets/item.yml" kflow

mk "$MIRROR/kglob/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/kglob/manifests)"
mk "$REAL/kglob/manifests/kustomization.yaml" $'resources:\n  - "*.yml"\n'
mk "$REAL/kglob/manifests/cm.yml"
check "a glob character in a reference is not expanded" 0 "" kglob

mk "$MIRROR/knoyaml/deploy.yaml" "$(kust k ./clusters/kubenuc/apps/knoyaml/empty)"
mkdir -p "$REAL/knoyaml/empty"
check "a referenced directory without any yaml" 0 "" knoyaml

# --- patterns
mk "$MIRROR/quotedkind/item.yml" "${OPI/kind: OnePasswordItem/kind: \"OnePasswordItem\"}"
check "quoted kind" 1 "quotedkind/item.yml" quotedkind

mk "$MIRROR/trailing/item.yml" "${OPI/kind: OnePasswordItem/kind: OnePasswordItem # secret from the vault}"
check "kind followed by a comment" 1 "trailing/item.yml" trailing

mk "$MIRROR/listform/items.yml" $'items:\n  - kind: OnePasswordItem\n    metadata:\n      name: x\n'
check "- kind: list form" 1 "listform/items.yml" listform

mk "$MIRROR/crlf/item.yml" "${OPI//$'\n'/$'\r\n'}"
check "CRLF line endings" 1 "crlf/item.yml" crlf

mk "$MIRROR/commented/note.yml" $'# kind: OnePasswordItem is not used here\napiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: c\n'
check "a commented-out kind does not trip it" 0 "" commented

mk "$MIRROR/loop/deploy.yaml" "$(kust loop ./clusters/kubenuc-test/apps/loop)"
check "a self-referencing path terminates" 0 "" loop

# --- several apps
check "two apps, one bad: fails and names only the bad one" 1 "direct/item.yml" clean direct
out="$(bash "$SCRIPT" "$MIRROR" "$REAL" clean direct 2>&1 || true)"
if grep -q "clean/" <<< "$out"; then
  failed=$((failed + 1)); echo "FAIL the clean app is not named as an offender"
else
  passed=$((passed + 1)); echo "PASS the clean app is not named as an offender"
fi

# a bare call (no roots) must be a usage error
rc=0; bash "$SCRIPT" >/dev/null 2>&1 || rc=$?
if [ "$rc" -eq 2 ]; then passed=$((passed + 1)); echo "PASS bare call exits 2"; else failed=$((failed + 1)); echo "FAIL bare call exits $rc"; fi

echo
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
