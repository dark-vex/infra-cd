# SOPS age re-key runbook: production clusters, with the 1Password Connect replacement (CODE-139, CODE-136)

The companion of `docs/sops-rekey-runbook.md` (the idea, the hygiene rules, phase A and B, why `sops rotate`) and
`docs/sops-rekey-terraform-runbook.md`. This one covers the four production clusters, `oc-ampere`, `k3s-rabbit`,
`k8s-vms-daniele` and `kubenuc`, and the parts that are different for them. Everything that touches a private key,
a kubeconfig or 1Password is done by the owner. Nobody else sees a key and nobody else writes to a cluster.

**Already proven for Flux on the test clusters:** the e2e jobs of #2648 and #2649 decrypted the re-keyed files with
a two-line `age.agekey` (old and new together) and then with the new key alone, with the same `sops-age` Secret
shape and the same Kustomization decryption config as here, so steps 2 and 6 are not a first. What is **not**
proven anywhere yet is the production `kustomize-controller` version, the Connect swap, and `k3s-rabbit`. The
owner's overall list of what waits is `docs/code139-owner-checklist.md`; the 1Password console steps for the new
Connect servers and tokens are the checklist on CODE-136 (comment 19759), which this runbook does not repeat.

## What is different for the production clusters

1. **Two Flux Kustomizations decrypt, with a Secret that is not in git.** In every cluster `cluster-vars` (the
   `vars` directory) and, where there is a 1Password operator, `1password-secrets` (the Connect secrets) both use
   `decryption: {provider: sops, secretRef: {name: sops-age}}`. The `sops-age` Secret in `flux-system` was created by
   the owner at bootstrap; there is no manifest of it in git. Its key must be there **before** a file that needs it
   is merged.
2. **No CI canary.** The proof is Flux itself: both Kustomizations `Ready=True` with a status message
   `Applied revision: ...@sha1:<the merged commit>`, and no decryption error in the message or the events. If
   decryption fails, the Kustomization becomes `Ready=False` and keeps the objects it applied before (inferred from
   Flux's behaviour, not exercised here), **but** `clusters/*/apps.yaml` sets `dependsOn: cluster-vars` with
   `wait: true`, so a `cluster-vars` failure freezes all app reconciles on that cluster (and `1password-secrets`
   turning NotReady also marks `apps` NotReady via its health check). Treat NotReady as urgent and expect alerts.
3. **The Connect credentials are replaced, not re-encrypted.** They sat under an exposed key in a public repository,
   so each cluster gets a **new Connect server** and new tokens. The files keep their Secret name, namespace and
   keys; their values change; they are encrypted to the new age key only.
4. **Connect and the operator read their credentials once, at pod start, and nothing restarts them for you.** A
   Reloader runs on `kubenuc` and `k8s-vms-daniele` (without `autoReloadAll`), the Connect and operator Deployments
   carry no Reloader annotation (and there is no Reloader on `k3s-rabbit`), Connect mounts its credentials via
   `subPath` (never updated in a running pod), and the operator reads its token from a `secretKeyRef` environment
   variable (also frozen at pod start). Flux updating the Secret changes nothing in the running pods. You restart
   them yourself (step 5).
5. **A Connect server accepts only the tokens of the server whose credentials it runs.** One pod cannot serve old
   and new tokens, so every consumer of that cluster's Connect must switch to a new token (`kubenuc`: Terraform CI,
   local Terraform and external-data scripts, your shell, `docker/agents`, Ansible). That is why `kubenuc` is last
   and why the swap is planned, see step 5.
6. **The old server stays alive until you revoke it — and check whether the three clusters share one old server.**
   Revoking an old server in 1Password cannot be undone. In git, all three clusters' Connect Secrets have identical
   ciphertext lengths and timestamps within ~40 minutes on 2026-09-15, which suggests they may share a single old
   Connect server. Check this in step 1: if shared, revoke only each cluster's old operator token in step 7 and
   delete the shared old server **once**, after `kubenuc` is swapped and observed.

## Where each cluster stands

| Cluster | SOPS files | OnePasswordItems in git | Connect Secrets | Notes |
|---|---|---|---|---|
| `oc-ampere` | `vars` | 0 | none | no 1Password operator at all; only the age half |
| `k3s-rabbit` | `vars` + 2 | 3 (1 vault) | `op-credentials` (key `1password-credentials.json`), `onepassword-token` (key `token`) | not visible through the Kubernetes viewer contexts, facts here are from git; Helm release name is `connect` (HelmRelease is `1p-operator`) |
| `k8s-vms-daniele` | `vars` + 1 | 20 (1 vault) | `1password-connect-credentials` (keys `credentials`, `token`) | |
| `kubenuc` | `vars` + 1 | 27 (2 vaults) | `1password-connect-credentials` (keys `credentials`, `token`) | its Connect also serves Terraform CI (`OP_ENDPOINT`/`OP_TOKEN`), local Terraform scripts, your `OP_CONNECT_*` shell, `docker/agents` and Ansible |

`scripts/sops-rekey-cluster.sh list` and `show <cluster>` print the files and rules; a test keeps that table equal to
`.sops.yaml`, the tracked files and the Flux decryption config. One age key per cluster covers all of its files.
The HelmRelease is `1p-operator` in namespace `1password` everywhere (chart `connect`, one release creating
Deployment `onepassword-connect` and Deployment `onepassword-connect-operator`; on `k3s-rabbit` the underlying Helm
release name is `connect`, so `helm history 1p-operator` does not match there).

**Order: `oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`.** `oc-ampere` is the smallest (age only, nothing to
replace), so it proves the in-cluster key procedure first; `kubenuc` is last because the most depends on it.

## Prerequisites

Those of the first runbook, plus: a kubeconfig context per cluster that can write (yours, never an assistant's);
`flux` CLI (optional, `kubectl` is enough); the 1Password account access to create Connect servers and tokens (console,
or the `op connect` commands, check `op connect --help` for the flags of your version); and a private key directory
outside the repository (`umask 077; export K=~/.sops-rekey; mkdir -p -m 700 "$K"; tmutil addexclusion "$K"`). The
scripts refuse `$K` inside the repository or group/world-readable permissions on `$K`, key files, or input files.
On APFS/SSD, `rm` (even `rm -P` on macOS) does not guarantee physical erasure of newly generated keys or credentials:
the real protection is mode `700`/`600`, FileVault disk encryption, and excluding `$K` from Time Machine.

**Work from a clean worktree off `origin/main`, never from your everyday checkout.** Local changes in the main
checkout (such as a modified `.claude/settings.json` or a dirty `ansible/ansible-os-updates` submodule) block
`git pull` and cause the re-key scripts to refuse the working tree. Never run `git worktree remove` while your
shell's current directory is inside that worktree (`cd` out first).

## Per cluster, in this order

Replace `kubenuc` with the cluster. Do each cluster completely before starting the next one. All commands below are
safe to paste into interactive macOS `zsh` or `bash` (no inline `#` comments on command lines; replace uppercase
placeholders such as `YOUR_CONTEXT` before running).

### Step 0: clean worktree and the keys

From the main repository checkout, create (or reuse) a clean worktree off `origin/main`:
```sh
setopt interactive_comments 2>/dev/null || true
git fetch origin main
git worktree add -b chore/sops-rekey-clusters-work .claude/worktrees/sops-rekey-clusters origin/main
cd .claude/worktrees/sops-rekey-clusters
```

Old cluster keys are `.agekey` **files attached** to the 1Password secure note (`SOPS Keys`), not text fields.
Item titles containing parentheses break `op read` secret references — use the item's UUID instead. Fetch the old
attachment with `--out-file`, extract only the key line, and generate the new key:
```sh
export K=~/.sops-rekey
umask 077
mkdir -p -m 700 "$K"
c=kubenuc
CTX=YOUR_CONTEXT

op item get "ITEM_ID" --vault "VAULT" --format json \
  | python3 -c 'import json,sys; [print(f.get("name")) for f in json.load(sys.stdin).get("files", [])]'
op read --out-file "$K/$c-old.agekey" "op://VAULT/ITEM_ID/ATTACHMENT.agekey"
grep '^AGE-SECRET-KEY-' "$K/$c-old.agekey" > "$K/$c-old.txt"
rm -f "$K/$c-old.agekey"
test "$(grep -c '^AGE-SECRET-KEY-' "$K/$c-old.txt")" -eq 1 && echo "$c-old ok"

age-keygen -o "$K/$c-new.txt"
chmod 600 "$K/$c-old.txt" "$K/$c-new.txt"
age-keygen -y "$K/$c-new.txt"
```

Store the new private key in a **new** 1Password item in your **Private** vault (a vault no Connect token can read;
never in the old `SOPS Keys` note). Avoid parentheses in the new item title (e.g. `SOPS age key kubenuc 2026-12`),
and when attaching with `op item create`, avoid dots in a `[file]` label (a dot creates `section.field`, changing the
reference path). **Verify the 1Password copy before relying on it** (prints no key):
```sh
op read --out-file "$K/verify.tmp" "SECRET_REFERENCE_OF_NEW_KEY"
test "$(grep '^AGE-SECRET-KEY-' "$K/verify.tmp" | age-keygen -y)" = "$(age-keygen -y "$K/$c-new.txt")" && echo "1Password copy matches"
rm -f "$K/verify.tmp"
```
The scripts below check that each key file holds exactly one key, has mode `600`, and that the old key is a recipient
of the cluster's files.

### Step 1: prepare the new Connect server and tokens (1Password side, no cluster change)
Skip for `oc-ampere`.

1. **Check whether the three clusters share one old Connect server (do this once, before your first Connect cluster).**
   Compare SHA-256 hashes of the decrypted credentials locally (prints hashes only, never values, with `sops` isolated
   from your default key file) and cross-check in the 1Password console:
   ```sh
   python3 - "$K" <<'EOF'
   import hashlib, os, shutil, subprocess, sys, tempfile
   K = sys.argv[1]
   targets = [
       ("k3s-rabbit", "clusters/k3s-rabbit/apps/1password/secrets/op-credentials.sops.yaml", "1password-credentials.json"),
       ("k8s-vms-daniele", "clusters/k8s-vms-daniele/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
       ("kubenuc", "clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
   ]
   for c, path, key in targets:
       kf = os.path.join(K, f"{c}-old.txt")
       if not os.path.isfile(kf):
           print(c, "skipped (old key not fetched yet)")
           continue
       home = tempfile.mkdtemp()
       try:
           env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_")}
           env.update(HOME=home, XDG_CONFIG_HOME=home, SOPS_AGE_KEY_FILE=kf)
           r = subprocess.run(["sops", "-d", "--extract", f'["stringData"]["{key}"]', path], capture_output=True, text=True, env=env, check=True)
       finally:
           shutil.rmtree(home, ignore_errors=True)
       print(c, hashlib.sha256(r.stdout.strip().encode()).hexdigest()[:16])
   EOF
   ```
   If two or more clusters print the same hash (or the 1Password console shows one shared old server), **do not delete
   the old server after `k3s-rabbit` or `k8s-vms-daniele`** — revoke only each cluster's old operator token in step 7
   and delete the shared old server once after `kubenuc`.
2. **Which vaults?** The new server must be granted the **union** of the vaults its operator reads and (on `kubenuc`)
   the vaults its external consumers read, because a token can only be scoped to vaults its server has. This prints
   the operator vaults from git to your terminal only (do not paste or commit the output):
   ```sh
   scripts/sops-rekey-connect-vaults.sh "$c"
   ```
   An item in a vault the server cannot read stops syncing (its Kubernetes Secret stays as it was). For external
   consumers on `kubenuc` add `--consumers`: it lists literal vault values that `terraform/` and `ansible/` name.
   These are candidates only (variables, locals and Jinja expressions are not resolved, so vaults may be missing as
   well as extra): verify the full list in the code and in the 1Password console.
3. **Create the new server and one token per consumer** following the Connect console checklist on CODE-136
   (comment 19759): a new server (never reuse the old one) granted the **union** of operator and consumer vaults,
   one token per consumer (for `kubenuc`: operator, Terraform CI, local Terraform/shell, `docker/agents`, Ansible),
   each token scoped to its own minimal subset of vaults, read-only unless it must write, with a recorded expiry.
   Store the new credentials file and every new token in **new** 1Password items in your **Private** vault (no
   Connect token can read it; no parentheses in titles). Keep all working files for this cluster in
   `$K/$c-connect/` (mode `700`); if you downloaded `1password-credentials.json` via browser, `mv` (do not `cp`) it
   out of `~/Downloads/` so no copy remains there:
   ```sh
   mkdir -p -m 700 "$K/$c-connect"
   ```
4. **Put the two Secret values into files named after the Secret keys, in the SAME FORMAT as today**
   (today the credentials are the raw JSON file, not base64, and the token is the raw token string), with mode `600`:

   | Cluster | Files in `$K/<cluster>-connect/` |
   |---|---|
   | `kubenuc`, `k8s-vms-daniele` | `credentials` (the credentials file) and `token` (the operator's token) |
   | `k3s-rabbit` | `1password-credentials.json` and `token` |

   Store any external consumer tokens (e.g. `$K/$c-connect/terraform-token`) inside `$K/$c-connect/` as well, so
   step 8 cleans up every file in one place. Run `chmod 600 "$K/$c-connect"/*`. The format must match the existing
   Secret: raw JSON versus base64 is a classic outage. The helper in step 4 compares the two (printing only a format
   class: `json`, `base64-json`, `jwt`, `text`) and refuses a mismatch. If a Secret ever needs base64:
   `base64 < file | tr -d '\n' > "$K/$c-connect/credentials"`.
5. **Pre-flight, optional but recommended, not rehearsed by the author:** run a throwaway Connect with the new
   credentials locally (`1password/connect-api` and `1password/connect-sync` at the version the cluster runs, one
   shared data volume, the credentials file mounted) and verify that `GET /v1/vaults` with the operator's token
   returns HTTP `200` and includes the vaults from step 1.2 (pass the token via a mode-`600` header file with
   `curl -H @file`, never on the command line, and do not paste vault names or responses anywhere). If it does not
   come up in a few minutes, skip it: the swap is reversible until the old server is revoked.

### Step 2: the age key into the cluster, old and new together
Do this **before** the phase A PR is merged.

First, inspect the Secret's data keys and metadata key names **only** (never print `.metadata.annotations` values:
if `sops-age` was ever created with `kubectl apply`, `last-applied-configuration` holds the base64 private key):
```sh
kubectl --context "$CTX" -n flux-system get secret sops-age -o json \
  | python3 -c 'import json,sys; s=json.load(sys.stdin); m=s["metadata"]; print("data:", sorted(s.get("data") or {})); print("labels:", sorted(m.get("labels") or {})); print("annotations:", sorted(m.get("annotations") or {}))'
```
The data list must be `['age.agekey']`. Note any non-default labels or annotations you want to preserve, because
`kubectl replace` replaces metadata cleanly (avoiding `kubectl apply` and its `last-applied-configuration` copy of
the key). Now pipe both keys directly via stdin (no temporary two-key file on disk) and verify both the key count
(`2`) and that the two public keys match `old` and `new` (prints nothing private):
```sh
grep -h '^AGE-SECRET-KEY-' "$K/$c-old.txt" "$K/$c-new.txt" \
  | kubectl --context "$CTX" -n flux-system create secret generic sops-age \
      --from-file=age.agekey=/dev/stdin --dry-run=client -o yaml \
  | kubectl --context "$CTX" replace -f -

kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' \
  | base64 --decode \
  | python3 - "$K/$c-old.txt" "$K/$c-new.txt" <<'EOF'
import subprocess, sys
lines = [l.strip() for l in sys.stdin if l.startswith("AGE-SECRET-KEY-")]
got = sorted(subprocess.run(["age-keygen", "-y"], input=l + "\n", capture_output=True, text=True, check=True).stdout.strip() for l in lines)
want = sorted(subprocess.run(["age-keygen", "-y", p], capture_output=True, text=True, check=True).stdout.strip() for p in sys.argv[1:])
if len(lines) != 2 or got != want:
    sys.exit(f"mismatch: expected 2 matching keys, got {len(lines)}")
print("sops-age verified: 2 keys matching old and new")
EOF
```
Then make Flux reconcile and confirm it still decrypts cleanly (skip `1password-secrets` on `oc-ampere`):
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
if [ "$c" != "oc-ampere" ]; then
  flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
else
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars
fi
```
Every listed Kustomization must be `Ready=True`. Kustomize-controller reads the Secret on each reconcile; no restart
is needed (inferred).

### Step 3: phase A, add the new recipient to every file of the cluster
From the clean worktree created in step 0:
```sh
git fetch origin main
git switch -c "chore/sops-rekey-$c-phase-a" origin/main
scripts/sops-rekey-cluster.sh a "$c"
```
The script is fail-closed and resumable (it refuses `main`, a branch without `origin/main`, any stray change,
duplicate recipients, or loose key permissions; validates everything before changing anything; ends with a proof).
Read its output: it must end with `OK: phase a of <cluster> is done and proven.`. Commit with `git commit -s`, push,
open the PR, and merge when `sops-recipient-policy`, `gitleaks` and `GitGuardian` are green. Then reconcile and check:
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
if [ "$c" != "oc-ampere" ]; then
  flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
else
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars
fi
```
Every listed Kustomization must be `Ready=True` with `Applied revision: ...@sha1:<the commit you merged>`, and the
message must not mention decryption. The pods are untouched: the Secret values did not change in phase A.

### Step 4: phase B, new data key for `vars`, the Connect Secrets replaced
Freeze merges (including Renovate chart bumps) touching `clusters/$c/apps/1password/` until step 5 is complete: an
in-flight HelmRelease upgrade or remediation during the swap can restart pods in an uncontrolled order.

From the clean worktree:
```sh
git fetch origin main
git switch -c "chore/sops-rekey-$c-phase-b" origin/main
scripts/sops-rekey-cluster.sh b-vars "$c"
if [ "$c" != "oc-ampere" ]; then
  python3 scripts/sops-rekey-connect-replace.py "$c"
fi
```
`b-vars` re-keys the `vars` file. `sops-rekey-connect-replace.py` rebuilds each Connect Secret from the files of
step 1: the plaintext only travels over a pipe to `sops` (with every `SOPS_*` environment variable stripped and
`--config /dev/null`, never written to a file in the repository), the new file gets a **fresh data key** and only
the new age recipient (no extra master keys), and it refuses a missing input, an input equal to the current or
historical old value, a format mismatch, extra or missing keys, `data:` instead of `stringData:`, `main`, a dirty
tree, loose permissions on `$K` or inputs, or a base without phase A. It prints file names, key names and format
classes, never a value. A Connect file re-keyed by hand (`sops rotate --rm-age` leaves the OLD exposed credentials
in it) is never certified: the helper accepts a new-key-only file only when every value equals your prepared input
and differs from the old value in git history.

Commit with `git commit -s`, push, open the PR, and merge when green. **Merging changes the Secret in the cluster
but not the pods** (point 4). Wait for Flux to apply it before step 5, otherwise a restart would read the old Secret:
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
if [ "$c" != "oc-ampere" ]; then
  flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
else
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars
fi
```
If a Connect or operator pod restarts by itself between this point and step 5 (a node drain; the operators restart
often), it picks up the new Secret while the other still has the old one: syncing fails until step 5 is done, nothing
is lost. Do step 5 right away.

### Step 5: the swap (the only moment consumers are affected)
Skip for `oc-ampere`.

**Before restarting:**
1. Verify every consumer's **new** token is ready AND every consumer's **old** token can still be read from its
   1Password item (GitHub secrets are write-only; rollback requires the old tokens).
2. Because `main` requires a PR + CI cycle, rolling back step 5 takes a full PR merge. On `kubenuc` (where Terraform
   CI and Ansible depend on Connect), consider opening the `git revert` PR of phase B as a **draft** beforehand so
   its CI checks are already green if you need to roll back quickly.
3. On `k3s-rabbit` (not visible through the viewer contexts), verify the HelmRelease and Deployments exist and are
   healthy before restarting:
   ```sh
   kubectl --context "$CTX" -n 1password get helmrelease 1p-operator
   kubectl --context "$CTX" -n 1password get deploy onepassword-connect onepassword-connect-operator
   ```

Now restart Connect first, and **only if Connect succeeds** (`&&`) restart the operator. If `onepassword-connect`
fails to roll out, **stop** — do not restart the operator (the old Connect pod is still serving with old
credentials); diagnose or roll back:
```sh
kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect \
  && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect --timeout=180s \
  && kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect-operator \
  && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect-operator --timeout=180s
```
(`rollout restart` sets a `restartedAt` annotation; Flux's `driftDetection: warn` may log harmless drift on it.)

Verify Connect is healthy first, wait one operator polling interval (typically ~60 s for `connect-sync` initial sync
and the operator poll), then check operator logs and items:
```sh
kubectl --context "$CTX" -n 1password get pods
kubectl --context "$CTX" -n 1password logs deployment/onepassword-connect-operator --since=5m \
  | grep -iE 'error|unauthor|forbidden|not found' | head
kubectl --context "$CTX" get onepassworditem -A
```

Then switch the external consumers one at a time, proving each before the next (the endpoint does not change, only
the token; set `ENDPOINT` to this cluster's Connect base URL, e.g. from your 1Password item, never committed):
- **Verify each new consumer token against the new server** (HTTP status code only; token written inside a `umask 077`
  subshell with `trap` cleanup, never expanded in argv; `curl -H @file` requires curl >= 7.55):
  ```sh
  ENDPOINT=CONNECT_ENDPOINT
  (
    umask 077
    trap 'rm -f "$K/hdr"' EXIT
    { printf 'Authorization: Bearer '; tr -d '\r\n' < "$K/$c-connect/CONSUMER_TOKEN_FILE"; printf '\n'; } > "$K/hdr"
    curl -sS -o /dev/null -w '%{http_code}\n' -H @"$K/hdr" "$ENDPOINT/v1/vaults"
  )
  ```
  Must print `200`.
- **Terraform CI** (`kubenuc`):
  ```sh
  tr -d '\r\n' < "$K/$c-connect/terraform-token" \
    | gh secret set OP_TOKEN --env terraform-prod --repo dark-vex/infra-cd
  ```
  (`OP_ENDPOINT` is unchanged; also check for any stale repo-level `OP_TOKEN` or one in `kubenuc-test` and remove it
  if unused.) Prove with a plan of the active stack (throwaway PR, approve the plan, must end "No changes").
- **Local Terraform and external-data scripts** (`kubenuc`): update `OP_TOKEN` (used by `terraform/proxmox/runners`,
  `terraform/proxmox/*/setup-*.sh`, `terraform/oci/teleport/fetch-hostname.sh`, `scripts/ci/fetch-op-item-fields.sh`)
  and `OP_CONNECT_TOKEN` (used by `terraform/hetzner` and your shell), then run one read-only check.
- **`docker/agents` container** (`kubenuc`): `docker/agents/docker-compose.yml` reads `OP_CONNECT_TOKEN` only at
  container creation — export the new token in that shell and recreate the container:
  ```sh
  docker compose -f docker/agents/docker-compose.yml up -d --force-recreate ansible-agent
  ```
- **Ansible / `awx-zabbix-bootstrap`** (`kubenuc`): update `OP_CONNECT_TOKEN` where `op` runs in Connect mode and
  run one read-only `op vault list` check.

Do not delete the old tokens or the old 1Password items yet.

### Step 6: finalize, the cluster key on the new key only

**Before switching `sops-age`**, prove (fail-closed) that:
1. No open PR from before phase B touches this cluster's SOPS files (`gh pr list --state open`).
2. Every Kustomization for this cluster is **not suspended**, is `Ready=True`, is **not reconciling**
   (`Reconciling != True`), has `lastAppliedRevision == lastAttemptedRevision`, and has applied the phase B merge
   commit or a descendant of it.

Set `MERGE` to the merge commit SHA of the phase B PR and run this gate **first** (do not proceed if it exits non-zero):
```sh
git fetch origin main
MERGE=PHASE_B_MERGE_SHA
gh pr list --state open --repo dark-vex/infra-cd
python3 - "$CTX" "$c" "$MERGE" <<'EOF'
import json, subprocess, sys
ctx, cluster, merge = sys.argv[1], sys.argv[2], sys.argv[3]
ks_list = ["cluster-vars"] if cluster == "oc-ampere" else ["cluster-vars", "1password-secrets"]
for k in ks_list:
    raw = subprocess.run(["kubectl", "--context", ctx, "-n", "flux-system", "get", "kustomization", k, "-o", "json"], capture_output=True, text=True, check=True).stdout
    obj = json.loads(raw)
    if obj.get("spec", {}).get("suspend"):
        sys.exit(f"STOP: {k} is suspended")
    st = obj.get("status", {})
    conds = {c["type"]: c["status"] for c in st.get("conditions", [])}
    if conds.get("Ready") != "True":
        sys.exit(f"STOP: {k} is not Ready (Ready={conds.get('Ready')})")
    if conds.get("Reconciling") == "True":
        sys.exit(f"STOP: {k} has an in-flight reconciliation")
    applied = st.get("lastAppliedRevision", "")
    attempted = st.get("lastAttemptedRevision", "")
    if not applied or applied != attempted:
        sys.exit(f"STOP: {k} applied ({applied}) != attempted ({attempted})")
    rev = applied.split("@sha1:")[-1]
    if subprocess.run(["git", "merge-base", "--is-ancestor", merge, rev]).returncode != 0:
        sys.exit(f"STOP: {k} is BEHIND phase B ({rev})")
    print(f"OK: {k} is Ready, idle, and at or after phase B")
EOF
```

Only after the gate prints `OK` for every Kustomization, switch `sops-age` to the new key only (via stdin, no temp
file on disk), verify count == `1` and public key matches `new`, and confirm Flux reconciles cleanly at the latest
GitRepository artifact revision:
```sh
grep -h '^AGE-SECRET-KEY-' "$K/$c-new.txt" \
  | kubectl --context "$CTX" -n flux-system create secret generic sops-age \
      --from-file=age.agekey=/dev/stdin --dry-run=client -o yaml \
  | kubectl --context "$CTX" replace -f -

kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' \
  | base64 --decode \
  | python3 - "$K/$c-new.txt" <<'EOF'
import subprocess, sys
lines = [l.strip() for l in sys.stdin if l.startswith("AGE-SECRET-KEY-")]
got = [subprocess.run(["age-keygen", "-y"], input=l + "\n", capture_output=True, text=True, check=True).stdout.strip() for l in lines]
want = subprocess.run(["age-keygen", "-y", sys.argv[1]], capture_output=True, text=True, check=True).stdout.strip()
if lines != lines[:1] or got != [want]:
    sys.exit(f"mismatch: expected 1 new key, got {len(lines)}")
print("sops-age verified: 1 key matching new")
EOF

flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
if [ "$c" != "oc-ampere" ]; then
  flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
else
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars
fi
```

### Step 7: observe, then revoke the old server or tokens (irreversible)
Wait a few hours, not days (the old server is assumed exposed): operator logs quiet, items syncing, every consumer
working.
- **If each cluster had its own old Connect server:** delete that cluster's **old Connect server** in 1Password
  (which kills all its tokens at once) and delete the old token items.
- **If step 1.1 showed the three clusters share one old Connect server:** revoke **only this cluster's** old operator
  token now (if separate), and delete the shared **old Connect server** once after `kubenuc` (the last cluster) is
  swapped and observed.

After an old server is deleted, rollback for it is forward-only.

### Step 8: retire the old age key, clean up, record
A last PR, the same day, with no other SOPS change in parallel, from the clean worktree:
```sh
git fetch origin main
git switch -c "chore/sops-rekey-$c-retire" origin/main
STEMS=("$c")
python3 - "$K" "${STEMS[@]}" <<'EOF'
import datetime, re, subprocess, sys
K, stems = sys.argv[1], sys.argv[2:]
with open(".sops.yaml", encoding="utf-8") as fh:
    rules = fh.read()
with open(".sops-retired-recipients", encoding="utf-8") as fh:
    retired = fh.read()
lines = []
for stem in stems:
    pub = subprocess.run(["age-keygen", "-y", f"{K}/{stem}-old.txt"], capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"age1[a-z0-9]{58}", pub):
        sys.exit(f"{stem}: not a public key")
    if pub in rules:
        sys.exit(f"{stem}: the old key is still in .sops.yaml, phase B is not done")
    if pub in retired:
        sys.exit(f"{stem}: already retired")
    lines.append(f"{pub}  # {stem}, retired {datetime.date.today().isoformat()}\n")
prefix = "\n" if retired and not retired.endswith("\n") else ""
with open(".sops-retired-recipients", "a", encoding="utf-8") as fh:
    fh.write(prefix + "".join(lines))
print("retired", len(lines), "keys")
EOF
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
```
Commit with `git commit -s`, push, open the PR, and merge.

Then clean up local key and Connect files:
1. Delete `"$K/$c-old.txt"`.
2. Once the new key and Connect credentials/tokens are verified in their **Private** 1Password items, delete
   `"$K/$c-new.txt"`, every file inside `"$K/$c-connect/"`, and `rmdir "$K/$c-connect"`. Check `ls -la "$K"` and
   `~/Downloads/` to ensure no leftover token, header, or credentials file remains.
3. Mark the cluster's entry `RETIRED` in the old `SOPS Keys` note.
4. Comment on CODE-139 and CODE-136 (cluster, **masked** retired key, PR numbers, the Ready checks, the date the old
   Connect server/tokens were revoked; no values, no hostnames).
5. When all clusters are done, `cd` **out** of `.claude/worktrees/sops-rekey-clusters` to the main repository root
   first (never remove a worktree while your shell is inside it):
   ```sh
   cd ../../..
   git worktree remove .claude/worktrees/sops-rekey-clusters
   ```

## Rollback

| Where it went wrong | What to do |
|---|---|
| Step 2 (`sops-age` with two keys) | Put the Secret back as it was: `replace` it with the old key only. Nothing in git changed. |
| Step 3 (phase A) PR fails or Flux not Ready | Close it, or `git revert` it if merged. The cluster still decrypts with the old key (it is in `sops-age`). |
| Step 4 (phase B) merged, **before** the restart | `git revert` the PR (wait for PR + CI). Flux restores the old Secret. If a pod restarted by itself in the meantime, also run the ordered restart from step 5. |
| Step 5, after the restart, before the consumers | Merge the revert PR (use the pre-opened draft if prepared), wait for Flux, restart Connect then the operator: the old server (still alive) serves again; consumers still hold their old tokens and work. |
| Step 5, after some consumers were re-tokened | As above, and put each re-tokened consumer's **old** token back from its 1Password item (that is why they are verified and kept). |
| Step 6 (`sops-age` new only) fails | Restore the two-key Secret (step 2 command), reconcile, diagnose, `git revert` phase B if needed (allowed until step 8). |
| After step 7 (old server or token revoked) | **Forward-only** for that revoked server/token (if the old server was shared and not yet deleted, only a revoked per-cluster token is forward-only until the server itself is deleted). Fix forward with the new server. |
| After step 8 (old key retired) | **Forward-only.** The guardrail refuses the old key and a shorter retired list on purpose; re-introducing an old key needs a deliberate, approved removal of its line from `.sops-retired-recipients`. |

## Option P, why it is not the default
A parallel connect-only release (a second Connect with `operator.create: false`, consumers moved one by one, the
operator pointed at it with `connect.host`) would remove the consumers' gap, but the chart names its objects fixed
(`onepassword-connect`, `onepassword-connect-operator`, not derived from the release name) and the Service has no
pinned NodePort. So it needs a second namespace and every external endpoint changes (`OP_ENDPOINT`, Ansible, your
shell). `operator.create: false` keeps a second operator from running during the overlap, but the existing operator
must still be handed over to the new Connect at the end, in one change that also removes the old release. All
consumers here are yours; a short planned gap is cheaper than all that. Use P only if a consumer appears that cannot
tolerate it.

## What this does not do
- Old git history stays decryptable with the old keys: every credential those Connect servers could read must be
  rotated at its source (CODE-137, 138, 140). Replacing the server only stops a stolen **token** from working.
- `sops-recipient-policy` cannot prove a value is really encrypted or a MAC valid: the `decrypt` and `rotated` checks
  are that proof.
- `k3s-rabbit` was not visible through the Kubernetes viewer, so its live state (pods, restart counts) was not checked.
- Other secrets that sit next to these are not covered: `k3s-rabbit`'s `FluxInstance` sets `pullSecret: flux-system`
  (the Git credential of that cluster, created by the owner, not in git), and every cluster has Flux Git access
  credentials of its own. Inspect and rotate them as part of CODE-138 if they are tokens or deploy keys.
- The pre-flight with a local Connect is described, not rehearsed.
