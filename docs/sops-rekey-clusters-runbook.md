# SOPS age re-key runbook: production clusters, with the 1Password Connect replacement (CODE-139, CODE-136)

The companion of `docs/sops-rekey-runbook.md` (the idea, the hygiene rules, phase A and B, why `sops rotate`) and
`docs/sops-rekey-terraform-runbook.md`. This one covers the four production clusters, `oc-ampere`, `k3s-rabbit`,
`k8s-vms-daniele` and `kubenuc`, and the parts that are different for them. Everything that touches a private key,
a kubeconfig or 1Password is done by the owner. Nobody else sees a key and nobody else writes to a cluster.

**Already proven for Flux on the test clusters:** the e2e jobs of #2648 and #2649 decrypted the re-keyed files with
a two-line `age.agekey` (old and new together) and then with the new key alone, with the same `sops-age` Secret
shape and the same Kustomization decryption config as here, so steps 2 and 6 are not a first. What is **not**
proven anywhere yet is the production `kustomize-controller` version, the Connect swap, and `k3s-rabbit`. The
owner's list of what is still open is `docs/code139-owner-checklist.md`; the 1Password console steps for the new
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
   Reloader runs on `kubenuc`, `k8s-vms-daniele`, and `k3s-rabbit` (without `autoReloadAll`), the Connect and
   operator Deployments deliberately carry no Reloader annotation, Connect mounts its credentials via `subPath` (never
   updated in a running pod), and the operator reads its token from a `secretKeyRef` environment variable (also
   frozen at pod start). Flux updating the Secret changes nothing in the running pods. You restart them yourself
   (step 5).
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

#### Step 0a: mandatory Flux freshness preflight (all four production clusters, BEFORE keys)

**Run this before retrieving or generating any keys, and do not start Phase A (step 3) on a stale or unhealthy
cluster.** Earlier operations found `k3s-rabbit` silently stuck on an older Flux revision; a re-key PR merged onto a
stale cluster can appear green in Git while the cluster never applies phase A (causing an outage when `sops-age` or
phase B lands).

Run this **fail-closed** preflight against **each** production cluster (`oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`,
`kubenuc`), replacing `YOUR_CONTEXT` and `c`. It uses `&&` chaining so a failed fetch or check stops without closing
an interactive shell. It verifies:
- `git fetch origin main` succeeds and resolves `FETCH_HEAD^{commit}` (never a potentially stale `origin/main`).
- The selected context's root `Kustomization/flux-system` `spec.path` matches `clusters/<c>` (catches wrong `CTX`).
- `GitRepository/flux-system` and **every** `Kustomization` in `flux-system` referencing `GitRepository/flux-system`
  have `observedGeneration == metadata.generation`, are not suspended, are `Ready=True`, are not reconciling, carry a
  strict `(refs/heads/)?main@sha1:<40-hex>` revision at/newer than `FETCH_HEAD`, and match the `GitRepository`
  revision exactly.
- Condition `message` text is never printed (only `type`, `status`, and `reason`).

```sh
c=kubenuc
CTX=YOUR_CONTEXT
git fetch origin main \
  && HEAD_SHA="$(git rev-parse --verify 'FETCH_HEAD^{commit}')" \
  && python3 - "$CTX" "$c" "$HEAD_SHA" <<'EOF'
import json, re, subprocess, sys
ctx, cluster, head_sha = sys.argv[1:4]
if not re.fullmatch(r"[0-9a-f]{40}", head_sha):
    sys.exit(f"STOP: invalid HEAD_SHA: {head_sha!r}")

REV_RE = re.compile(r"^(?:refs/heads/)?main@sha1:([0-9a-f]{40})$")
HINT = f' (if STOP right after a merge, run: flux --context "{ctx}" reconcile ks apps --with-source -n flux-system and re-run)'

def run_json(args, label):
    try:
        r = subprocess.run(args, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as e:
        sys.exit(f"STOP: {label} failed (exit {e.returncode})")
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError as e:
        sys.exit(f"STOP: {label} returned invalid JSON: {e.msg}")

def check_gen(label, obj):
    gen = obj.get("metadata", {}).get("generation")
    obs = obj.get("status", {}).get("observedGeneration")
    if not isinstance(gen, int) or gen < 1 or obs != gen:
        sys.exit(f"STOP: {label} observedGeneration ({obs}) != metadata.generation ({gen}){HINT}")

def check_conds(label, status):
    conds = {x.get("type"): x for x in status.get("conditions", [])}
    ready = conds.get("Ready", {})
    if ready.get("status") != "True":
        sys.exit(f"STOP: {label} is not Ready (status={ready.get('status')}, reason={ready.get('reason')}){HINT}")
    if conds.get("Reconciling", {}).get("status") == "True":
        sys.exit(f"STOP: {label} has an in-flight reconciliation{HINT}")
    return ready

def parse_rev(label, raw_rev):
    m = REV_RE.fullmatch(raw_rev or "")
    if not m:
        sys.exit(f"STOP: {label} has invalid/unexpected revision: {raw_rev!r}")
    return m.group(1)

git_obj = run_json(
    ["kubectl", "--context", ctx, "-n", "flux-system", "get", "gitrepository", "flux-system", "-o", "json"],
    "kubectl get gitrepository/flux-system",
)
if git_obj.get("spec", {}).get("suspend"):
    sys.exit("STOP: GitRepository/flux-system is suspended")
check_gen("GitRepository/flux-system", git_obj)
git_st = git_obj.get("status", {})
git_ready = check_conds("GitRepository/flux-system", git_st)
git_raw_rev = git_st.get("artifact", {}).get("revision", "")
git_sha = parse_rev("GitRepository/flux-system", git_raw_rev)
try:
    known = subprocess.run(["git", "cat-file", "-e", f"{git_sha}^{{commit}}"], capture_output=True).returncode == 0
    fresh = known and subprocess.run(["git", "merge-base", "--is-ancestor", head_sha, git_sha], capture_output=True).returncode == 0
except OSError as e:
    sys.exit(f"STOP: git check failed ({e.strerror})")
if not known:
    sys.exit(f"STOP: GitRepository/flux-system revision {git_sha} is not in local git history")
if not fresh:
    sys.exit(f"STOP: GitRepository/flux-system is STALE — at {git_sha}, behind FETCH_HEAD ({head_sha}){HINT}")
print(f"OK: GitRepository/flux-system Ready=True gen={git_obj['metadata']['generation']} at {git_sha} (since {git_ready.get('lastTransitionTime')})")

ks_list_obj = run_json(
    ["kubectl", "--context", ctx, "-n", "flux-system", "get", "kustomizations", "-o", "json"],
    "kubectl get kustomizations",
)
items = [
    it for it in ks_list_obj.get("items", [])
    if it.get("spec", {}).get("sourceRef", {}).get("kind") == "GitRepository"
    and it.get("spec", {}).get("sourceRef", {}).get("name") == "flux-system"
    and it.get("spec", {}).get("sourceRef", {}).get("namespace") in (None, "", "flux-system")
]
if not items:
    sys.exit("STOP: no Kustomization in flux-system references GitRepository/flux-system")

root = next((it for it in items if it.get("metadata", {}).get("name") == "flux-system"), None)
if root is None:
    sys.exit("STOP: root Kustomization/flux-system not found in context (cannot verify target cluster)")
root_path = root.get("spec", {}).get("path", "").rstrip("/")
expected_paths = {f"./clusters/{cluster}", f"clusters/{cluster}"}
if root_path not in expected_paths:
    sys.exit(f"STOP: context {ctx} root Kustomization/flux-system path {root_path!r} does not match expected cluster {cluster!r}")

for obj in sorted(items, key=lambda x: x.get("metadata", {}).get("name", "")):
    name = obj.get("metadata", {}).get("name", "<unknown>")
    label = f"Kustomization/{name}"
    if obj.get("spec", {}).get("suspend"):
        sys.exit(f"STOP: {label} is suspended")
    check_gen(label, obj)
    st = obj.get("status", {})
    ready = check_conds(label, st)
    applied = st.get("lastAppliedRevision", "")
    attempted = st.get("lastAttemptedRevision", "")
    if not applied or applied != attempted:
        sys.exit(f"STOP: {label} applied ({applied}) != attempted ({attempted}){HINT}")
    ks_sha = parse_rev(label, applied)
    if applied != git_raw_rev:
        sys.exit(f"STOP: {label} revision {ks_sha} != GitRepository/flux-system revision {git_sha}{HINT}")
    print(f"OK: {label} Ready=True gen={obj['metadata']['generation']} at {ks_sha} (since {ready.get('lastTransitionTime')})")
EOF
```
If the preflight exits non-zero for any cluster, **stop and fix that cluster's Flux sync first** (check
`flux --context "$CTX" get all -A`, `source-controller` logs, Git credentials, and proxy connectivity on
`k3s-rabbit`) before retrieving keys or starting Phase A.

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

age-keygen -pq=false -o "$K/$c-new.txt"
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

1. **Check whether the three clusters share one old Connect server (mandatory once, before your first Connect cluster).**
   Fetch all three old cluster keys (`k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`) into `$K/<cluster>-old.txt` first (as
   in step 0). This script is **fail-closed**: it refuses to continue if any of the three old keys is missing or fails
   to decrypt, compares SHA-256 prefixes of the decrypted credentials locally (prints hashes only, never values, with
   `sops` isolated), persists the non-secret topology record to `$K/connect-server-topology.txt` (mode `600`, checked
   by step 7 before any server deletion), and prints a summary to paste on CODE-136. Cross-check against the
   1Password console:
   ```sh
   python3 - "$K" <<'EOF'
   import collections, datetime, hashlib, os, shutil, subprocess, sys, tempfile
   K = sys.argv[1]
   targets = [
       ("k3s-rabbit", "clusters/k3s-rabbit/apps/1password/secrets/op-credentials.sops.yaml", "1password-credentials.json"),
       ("k8s-vms-daniele", "clusters/k8s-vms-daniele/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
       ("kubenuc", "clusters/kubenuc/apps/1password/secrets/1password-connect-credentials.sops.yaml", "credentials"),
   ]
   missing = [c for c, _p, _k in targets if not os.path.isfile(os.path.join(K, f"{c}-old.txt"))]
   if missing:
       sys.exit(f"STOP: fetch all three old keys before deciding server topology (missing: {', '.join(missing)})")
   hashes = {}
   for c, path, key in targets:
       kf = os.path.join(K, f"{c}-old.txt")
       home = tempfile.mkdtemp()
       try:
           env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_")}
           env.update(HOME=home, XDG_CONFIG_HOME=home, SOPS_AGE_KEY_FILE=kf)
           r = subprocess.run(["sops", "-d", "--extract", f'["stringData"]["{key}"]', path], capture_output=True, text=True, env=env, check=True)
       finally:
           shutil.rmtree(home, ignore_errors=True)
       hashes[c] = hashlib.sha256(r.stdout.strip().encode()).hexdigest()[:16]
   by_hash = collections.defaultdict(list)
   for c, _p, _k in targets:
       by_hash[hashes[c]].append(c)
   groups_str = ";".join(",".join(cs) for cs in by_hash.values())
   mode = "DISTINCT" if len(by_hash) == len(targets) else ("ALL_SHARED" if len(by_hash) == 1 else "PARTIAL_SHARED")
   out_lines = [f"date={datetime.date.today().isoformat()}", f"mode={mode}", f"groups={groups_str}"]
   for c, h in hashes.items():
       out_lines.append(f"{c}={h}")
   body = "\n".join(out_lines) + "\n"
   dest = os.path.join(K, "connect-server-topology.txt")
   tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=K, prefix=".topology-", delete=False)
   try:
       tmp.write(body)
       tmp.close()
       os.chmod(tmp.name, 0o600)
       os.replace(tmp.name, dest)
   finally:
       if os.path.exists(tmp.name):
           os.remove(tmp.name)
   print(body, end="")
   print(f"recorded: {dest} (paste the lines above on CODE-136)")
   EOF
   ```
   Step 7 reads the persisted hash groups from `$K/connect-server-topology.txt` and **exits non-zero** whenever
   deleting the old server is forbidden (any cluster that is not the last cluster in its shared hash group).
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
5. **Pre-flight authentication of the new operator token (strongly recommended before step 5; not rehearsed by the
   author):** run a throwaway local Connect with the new credentials (`1password/connect-api` and
   `1password/connect-sync` at the version the cluster runs, one shared data volume, the credentials file mounted)
   and authenticate the **new operator token** (`$K/$c-connect/token`) against `GET /v1/vaults` before restarting any
   production pod: it must return HTTP `200` and include every vault from step 1.2 (pass the token via a mode-`600`
   header file with `curl -H @file`, never on the command line, and do not paste vault names or responses anywhere).
   Doing this before step 5 catches a bad credentials/token pair before any consumer outage begins.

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
the key). First validate locally that both key files hold one distinct key each, then pipe both keys directly via
stdin (no temporary two-key file on disk) and verify the live Secret via `python3 -c` (consuming the pipe directly —
never combine a pipe with a heredoc) that both public keys match `old` and `new` (prints nothing private):
```sh
test "$(grep -c '^AGE-SECRET-KEY-' "$K/$c-old.txt")" -eq 1 \
  && test "$(grep -c '^AGE-SECRET-KEY-' "$K/$c-new.txt")" -eq 1 \
  && test "$(age-keygen -y "$K/$c-old.txt")" != "$(age-keygen -y "$K/$c-new.txt")" \
  && grep -h '^AGE-SECRET-KEY-' "$K/$c-old.txt" "$K/$c-new.txt" \
    | kubectl --context "$CTX" -n flux-system create secret generic sops-age \
        --from-file=age.agekey=/dev/stdin --dry-run=client -o yaml \
    | kubectl --context "$CTX" replace -f - \
  && kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' \
    | base64 --decode \
    | python3 -c 'import subprocess,sys; lines=[l.strip() for l in sys.stdin if l.startswith("AGE-SECRET-KEY-")]; got=sorted(subprocess.run(["age-keygen","-y"],input=l+"\n",capture_output=True,text=True,check=True).stdout.strip() for l in lines); want=sorted(subprocess.run(["age-keygen","-y",p],capture_output=True,text=True,check=True).stdout.strip() for p in sys.argv[1:]); sys.exit(f"mismatch: expected 2 matching keys, got {len(lines)}") if (len(lines)!=2 or got!=want) else print("sops-age verified: 2 keys matching old and new")' "$K/$c-old.txt" "$K/$c-new.txt"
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

### Step 5: the swap (planned maintenance window; all consumers cut simultaneously)
Skip for `oc-ampere`.

**Maintenance window and impact:** restarting `onepassword-connect` immediately invalidates the old operator token
and **every** old external token at the same instant. Consumers are cut over simultaneously and restored **serially**,
one by one:
- `k3s-rabbit` and `k8s-vms-daniele`: operator only (~5–15 minutes; existing Kubernetes Secrets remain intact while
  syncing pauses).
- `kubenuc`: operator plus Terraform CI, local Terraform/external-data scripts, shell, `docker/agents`, and Ansible
  (~15–30 minutes including a Terraform CI plan check). Pause Terraform and Ansible runs for this window.

**Before restarting:**
1. Authenticate the **new operator token** (`$K/$c-connect/token`) against the new Connect credentials using the
   local pre-flight in step 1.5 (`GET /v1/vaults` -> `200`) before starting the outage, so a bad credentials/token
   pair is caught before any production pod is restarted.
2. Verify every consumer's **new** token is ready AND every consumer's **old** token can still be read from its
   1Password item (GitHub secrets are write-only; rollback requires the old tokens).
3. Because `main` requires a PR + CI cycle, rolling back step 5 takes a full PR merge. On `kubenuc` (where Terraform
   CI and Ansible depend on Connect), consider opening the `git revert` PR of phase B as a **draft** beforehand so
   its CI checks are already green if you need to roll back quickly.
4. On `k3s-rabbit` (not visible through the viewer contexts), verify the HelmRelease and Deployments exist and are
   healthy before restarting:
   ```sh
   kubectl --context "$CTX" -n 1password get helmrelease 1p-operator
   kubectl --context "$CTX" -n 1password get deploy onepassword-connect onepassword-connect-operator
   ```

Now restart Connect first and wait for readiness. `rollout status` proves only pod readiness, **not** authenticated
access — if `onepassword-connect` fails to roll out, **stop** (do not restart the operator; the old Connect pod is
still serving with old credentials):
```sh
kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect \
  && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect --timeout=180s
```
Before restarting `onepassword-connect-operator`, authenticate the **new operator token** (`$K/$c-connect/token`)
against the live new Connect server (`GET /v1/vaults` must return `200`; set `ENDPOINT` to this cluster's Connect
base URL, or port-forward `kubectl --context "$CTX" -n 1password port-forward deploy/onepassword-connect 18080:8080`
and use `http://127.0.0.1:18080`):
```sh
ENDPOINT=CONNECT_ENDPOINT
(
  umask 077
  trap 'rm -f "$K/hdr"' EXIT
  { printf 'Authorization: Bearer '; tr -d '\r\n' < "$K/$c-connect/token"; printf '\n'; } > "$K/hdr"
  code="$(curl -sS -o /dev/null -w '%{http_code}' -H @"$K/hdr" "$ENDPOINT/v1/vaults")"
  echo "operator token check: HTTP $code"
  test "$code" = "200"
)
```
Only after the operator token returns HTTP `200`, restart `onepassword-connect-operator`:
```sh
kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect-operator \
  && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect-operator --timeout=180s
```
(`rollout restart` sets a `restartedAt` annotation; Flux's `driftDetection: warn` may log harmless drift on it.)

Wait one operator polling interval (typically ~60 s for `connect-sync` initial sync and the operator poll), then
check pods, operator logs, and items:
```sh
kubectl --context "$CTX" -n 1password get pods
kubectl --context "$CTX" -n 1password logs deployment/onepassword-connect-operator --since=5m \
  | grep -iE 'error|unauthor|forbidden|not found' | head
kubectl --context "$CTX" get onepassworditem -A
```

Then restore the external consumers serially, proving each before the next (the endpoint does not change, only the
token):
- **Verify each new consumer token against the new server** (HTTP status code only; token written inside a `umask 077`
  subshell with `trap` cleanup, never expanded in argv; `curl -H @file` requires curl >= 7.55):
  ```sh
  (
    umask 077
    trap 'rm -f "$K/hdr"' EXIT
    { printf 'Authorization: Bearer '; tr -d '\r\n' < "$K/$c-connect/CONSUMER_TOKEN_FILE"; printf '\n'; } > "$K/hdr"
    code="$(curl -sS -o /dev/null -w '%{http_code}' -H @"$K/hdr" "$ENDPOINT/v1/vaults")"
    echo "consumer token check: HTTP $code"
    test "$code" = "200"
  )
  ```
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

**Before switching `sops-age`**, run this **fail-closed** gate (do not proceed if it exits non-zero; any failure
here leaves the cluster safely on the two-key `sops-age` Secret). It verifies:
1. No open PR touches `.sops.yaml` or any SOPS file of this cluster (`gh pr list --json` inspected programmatically).
2. Every Kustomization for this cluster is **not suspended**, is `Ready=True`, is **not reconciling**
   (`Reconciling != True`), has `lastAppliedRevision == lastAttemptedRevision`, and has applied the phase B merge
   commit or a descendant of it.
3. `$K/$c-new.txt` holds exactly one private key whose public key matches the sole recipient of every SOPS file of
   this cluster at `origin/main`.

Set `MERGE` to the merge commit SHA of the phase B PR and run the gate **first**:
```sh
git fetch origin main
MERGE=PHASE_B_MERGE_SHA
python3 - "$CTX" "$c" "$MERGE" "$K/$c-new.txt" <<'EOF'
import json, subprocess, sys, yaml
ctx, cluster, merge, new_key_file = sys.argv[1:5]
rows = subprocess.run(["bash", "scripts/sops-rekey-cluster.sh", "show", cluster], capture_output=True, text=True, check=True).stdout.splitlines()
cluster_files = {line.split("\t")[2] for line in rows if line}
watched = cluster_files | {".sops.yaml"}

LIMIT = 100
prs = json.loads(subprocess.run(
    ["gh", "pr", "list", "--state", "open", "--repo", "dark-vex/infra-cd", "--limit", str(LIMIT), "--json", "number,headRefName,files"],
    capture_output=True, text=True, check=True,
).stdout)
if len(prs) >= LIMIT:
    sys.exit(f"STOP: gh pr list returned {len(prs)} open PRs (hit limit {LIMIT}); list may be truncated — paginate or raise limit before proceeding")
conflicts = []
for pr in prs:
    hit = sorted({f["path"] for f in pr.get("files", [])} & watched)
    if hit:
        conflicts.append(f"#{pr['number']} ({pr['headRefName']}): {', '.join(hit)}")
if conflicts:
    sys.exit("STOP: conflicting open PR(s) touch this cluster's SOPS files:\n  " + "\n  ".join(conflicts))
print("OK: no conflicting open PRs")

with open(new_key_file, encoding="utf-8") as fh:
    key_lines = [l.strip() for l in fh if l.startswith("AGE-SECRET-KEY-")]
if len(key_lines) != 1:
    sys.exit(f"STOP: {new_key_file} must hold exactly 1 private key, found {len(key_lines)}")
new_pub = subprocess.run(["age-keygen", "-y", new_key_file], capture_output=True, text=True, check=True).stdout.strip()
for f in sorted(cluster_files):
    doc = yaml.safe_load(subprocess.run(["git", "show", f"origin/main:{f}"], capture_output=True, text=True, check=True).stdout)
    recs = [e["recipient"] for e in doc["sops"]["age"]]
    if recs != [new_pub]:
        sys.exit(f"STOP: origin/main:{f} does not have exactly the new key as sole recipient")
print("OK: local new key matches every file of", cluster, "on origin/main")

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

Only after the gate prints `OK` for every check, switch `sops-age` to the new key only (via stdin, no temp file on
disk) and verify live via `python3 -c` (chained with `&&`, consuming piped stdin directly — never a heredoc). If the
verification fails, **stop** (do not run Flux reconcile) and restore the two-key Secret with the step 2 command:
```sh
grep -h '^AGE-SECRET-KEY-' "$K/$c-new.txt" \
  | kubectl --context "$CTX" -n flux-system create secret generic sops-age \
      --from-file=age.agekey=/dev/stdin --dry-run=client -o yaml \
  | kubectl --context "$CTX" replace -f - \
  && kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' \
    | base64 --decode \
    | python3 -c 'import subprocess,sys; lines=[l.strip() for l in sys.stdin if l.startswith("AGE-SECRET-KEY-")]; got=[subprocess.run(["age-keygen","-y"],input=l+"\n",capture_output=True,text=True,check=True).stdout.strip() for l in lines]; want=subprocess.run(["age-keygen","-y",sys.argv[1]],capture_output=True,text=True,check=True).stdout.strip(); sys.exit(f"mismatch: expected 1 matching new key, got {len(lines)}") if (len(lines)!=1 or got!=[want]) else print("sops-age verified: 1 key matching new")' "$K/$c-new.txt" \
  && flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
```
If `c` is not `oc-ampere`, also reconcile `1password-secrets` and check both Kustomizations (`Ready=True`, no
decryption error):
```sh
if [ "$c" != "oc-ampere" ]; then
  flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
else
  kubectl --context "$CTX" -n flux-system get kustomization cluster-vars
fi
```

### Step 7: observe, then revoke the old server or tokens (irreversible)
Skip for `oc-ampere`. Wait a few hours, not days (the old server is assumed exposed): operator logs quiet, items
syncing, every consumer working.

**Mandatory fail-closed gate before deleting any old Connect server:** read the persisted topology record from
step 1.1 (`$K/connect-server-topology.txt`). This script **exits non-zero** whenever deleting the old server is
forbidden (missing/incomplete record, or another cluster later in the runbook order shares the same old server
hash):
```sh
python3 - "$K" "$c" <<'EOF'
import os, sys
K, cluster = sys.argv[1], sys.argv[2]
order = ("k3s-rabbit", "k8s-vms-daniele", "kubenuc")
if cluster not in order:
    sys.exit(f"STOP: {cluster} is not a Connect cluster")
path = os.path.join(K, "connect-server-topology.txt")
if not os.path.isfile(path):
    sys.exit(f"STOP: {path} missing — run step 1.1 with all three old cluster keys before revoking any server")
kv = dict(line.split("=", 1) for line in open(path, encoding="utf-8").read().splitlines() if "=" in line)
for req in ("mode", "groups", *order):
    if not kv.get(req):
        sys.exit(f"STOP: {path} is incomplete (missing {req}) — re-run step 1.1")
h = kv[cluster]
peers = [x for x in order if kv[x] == h]
if len(peers) == 1:
    print(f"GATE ALLOWED: {cluster} has a distinct old Connect server (hash {h}) — safe to delete its old server and token items.")
elif cluster != peers[-1]:
    remaining = ", ".join(p for p in peers[peers.index(cluster) + 1:])
    sys.exit(f"GATE FORBIDDEN: {cluster} shares old Connect server (hash {h}, group {','.join(peers)}) with {remaining} — revoke ONLY {cluster}'s old operator token now; delete that old server only after {peers[-1]}.")
else:
    print(f"GATE ALLOWED: {cluster} is the last cluster of shared old Connect server group {','.join(peers)} (hash {h}) — safe to delete that shared old server and its remaining old token items.")
EOF
```
Record the decision and topology hashes on CODE-136. After an old server is deleted, rollback for it is forward-only.

### Step 8: retire the old age key, clean up, record
A last PR, the same day, with no other SOPS change in parallel, from the clean worktree. The retirement step is
**fail-closed and atomic**: run the guardrail first, preflight the old key against `.sops.yaml`,
`.sops-retired-recipients`, and **every tracked SOPS file**, write atomically, then run the post-write guardrail
inside the same script and **restore the original `.sops-retired-recipients` on any guardrail failure** (so nothing
unverified is left written):
```sh
git fetch origin main
git switch -c "chore/sops-rekey-$c-retire" origin/main
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
STEMS=("$c")
python3 - "$K" "${STEMS[@]}" <<'EOF'
import datetime, os, re, subprocess, sys, tempfile
K, stems = sys.argv[1], sys.argv[2:]
with open(".sops.yaml", encoding="utf-8") as fh:
    rules = fh.read()
with open(".sops-retired-recipients", encoding="utf-8") as fh:
    retired = fh.read()
mode = os.stat(".sops-retired-recipients").st_mode & 0o7777
def atomic_write(content):
    tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=".", prefix=".retired-", delete=False)
    try:
        tmp.write(content)
        tmp.close()
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, ".sops-retired-recipients")
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)
sops_re = re.compile(r"\.sops\.(yaml|yml|json)$")
tracked = []
for rec in subprocess.run(["git", "ls-files", "-s", "-z"], capture_output=True, text=True, check=True).stdout.split("\0"):
    if not rec:
        continue
    meta, _, path = rec.partition("\t")
    if meta.split()[0] in ("100644", "100755") and sops_re.search(path) and path != ".sops.yaml":
        tracked.append(path)
lines = []
for stem in stems:
    pub = subprocess.run(["age-keygen", "-y", f"{K}/{stem}-old.txt"], capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"age1[a-z0-9]{58}", pub):
        sys.exit(f"{stem}: not a public key")
    if pub in rules:
        sys.exit(f"{stem}: the old key is still in .sops.yaml, phase B is not done")
    if pub in retired:
        sys.exit(f"{stem}: already retired")
    still_in = [p for p in tracked if pub in open(p, encoding="utf-8").read()]
    if still_in:
        sys.exit(f"{stem}: the old key still appears in SOPS file(s): {', '.join(still_in)}")
    lines.append(f"{pub}  # {stem}, retired {datetime.date.today().isoformat()}\n")
prefix = "\n" if retired and not retired.endswith("\n") else ""
atomic_write(retired + prefix + "".join(lines))
guard = subprocess.run([sys.executable, ".github/scripts/check-sops-recipients.py", "--base-ref", "origin/main"], capture_output=True, text=True)
if guard.returncode != 0:
    atomic_write(retired)
    sys.exit("post-write guardrail failed; restored .sops-retired-recipients:\n" + (guard.stdout + guard.stderr).strip())
print(guard.stdout.strip())
print("retired", len(lines), "keys")
EOF
```
Commit with `git commit -s`, push, open the PR, and merge.

Then clean up local key and Connect files:
1. Delete `"$K/$c-old.txt"`.
2. Once the new key and Connect credentials/tokens are verified in their **Private** 1Password items, delete
   `"$K/$c-new.txt"`, every file inside `"$K/$c-connect/"`, and `rmdir "$K/$c-connect"`. Keep
   `"$K/connect-server-topology.txt"` until all three Connect clusters (`k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`)
   are finished, then delete it. Check `ls -la "$K"` and `~/Downloads/` to ensure no leftover token, header, or
   credentials file remains.
3. Mark the cluster's entry `RETIRED` in the old `SOPS Keys` note.
4. Comment on CODE-139 and CODE-136 (cluster, **masked** retired key, PR numbers, the Ready checks, the date the old
   Connect server/tokens were revoked; no values, no hostnames).
5. When all clusters are done, `cd` **out** of `.claude/worktrees/sops-rekey-clusters` to the main repository root
   first (never remove a worktree while your shell is inside it):
   ```sh
   cd ../../..
   git worktree remove .claude/worktrees/sops-rekey-clusters
   ```

## Post-Slack-webhook-rotation alert-path test

Whenever the shared Slack incoming webhook (`vaults/k8s_secrets/items/slack-url`) is rotated — whether during or
alongside a re-key — **verify every live alert path before deleting the old webhook URL** (never print the webhook
URL, tokens, or Secret data):

1. **Grafana Cloud contact point (`kubenuc` and `k8s-vms-daniele` alerts, including `flux-freshness-guard`):**
   Open Grafana UI → **Alerting** → **Contact points** → `infra-slack` → **Test**, and confirm the test message
   arrives in `#infrastructure`. (Wait for Terraform to apply the new webhook URL first if rotated outside the UI.)
2. **Flux `notification-controller` (`kubenuc`, `k8s-vms-daniele`, and `k3s-rabbit`):**
   First confirm the synced `flux-system/slack-url` Secret matches the rotated 1Password item **without printing
   either value** (compares SHA-256 digests locally in memory), then check `Provider/slack`,
   `Alert/fluxcd-notifications`, and **redacted** `notification-controller` logs (raw logs can contain webhook URLs
   or proxy credentials):
   ```sh
   for CTX in YOUR_KUBENUC_CTX YOUR_K8S_VMS_CTX YOUR_K3S_RABBIT_CTX; do
     echo "=== $CTX ==="
     python3 - "$CTX" <<'EOF'
   import base64, hashlib, subprocess, sys
   ctx = sys.argv[1]
   op_val = subprocess.run(
       ["op", "read", "op://k8s_secrets/slack-url/address"],
       capture_output=True, text=True, check=True,
   ).stdout.strip()
   sec_b64 = subprocess.run(
       ["kubectl", "--context", ctx, "-n", "flux-system", "get", "secret", "slack-url", "-o", "jsonpath={.data.address}"],
       capture_output=True, text=True, check=True,
   ).stdout.strip()
   sec_val = base64.b64decode(sec_b64).decode().strip()
   same = hashlib.sha256(op_val.encode()).digest() == hashlib.sha256(sec_val.encode()).digest()
   print("slack-url digest:", "MATCH" if same else "MISMATCH")
   if not same:
       sys.exit(f"STOP: {ctx} flux-system/slack-url does not match 1Password yet")
   EOF
     kubectl --context "$CTX" -n flux-system get provider slack -o wide
     kubectl --context "$CTX" -n flux-system get alert fluxcd-notifications -o wide
     kubectl --context "$CTX" -n flux-system logs deploy/notification-controller --since=15m \
       | sed -E 's#hooks\.slack\.com/[^" ]+#hooks.slack.com/REDACTED#g; s#://[^/@ ]+@#://REDACTED@#g' \
       | grep -iE 'slack|error|403|404|invalid_token|no_service' | tail -n 20 || true
   done
   ```
   Trigger a benign Flux error-path/notification check (or wait for the next real event) and confirm a message
   actually lands in `#infrastructure` with no delivery errors in `notification-controller` logs.
   - Note: `oc-ampere` currently has **no** Slack `Provider`/`Alert` and **no** 1Password Operator, so there is no
     Flux-to-Slack alert path to test there yet.
3. **Other Slack webhook consumers:** run the remaining consumer checks listed in
   `docs/credential-rotation-checklist.md` (Graylog `MailAlertsSlack`, Falcosidekick, Bareos, and AWX) before
   revoking the old webhook URL.

## 1Password Connect & Operator rotation/restart

Use this standalone procedure for **operator-token-only rotation** on `k3s-rabbit`, `k8s-vms-daniele`, or
`kubenuc`. For a full **Connect server credentials replacement** (which immediately invalidates every external
consumer token), follow **Step 5** above instead — on `kubenuc` that cuts off Terraform CI, local Terraform/external-data
scripts, your shell, `docker/agents`, and Ansible simultaneously and requires a planned maintenance window.

Both Deployments deliberately omit Stakater Reloader annotations (even though chart `2.4.4` exposes
`connect.annotations` and `operator.annotations`): `onepassword-connect` mounts its credentials via `subPath`
(never refreshed in a running pod), `onepassword-connect-operator` reads its token from a `secretKeyRef` env var
(frozen at pod start), and auto-reloading both in parallel would bypass the ordered rollout and token authentication
gate below.

Set the local variables first (replace uppercase placeholders before running):
```sh
export K=~/.sops-rekey
c=kubenuc
CTX=YOUR_CONTEXT
ENDPOINT=CONNECT_ENDPOINT
EXPECTED_REV=EXPECTED_COMMIT_SHA
```

1. **Pre-proof check (is the cluster synced and when did the pod start?).** Check the running
   `onepassword-connect` pod's `startTime`, verify `1password-secrets` is `Ready=True` at the expected commit, and
   compare against the 1Password item's `updated_at` timestamp (note: Flux's `lastAppliedRevision` identifies the
   applied Git commit, not a Secret update timestamp — only the Flux revision check plus the live token auth check
   below are reliable proofs):
   ```sh
   kubectl --context "$CTX" -n 1password get pods -l app.kubernetes.io/component=connect \
     -o custom-columns=NAME:.metadata.name,STARTED:.status.startTime
   kubectl --context "$CTX" -n flux-system get kustomization 1password-secrets \
     -o jsonpath='ready={.status.conditions[?(@.type=="Ready")].status} applied={.status.lastAppliedRevision}{"\n"}'
   op item get "ITEM_ID" --vault "VAULT" --format json \
     | python3 -c 'import json,sys; d=json.load(sys.stdin); print("item updated_at:", d.get("updated_at"))'
   ```
   Confirm `applied=` ends with `@sha1:$EXPECTED_REV` (or a descendant) before continuing.
2. **Restart the Connect server first** (required whenever the server credentials changed; if it fails to roll out,
   stop — do not restart the operator):
   ```sh
   kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect \
     && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect --timeout=180s
   ```
3. **Authenticate the new operator token** against the live Connect server before restarting the operator (pass the
   token via a mode-`600` header file inside a `umask 077` subshell; never print the token or put it in argv).
   `GET /v1/vaults` must return HTTP `200`:
   ```sh
   (
     umask 077
     trap 'rm -f "$K/hdr"' EXIT
     { printf 'Authorization: Bearer '; tr -d '\r\n' < "$K/$c-connect/token"; printf '\n'; } > "$K/hdr"
     code="$(curl -sS -o /dev/null -w '%{http_code}' -H @"$K/hdr" "$ENDPOINT/v1/vaults")"
     echo "operator token check: HTTP $code"
     test "$code" = "200"
   )
   ```
4. **Restart the operator** only after step 3 returns HTTP `200`, then wait one polling cycle (~60 s) and verify
   operator logs show no authentication errors and `OnePasswordItem` resources remain healthy:
   ```sh
   kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect-operator \
     && kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect-operator --timeout=180s
   kubectl --context "$CTX" -n 1password logs deployment/onepassword-connect-operator --since=5m \
     | grep -iE 'error|unauthor|forbidden|not found' | head
   kubectl --context "$CTX" get onepassworditem -A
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
