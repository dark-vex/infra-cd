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
   Flux's behaviour, not exercised here): a failure is stale, not an outage.
3. **The Connect credentials are replaced, not re-encrypted.** They sat under an exposed key in a public repository,
   so each cluster gets a **new Connect server** and new tokens. The files keep their Secret name, namespace and
   keys; their values change; they are encrypted to the new age key only.
4. **Connect and the operator read their credentials once, at pod start, and nothing restarts them for you.** A
   Reloader runs on `kubenuc` and `k8s-vms-daniele`, but the Connect and operator Deployments carry no Reloader
   annotation (and there is none on `k3s-rabbit`), and the credentials are a `subPath` mount, which Kubernetes never
   updates in a running pod. Flux updating the Secret changes nothing in the running pods. You restart them yourself
   (step 5).
5. **A Connect server accepts only the tokens of the server whose credentials it runs.** One pod cannot serve old
   and new tokens, so every consumer of that cluster's Connect must switch to a new token (`kubenuc`: Terraform CI,
   your shell, `docker/agents`, Ansible). That is why `kubenuc` is last and why the swap is planned, see step 5.
6. **The old server stays alive until you revoke it.** Revoking the old server in 1Password is the one step that
   cannot be undone. Until then every stage can be rolled back.

## Where each cluster stands

| Cluster | SOPS files | OnePasswordItems in git | Connect Secrets | Notes |
|---|---|---|---|---|
| `oc-ampere` | `vars` | 0 | none | no 1Password operator at all; only the age half |
| `k3s-rabbit` | `vars` + 2 | 3 (1 vault) | `op-credentials` (key `1password-credentials.json`), `onepassword-token` (key `token`) | not visible through the Kubernetes viewer contexts, facts here are from git |
| `k8s-vms-daniele` | `vars` + 1 | 20 (1 vault) | `1password-connect-credentials` (keys `credentials`, `token`) | |
| `kubenuc` | `vars` + 1 | 27 (2 vaults) | `1password-connect-credentials` (keys `credentials`, `token`) | its Connect also serves Terraform CI (`OP_ENDPOINT`/`OP_TOKEN`), your `OP_CONNECT_*` shell and container, `docker/agents` and Ansible |

`scripts/sops-rekey-cluster.sh list` and `show <cluster>` print the files and rules; a test keeps that table equal to
`.sops.yaml`, the tracked files and the Flux decryption config. One age key per cluster covers all of its files.
The release is the same everywhere: HelmRelease `1p-operator` in the namespace `1password`, chart `connect`, one
release for the Connect server (Deployment `onepassword-connect`) and the operator (Deployment
`onepassword-connect-operator`).

**Order: `oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`.** `oc-ampere` is the smallest (age only, nothing to
replace), so it proves the in-cluster key procedure first; `kubenuc` is last because the most depends on it.

## Prerequisites

Those of the first runbook, plus: a kubeconfig context per cluster that can write (yours, never an assistant's);
`flux` CLI (optional, `kubectl` is enough); the 1Password account access to create Connect servers and tokens (console,
or the `op connect` commands, check `op connect --help` for the flags of your version); and
`umask 077; export K=~/.sops-rekey; mkdir -p "$K"; chmod 700 "$K"` as described there. In the commands below,
`CTX` is the kubeconfig context of the cluster you are working on.

## Per cluster, in this order

Replace `kubenuc` with the cluster. Do each cluster completely before starting the next one.

### Step 0: the keys

```sh
export K=~/.sops-rekey; umask 077; c=kubenuc; CTX=<your context for this cluster>
op read "op://<vault>/<SOPS Keys item>/<$c field>" > "$K/$c-old.txt"     # the old cluster key
test "$(grep -c '^AGE-SECRET-KEY-' "$K/$c-old.txt")" -eq 1
age-keygen -o "$K/$c-new.txt"
age-keygen -y "$K/$c-new.txt"                                              # public key, safe to print
```
Store the new private key in a **new** 1Password item in a vault that no Connect token can read (not in the old
`SOPS Keys` note). The scripts below check that each key file holds exactly one key and that the old key is a
recipient of the cluster's files.

### Step 1: prepare the new Connect server and tokens (1Password side, no cluster change)
Skip for `oc-ampere`.

1. **Which vaults?** The new server must be granted at least the vaults the operator reads. This prints them from
   git, to your terminal only (do not paste or commit the output):
   ```sh
   scripts/sops-rekey-connect-vaults.sh "$c"
   ```
   An item in a vault the server cannot read stops syncing (its Kubernetes Secret stays as it was). For the
   tokens of the consumers outside the cluster add `--consumers`: it lists the literal vault values that
   `terraform/` and `ansible/` name. These are candidates only (variables such as `local.x` are not resolved):
   check them in the code and in the 1Password console, so that the Terraform and Ansible tokens get the vaults
   they use.
2. **Create the new server and one token per consumer** following the Connect console checklist on CODE-136
   (comment 19759): a new server (never reuse the old one) with exactly those vaults, one token per consumer
   (for `kubenuc` the operator, Terraform CI, your shell and container, `docker/agents`, Ansible), each with the
   fewest vaults, read-only unless it must write, an expiry you choose and record, each stored in a **new**
   1Password item. The credentials file that creating the server writes goes to `$K/$c-connect/` (mode 700).
4. **Put the two values the Secret needs into files named after the Secret keys, in the SAME FORMAT as today**
   (today the credentials are the raw JSON file, not base64: the chart mounts them as a file with a `subPath`,
   and the token is the raw token string):

   | Cluster | Files in `$K/<cluster>-connect/` |
   |---|---|
   | `kubenuc`, `k8s-vms-daniele` | `credentials` (the credentials file) and `token` (the operator's token) |
   | `k3s-rabbit` | `1password-credentials.json` and `token` |

   The format must match the Secret that exists now: raw JSON versus base64 of it is a classic outage. The helper in
   step 4 compares the two (it prints only a format class: `json`, `base64-json`, `jwt`, `text`) and refuses a
   mismatch. For base64: `base64 < file | tr -d '\n' > "$K/$c-connect/credentials"`.
5. **Pre-flight, optional but recommended, not rehearsed by the author:** run a throwaway Connect with the new
   credentials on your machine (the 1Password quick-start: the `1password/connect-api` and `1password/connect-sync`
   images at the version the cluster runs, one shared data volume, the credentials file mounted) and check that
   `GET /v1/vaults` with the operator's token answers `200` and lists the vaults of step 1. Check the status code
   only, with the token in a header file (`curl -H @file`), never as an argument. If it does not work in a few
   minutes, skip it: the swap is reversible until the old server is revoked.

### Step 2: the age key into the cluster, old and new together
Do this **before** the phase A PR is merged.

```sh
# the Secret must have exactly one key, age.agekey (names only, no values)
kubectl --context "$CTX" -n flux-system get secret sops-age -o json | python3 -c 'import json,sys; print(sorted(json.load(sys.stdin)["data"]))'
# one private key per line, both keys, no comment lines
grep -h '^AGE-SECRET-KEY-' "$K/$c-old.txt" "$K/$c-new.txt" > "$K/$c-both.txt"
kubectl --context "$CTX" -n flux-system create secret generic sops-age --from-file=age.agekey="$K/$c-both.txt" --dry-run=client -o yaml \
  | kubectl --context "$CTX" replace -f -
rm -P "$K/$c-both.txt"
# verify by count only: must print 2
kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' | base64 --decode | grep -c '^AGE-SECRET-KEY-'
```
`replace` (not `apply`) so that no last-applied annotation copies the key into the object. The command prints no key.
`replace` also drops any label or annotation the Secret has; look first:
`kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.metadata.labels}{"\n"}{.metadata.annotations}'`.
Then make the cluster read it and check it still decrypts with the old key present:
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets     # Ready True
```
(`1password-secrets` does not exist on `oc-ampere`.) Kustomize-controller reads the Secret on each reconcile; no
restart is needed (inferred).

### Step 3: phase A, add the new recipient to every file of the cluster
```sh
git switch main && git pull --ff-only && git switch -c "chore/sops-rekey-$c-phase-a"
scripts/sops-rekey-cluster.sh a "$c"
```
The script is fail-closed and resumable (it refuses `main`, a branch without `origin/main`, any stray change; validates
everything before changing anything; ends with a proof). Read its output: it must end with
`OK: phase a of <cluster> is done and proven`. Commit with `-s`, push, open the PR, merge when `sops-recipient-policy`,
`gitleaks` and `GitGuardian` are green. Then wait for Flux and check:
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system     # not on oc-ampere
kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets
```
Both must be `Ready True` with `Applied revision: ...@sha1:<the commit you merged>`, and the message must not mention
decryption. The pods are untouched: the Secret values did not change in phase A.

### Step 4: phase B, new data key for `vars`, the Connect Secrets replaced
```sh
git switch main && git pull --ff-only && git switch -c "chore/sops-rekey-$c-phase-b"
scripts/sops-rekey-cluster.sh b-vars "$c"                  # vars: drop the old recipient, new data key
python3 scripts/sops-rekey-connect-replace.py "$c"         # connect: new server's values, new key only (skip on oc-ampere)
```
`b-vars` re-keys the `vars` file. `sops-rekey-connect-replace.py` rebuilds each Connect Secret from the files of step 1:
the plaintext only travels over a pipe to `sops` (never a file in the repository), the new file gets a **fresh data
key** and only the new recipient, and it refuses a missing input, an input equal to the current value, a format that
differs from the current one, extra or missing keys, `main`, a dirty tree, or a base without phase A. It prints file
names, key names and format classes, never a value. Its proof says the old key can no longer decrypt the file and the
data key changed. A Connect file that someone already re-keyed by hand (`sops rotate --rm-age` leaves the OLD
credentials in it) is never certified: the helper accepts a file that already has only the new key only when every
value in it equals your prepared input, and refuses otherwise.

Commit with `-s`, push, open the PR, merge when green. **Merging changes the Secret in the cluster but not the pods**
(point 4). Wait for Flux to apply it before step 5, otherwise a restart would read the old Secret:
```sh
flux --context "$CTX" reconcile source git flux-system -n flux-system
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system     # not on oc-ampere
kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets     # both Ready True at the merged commit (on oc-ampere only cluster-vars)
```
If a Connect or operator pod restarts by itself between this point and step 5 (a node drain; the operators restart
often), it picks up the new Secret while the other still has the old one: syncing fails until step 5 is done, nothing
is lost (the `subPath` mount of the credentials does not update a running pod). Do step 5 right away.

### Step 5: the swap (the only moment consumers are affected)
Skip for `oc-ampere`. Have every consumer's new token ready and the old ones still in their 1Password items.

```sh
kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect
kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect --timeout=180s
kubectl --context "$CTX" -n 1password rollout restart deployment/onepassword-connect-operator
kubectl --context "$CTX" -n 1password rollout status deployment/onepassword-connect-operator --timeout=180s
```
Connect first, then the operator. Check the operator and the items:
```sh
kubectl --context "$CTX" -n 1password logs deployment/onepassword-connect-operator --since=5m | grep -iE 'error|unauthor|forbidden|not found' | head
kubectl --context "$CTX" get onepassworditem -A        # the status columns depend on the operator version: all must be healthy
```
Then the consumers, one at a time, each proven before the next (the endpoint does not change, only the token):
- **the new token against the new server**, status code only, token in a header file, not an argument:
  `{ printf 'Authorization: Bearer '; tr -d '\r\n' < "$K/$c-connect/<consumer file>"; printf '\n'; } > "$K/hdr"; curl -sS -o /dev/null -w '%{http_code}\n' -H @"$K/hdr" "$ENDPOINT/v1/vaults"; rm -P "$K/hdr"`
  (the token never goes through a shell expansion or a command line; `curl -H @file` needs curl 7.55 or newer,
  checked with 8.7.1)
  must print `200`;
- **Terraform CI** (`kubenuc`): `gh secret set OP_TOKEN --env terraform-prod --repo dark-vex/infra-cd < "$K/<terraform token file>"`
  (`OP_ENDPOINT` is unchanged), then prove it with a plan of the active stack (a throwaway PR as in the first
  runbook, approve the plan, it must end "No changes");
- **your shell and container, `docker/agents`, Ansible**: update where each reads `OP_CONNECT_TOKEN` and run one
  read-only command with each.

Do not delete the old tokens or the old 1Password items yet.

### Step 6: finalize, the cluster key on the new key only
```sh
grep -h '^AGE-SECRET-KEY-' "$K/$c-new.txt" > "$K/$c-new-only.txt"
kubectl --context "$CTX" -n flux-system create secret generic sops-age --from-file=age.agekey="$K/$c-new-only.txt" --dry-run=client -o yaml \
  | kubectl --context "$CTX" replace -f -
rm -P "$K/$c-new-only.txt"
kubectl --context "$CTX" -n flux-system get secret sops-age -o jsonpath='{.data.age\.agekey}' | base64 --decode | grep -c '^AGE-SECRET-KEY-'   # 1
flux --context "$CTX" reconcile kustomization cluster-vars -n flux-system
flux --context "$CTX" reconcile kustomization 1password-secrets -n flux-system     # not on oc-ampere
kubectl --context "$CTX" -n flux-system get kustomization cluster-vars 1password-secrets     # Ready True, no decryption message (oc-ampere: only cluster-vars)
```
Before the switch, prove that both Kustomizations have already applied the phase B commit or a later one. Flux
follows `main` forward only, so once they have, no older revision (with the old recipient) can be applied after
the Secret becomes new-only. `MERGE` is the merge commit of the phase B PR:
```sh
git fetch origin && MERGE=<merge commit of the phase B PR>
for k in cluster-vars 1password-secrets; do      # oc-ampere: cluster-vars only
  rev=$(kubectl --context "$CTX" -n flux-system get kustomization "$k" -o jsonpath='{.status.lastAppliedRevision}' | sed 's/.*@sha1://')
  git merge-base --is-ancestor "$MERGE" "$rev" && echo "$k: at or after phase B" || echo "$k: BEHIND, do not switch yet"
done
```
Do not switch while either says BEHIND, or while a reconcile is still running. A PR opened from before phase B only
matters if it changes these SOPS files, and then the guardrail fails it in CI.

### Step 7: observe, then revoke the old server (irreversible)
Wait a few hours, not days (the old server is assumed exposed): operator logs quiet, items syncing, every consumer
working. Then delete the **old Connect server** in 1Password, which kills all its tokens at once, and the old token
items. After this, rollback is forward-only.

### Step 8: retire the old age key, clean up, record
A last PR, the same day, with no other SOPS change in parallel:
```sh
git switch main && git pull --ff-only && git switch -c "chore/sops-rekey-$c-retire"
STEMS=("$c")
python3 - "$K" "${STEMS[@]}" <<'EOF'
import datetime, re, subprocess, sys
K, stems = sys.argv[1], sys.argv[2:]
rules = open('.sops.yaml').read()
retired = open('.sops-retired-recipients').read()
lines = []
for stem in stems:
    pub = subprocess.run(['age-keygen', '-y', f'{K}/{stem}-old.txt'], capture_output=True, text=True, check=True).stdout.strip()
    assert re.fullmatch(r'age1[a-z0-9]{58}', pub), f'{stem}: not a public key'
    assert pub not in rules, f'{stem}: the old key is still in .sops.yaml, phase B is not done'
    assert pub not in retired, f'{stem}: already retired'
    lines.append(f'{pub}  # {stem}, retired {datetime.date.today().isoformat()}\n')
open('.sops-retired-recipients', 'a').write(''.join(lines))   # written only after every check passed
print('retired', len(lines), 'keys')
EOF
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
```
Commit with `-s`, push, open the PR, merge. Then `rm -P "$K/$c-old.txt"`; once each new key is in its 1Password item,
`rm -P "$K/$c-new.txt"` and the files in `$K/$c-connect/`; mark the cluster's entry `RETIRED` in the old `SOPS Keys`
note; comment on CODE-139 and CODE-136 (cluster, **masked** retired key, PR numbers, the Ready checks, the date the old
Connect server was revoked; no values, no hostnames).

## Rollback

| Where it went wrong | What to do |
|---|---|
| Step 2 (`sops-age` with two keys) | Put the Secret back as it was: `replace` it with the old key only. Nothing in git changed. |
| Step 3 (phase A) PR fails or Flux not Ready | Close it, or `git revert` it if merged. The cluster still decrypts with the old key (it is in `sops-age`). |
| Step 4 (phase B) merged, **before** the restart | `git revert` the PR. Flux restores the old Secret; nothing was restarted, nothing was affected. |
| Step 5, after the restart, before the consumers | `git revert`, wait for Flux, restart Connect then the operator: the old server (still alive) serves again; consumers still hold their old tokens and work. |
| Step 5, after some consumers were re-tokened | As above, and put each re-tokened consumer's **old** token back (that is why they are kept). |
| Step 6 (`sops-age` new only) fails | Restore the two-key Secret (step 2 command), reconcile, diagnose, `git revert` phase B if needed (allowed until step 8). |
| After step 7 (old server revoked) | **Forward-only.** Fix forward with the new server; the old one cannot come back. |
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
- It cannot prove a value is really encrypted or a MAC valid: the `decrypt` and `rotated` checks are that proof.
- `k3s-rabbit` was not visible through the Kubernetes viewer, so its live state (pods, restart counts) was not checked.
- Other secrets that sit next to these are not covered: `k3s-rabbit`'s `FluxInstance` sets `pullSecret: flux-system`
  (the Git credential of that cluster, created by the owner, not in git), and every cluster has Flux Git access
  credentials of its own. Inspect and rotate them as part of CODE-138 if they are tokens or deploy keys.
- The pre-flight with a local Connect is described, not rehearsed.
