# SOPS age re-key runbook: Terraform stacks (CODE-139)

The companion of `docs/sops-rekey-runbook.md` (read it first: the idea, the hygiene rules, phase A and
phase B, why `sops rotate` and not `updatekeys`, the rollback logic). This one covers the 13 Terraform
stacks that carry a `secrets.sops.yaml`, and only what is different for them. Everything that touches a
private key is done by the owner on the owner's machine; nobody else sees a private key.

## What is different for Terraform stacks

1. **Decryption is the Terraform provider, in a plan.** The `carlpett/sops` provider reads the file at plan
   time with `SOPS_AGE_KEY` from the GitHub secret named in the table. There is no `sops` CLI in CI. A
   re-key changes ciphertext only, so a good stack plan is **"No changes"**.
2. **Only one stack can run in CI today.** After the HCP Terraform incident, 15 of the 16 Terraform
   workflows were **disabled** (`disabled_manually`); only `terraform-netbox.yml` is active, and `netbox` is
   the only stack on a working backend (S3). The other twelve stacks are on the suspended HCP backend. So
   the "a plan proves the re-key" evidence exists for `netbox` only. See "Where each stack stands".
3. **The secrets move into the environment `terraform-prod`.** Every job of every stack workflow already
   runs in it (a test checks this), so no workflow edit is needed: an environment secret overrides the
   repository secret of the same name. Setting it there and deleting the repository copy is part of each
   stack's re-key, like the Connect token.
4. **Every plan and apply of an active workflow waits for your approval click** (required reviewer of
   `terraform-prod`): two clicks per phase for `netbox` (the PR plan, then the apply after the merge, which
   finds no changes). **Never approve a `terraform-prod` deployment for a job that cannot get past
   `init`**: it hands the environment's secrets to a runner for nothing (the `mxp` runner does not exist).
5. **`aws` and `backblaze` share one key today** (`terraform-backblaze.yml` reads `SOPS_AGE_KEY_AWS`,
   against the convention of one key per stack). They are re-keyed together and split.

## Where each stack stands

`scripts/sops-rekey-stacks.sh list` and `show <stack>` print these facts; a CI test keeps the script equal
to `.sops.yaml`, the tracked files, the workflows and the backends.

| Stack | File | GitHub secret | Workflow | Backend | Workflow state | Proof now |
|---|---|---|---|---|---|---|
| `netbox` | `terraform/netbox` | `SOPS_AGE_KEY_NETBOX` | `terraform-netbox` | **S3** | **active** | **CI plan** |
| `aws` | `terraform/aws` | `SOPS_AGE_KEY_AWS` | `terraform-aws` | **S3** | **active** | **CI plan** |
| `backblaze` | `terraform/backblaze` | `SOPS_AGE_KEY_BACKBLAZE` (the workflow reads the AWS one today) | `terraform-backblaze` | **S3** | **active** | **CI plan** |
| `auth0` | `terraform/auth0` | `SOPS_AGE_KEY_AUTH0` | `terraform-auth0` | **S3** | **active** | **CI plan** |
| `authentik` | `terraform/authentik` | `SOPS_AGE_KEY_AUTHENTIK` | `terraform-authentik` | **S3** | **active** | **CI plan** |
| `cloudflare-tunnel` | `terraform/cloudflare-tunnel` | `SOPS_AGE_KEY_CLOUDFLARE_TUNNEL` | `terraform-cloudflare-tunnel` | **S3** | **active** | **CI plan** |
| `dns` | `terraform/DNS` | `SOPS_AGE_KEY_DNS` | `terraform-dns` | **S3** | **active** | **CI plan** |
| `portainer` | `terraform/portainer` | `SOPS_AGE_KEY_PORTAINER` | `terraform-portainer` | **S3** | **active** | **CI plan** |
| `oci-ams-vpn` | `terraform/oci/ams_vpn` | `SOPS_AGE_KEY_OCI_AMS_VPN` | `terraform-oci` | **S3** | **active** | **CI plan** |
| `oci-test-vpn` | `terraform/oci/test_vpn` | `SOPS_AGE_KEY_OCI_TEST_VPN` | `terraform-oci` | **S3** | **active** | **CI plan** |
| `bio` | `terraform/proxmox/gozzi-hpelvisor` | `SOPS_AGE_KEY_BIO` | `terraform-bio` (runner `LGU`) | **S3** | **active** | **CI plan** |
| `psp` | `terraform/proxmox/rabbit` | `SOPS_AGE_KEY_PSP` | `terraform-psp` | **S3** | **active** | **CI plan** |
| `ec200` | `terraform/proxmox/ec200` | `SOPS_AGE_KEY_EC200` | `terraform-mxp` (runner label `mxp`, none exists) | HCP | disabled | offline; the file is only `lxc: {}` |

Not in scope: `terraform-grafana`, `terraform-grafana-drift`, `terraform-hostbrr` and the generic
`terraform.yml` read no SOPS file.

The values in these files are non-credential topology (zone IDs, tunnel IDs, hostnames, addresses), which is
why none of this is urgent in the way the credential rotations are; it is done so that the old exposed keys
stop being the ones in use.

## Which order, and what "offline proof" means

- **Wave 0, now: `netbox`.** It has the full CI proof and is the canary for this whole procedure.
- **The other twelve: re-key each one in the same sitting in which it moves to the new backend** (CODE-144),
  when its workflow is **re-enabled for its migration PR**. Re-enabling also re-arms the push apply on `main`,
  so the first run after it must be the PR plan (the import plan, "N to import, 0 to change") and you merge only
  after reading it. Then its plan works again and proves the new key.
- **Fast path, if you want a stack re-keyed before it migrates:** do steps 0 to 4 with the offline proof
  (the new key decrypts, the old key fails, the data key is new, the guardrail passes) and **stop before
  step 6a**: keep the old key file and do not retire it until the first green CI plan after the migration.
  The offline proof cannot catch a typo in the environment secret, the wiring of `terraform-oci` (two secrets
  in one workflow) or `terraform-backblaze`, or a runner detail; that first green plan does, and if it fails
  you fix the secret from the 1Password item (the file itself is fine, the offline proof used the same key
  file).

## Prerequisites

Those of the first runbook, plus: you can set environment secrets (`gh secret set --env` needs repository
admin), you are the required reviewer of `terraform-prod`, and `K=~/.sops-rekey` exists with mode 700 as
described there (`umask 077; export K=~/.sops-rekey; mkdir -p "$K"; chmod 700 "$K"`).

## The procedure, for one stack

Replace `netbox` with the stack. Do **aws and backblaze together** as described in their own section.

### Step 0: the old key

```sh
export K=~/.sops-rekey; umask 077
stack=netbox
scripts/sops-rekey-stacks.sh show "$stack"            # file, secret, workflow, backend of this stack

# the old private key of this stack, one key per file, from the 1Password note
op read "op://<vault>/<SOPS Keys item>/<$stack field>" > "$K/$stack-old.txt"
```
The phase script below checks that the file holds exactly one private key and that its public key is a
recipient of the stack's file, and stops otherwise.

### Step 1: the new key

```sh
age-keygen -o "$K/$stack-new.txt"
age-keygen -y "$K/$stack-new.txt"                     # public key, safe to print
```
Store the private key in a **new** 1Password item (for example `SOPS age key $stack (2026-12)`) in a vault that
no Connect token can read; not in the old `SOPS Keys` note.

### Step 2: phase A, add the new recipient

```sh
git switch main && git pull --ff-only && git switch -c "chore/sops-rekey-$stack-phase-a"
scripts/sops-rekey-phase.sh a "$stack"
```
The script is **fail-closed and resumable**. Before it changes anything it checks that you are on a branch
(not `main`, not detached) that contains `origin/main`, that nothing else is modified or untracked in the
working tree (only `.sops.yaml` and the stack files may change), and that the keys, the rule and the file are
in the expected state; it stops at the first problem; it skips what is already done if you run it again after
an interruption; and it ends with a proof (the guardrail, which keys decrypt the file, that the data key is
new, that no private key is in the diff or in an untracked file). Read its output: it must end with
`OK: phase a of <stack> is done and proven`. Do not replace it with hand-typed commands: in an interactive
shell without `set -e`, a refused edit can be followed by a successful rotation and leave a half-applied state.

### Step 3: give the stack both keys in `terraform-prod`, open the phase A PR

```sh
grep -h '^AGE-SECRET-KEY-' "$K/$stack-old.txt" "$K/$stack-new.txt" \
  | gh secret set "$(scripts/sops-rekey-stacks.sh show "$stack" | cut -f3)" --env terraform-prod --repo dark-vex/infra-cd
```
Commit with `git commit -s`, push, open the PR.
- **`netbox` (active):** its workflow runs on the PR and waits for your approval of the `terraform-prod`
  deployment: approve it; the plan must end **"No changes"** and the job must not fail.
- **Every other stack (workflow disabled):** nothing runs, nothing asks for approval. The checks that must be
  green are `sops-recipient-policy`, `gitleaks` and `GitGuardian`. Do not enable the stack's workflow just
  for this.

Merge when green (for `netbox`, approve the apply after the merge too: it finds no changes).

### Step 3b: delete the repository copy of the secret

Once the environment secret has the stack's key(s) and the phase A PR is merged, the repository-level secret
of the same name is dead weight and a source of confusion; delete it so that a later plan can only be using
the environment one:
```sh
gh secret delete "$(scripts/sops-rekey-stacks.sh show "$stack" | cut -f3)" --repo dark-vex/infra-cd
```
(For aws and backblaze see the split section: both repository copies go after both phase A PRs merged.)

### Step 4: phase B, remove the old recipient

```sh
git switch main && git pull --ff-only && git switch -c "chore/sops-rekey-$stack-phase-b"
scripts/sops-rekey-phase.sh b "$stack"
```
The file now has a **new data key** and only the new recipient; the old key must fail to decrypt it (the
script's proof says so). It needs a base that already has phase A (merged, `git pull`ed). If the old recipient
turns out to be gone already but the file differs from the base, the script does not trust a changed MAC: it
replaces the data key again (a stray `sops updatekeys` keeps the data key and would otherwise pass for a
rotation). Commit with `-s`, push, open the PR. For `netbox`, approve the plan: it decrypts the
new-only file with the environment secret (the repository copy is gone) and must say **"No changes"**: that is
the CI proof of the new key. Merge when green. For a disabled stack the merge needs only the three checks above.

### Step 5: finalize, the environment secret on the new key only

Only for a stack with a CI proof (`netbox`), or later for the others at their first green plan after migration.
Before switching, make sure nothing in flight still needs the old key: `gh pr list --state open` (an open PR
branched before phase A has old-only files) and `gh run list --status in_progress`.
```sh
grep -h '^AGE-SECRET-KEY-' "$K/$stack-new.txt" \
  | gh secret set "$(scripts/sops-rekey-stacks.sh show "$stack" | cut -f3)" --env terraform-prod --repo dark-vex/infra-cd
```
Canary: a throwaway PR from a branch of this repository that adds a comment line to a `.tf` file of the stack
(for netbox: `printf '\n# canary\n' >> terraform/netbox/provider.tf`); approve the plan, it must end "No
changes"; close the PR without merging and delete the branch.

### Step 6a: retire the old key (the last PR)

Only after step 5, and for a shared key only after **every** stack that used it. `STEMS` are the names of the
old key files (`$K/<stem>-old.txt`) to retire:

```sh
git switch main && git pull --ff-only && git switch -c chore/sops-rekey-retire
STEMS=(netbox)                          # aws and backblaze share one old key: STEMS=(aws), once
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
Commit with `-s`, push, open the PR, merge. Then:
1. `rm -P "$K/<stem>-old.txt"`, and for the split also the copy `"$K/backblaze-old.txt"` (a second copy of the
   same compromised key); after you have checked that each new private key is in its 1Password item,
   `rm -P "$K/<stack>-new.txt"` as well.
2. Mark the entry `RETIRED` in the old `SOPS Keys` note.
3. Comment on CODE-139: the stack(s), the **masked** retired key, PR numbers, the green plan (or "offline
   proof only, first plan after migration pending"), and that `decrypt fail` for the old key and the data-key
   check passed. No key material, no hostnames.

## The aws and backblaze split

One old key opens both files. They get **two different new keys**, and the backblaze workflow learns its own
secret. Do both stacks in the same PRs.

1. Step 0: the old key file is the same for both: `op read ... > "$K/aws-old.txt"`, then
   `cp "$K/aws-old.txt" "$K/backblaze-old.txt"`.
2. Step 1: two new keys, `$K/aws-new.txt` and `$K/backblaze-new.txt`, two 1Password items.
3. Step 2: `scripts/sops-rekey-phase.sh a aws` and `scripts/sops-rekey-phase.sh a backblaze`. Each edits only
   its own rule and its own file, so the other keeps the old key until its turn.
4. In the same phase A PR, point the workflow at its own secret (the script reports the workflow as an extra
   changed file, which is expected here):
   ```sh
   python3 - <<'EOF'
   p = '.github/workflows/terraform-backblaze.yml'
   s = open(p).read()
   assert s.count('secrets.SOPS_AGE_KEY_AWS') == 2
   open(p, 'w').write(s.replace('secrets.SOPS_AGE_KEY_AWS', 'secrets.SOPS_AGE_KEY_BACKBLAZE'))
   EOF
   ```
5. Step 3: set **both** environment secrets: `SOPS_AGE_KEY_AWS` (old + `aws-new`) and
   `SOPS_AGE_KEY_BACKBLAZE` (old + `backblaze-new`). A repository-level `SOPS_AGE_KEY_BACKBLAZE` exists (set
   on 2026-09-13) and was never read by the workflow; do not trust its content.
6. Step 3b, once **both** phase A PRs merged: delete **both** repository copies, `SOPS_AGE_KEY_AWS` and
   `SOPS_AGE_KEY_BACKBLAZE`.
7. Step 4 for both: `scripts/sops-rekey-phase.sh b aws`, `... b backblaze`.
8. Step 6a with `STEMS=(aws)`: the one old key, once, after **both** stacks are done. The retirement refuses
   while any rule still lists it. Delete **both** copies of the old key file, `$K/aws-old.txt` and
   `$K/backblaze-old.txt`.

## `ec200`

Its file is only `lxc: {}` and its workflow wants a runner labelled `mxp` that no longer exists (the MXP site
was decommissioned, CODE-91), so nothing ever decrypts it in CI and approving its deployment would queue
forever. Decide separately whether the stack and its secret should be **removed** (then delete its rule and
file and retire its key, which is cheaper and safer than re-keying an empty file); otherwise re-key it
offline like the others.

## Rollback

| Where it went wrong | What to do |
|---|---|
| Phase A PR fails (`sops-recipient-policy`) | Close it. The environment secret with both keys is harmless. |
| Phase A merged, the `netbox` plan fails | First check the environment secret holds **both** keys (step 3 command), then `git revert` the PR. |
| Phase B PR fails, or the `netbox` plan fails | Close it, or `git revert` it if merged (allowed: nothing is retired yet). Put **both** keys back into the environment secret first (step 3 command), then find the cause and redo it. |
| Step 5 canary fails | The secret now holds only the new key. Restore the two-key value first (step 3 command), then diagnose; if needed `git revert` phase B (allowed before 6a). |
| After step 6a | **Forward-only**: the guardrail now refuses the old key and a shorter retired list on purpose, so a revert cannot be green. Restore the new key into the environment secret from its 1Password item. Re-introducing an old key needs a deliberate, approved removal of its line from `.sops-retired-recipients`, in a PR that says why. |

If you run a stack locally with `SOPS_AGE_KEY_FILE` or the machine's default key file pointing at the old key,
point it at the new one after phase B, or `terraform plan` will fail to decrypt.

## What this does not do

- It does not make old git history safe: old ciphertext stays decryptable with the old key. Credentials must
  be rotated at the source (CODE-137, 138, 140); the values in these files are topology and are accepted as
  exposed.
- Decrypted SOPS values land in the Terraform state, so the state backend must be encrypted and restricted
  (CODE-143 does that).
- A green plan on `netbox` proves the key works; for the HCP stacks the proof comes with their migration.
