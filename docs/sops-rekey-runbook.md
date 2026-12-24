# SOPS age re-key runbook (CODE-139)

The SOPS age private keys of this repository are treated as exposed (HCSEC-2026-64): ciphertext in a
public repository, and the keys sat in a note in state that HCP Terraform held. This runbook replaces
the keys **one area at a time**, with no downtime, and proves each step. It is written for the first
area (the two test clusters) and is the template for every other area (Terraform stacks, production
clusters, Ansible).

The guardrail that makes it safe to do in small steps is `.github/scripts/check-sops-recipients.py`
(workflow `sops-recipient-policy`): a change fails if a SOPS file does not carry exactly the recipients of
its `.sops.yaml` rule (each once), or if it carries a recipient listed in `.sops-retired-recipients`.

**Who does what.** Everything that touches a private key is done by the owner, on the owner's machine.
Claude (or anyone else) never sees a private key: it reviews the PRs by reading public recipient
metadata and the CI results.

## The idea

1. **Phase A, add:** a new key becomes a second recipient of every file in the area (`sops rotate --add-age`).
2. **Overlap:** the CI secret holds both private keys, so nothing breaks while the PRs are in flight.
3. **Phase B, remove:** the old key is removed (`sops rotate --rm-age`), which also makes a new data key.
4. **Finalize:** the CI secret is switched to the new key only and a canary run proves it.
5. **Retire:** only after the canary, the old public key is added to `.sops-retired-recipients`, so the
   guardrail refuses it from then on. This is a separate, last PR on purpose (see Rollback).

`sops updatekeys` is **not** enough for phase B: it keeps the same data key, so a holder of the old key
can unwrap it from older git history and decrypt the new file. Only `sops rotate` makes a new data key.

## Areas in this first run

| Area | Files | Recipient | GitHub secret | e2e that decrypts it |
|---|---|---|---|---|
| `kubenuc-test` | `clusters/kubenuc-test/vars/cluster-vars.sops.yaml` and five `clusters/kubenuc-test/test-credentials/**` | one key for all six | `SOPS_AGE_KEY_KUBENUC_TEST` | `validate-kubenuc` (any `clusters/kubenuc-test/**` change) |
| `k3s-prod-test` | `clusters/k3s-prod-test/vars/cluster-vars.sops.yaml` | a different key | `SOPS_AGE_KEY_K3S_PROD_TEST` | `validate-k8s-vms` (on `clusters/k3s-prod-test/vars/**` since this runbook's PR, and `apps/**`) |

Two independent areas with two independent new keys; the steps are identical. The values inside are fake
or test-only (test FQDNs, static test credentials), so this run mainly proves the procedure.

## Prerequisites

- `sops` 3.13 or newer, `age`, `age-keygen`, `gh` (logged in), `git`, `python3` with PyYAML. Check
  `sops --version`; this runbook was rehearsed with 3.13.3 on macOS with zsh.
- A clean, up-to-date checkout of `main` (`git switch main && git pull --ff-only`).
- The old private keys (the 1Password note `SOPS Keys`) for the area.
- Each PR needs signed commits (`git commit -s`) and a green CI.

## Hygiene rules (read once, they matter)

- Keys live in a directory outside the repository and outside any synced or backed-up folder:
  ```sh
  umask 077; export K=~/.sops-rekey; mkdir -p "$K"; chmod 700 "$K"
  tmutil addexclusion "$K"        # macOS: keep it out of Time Machine
  ```
- Never pass a key as a command-line argument, never `echo` or `cat` a private key, never open a key file
  in an editor with cloud sync or an AI assistant. Keys are written with redirection and read by `sops`
  and `gh secret set` from files or stdin. Start sensitive commands with a space (zsh `setopt
  HIST_IGNORE_SPACE`) so they stay out of shell history.
- Prefer `op read "op://<vault>/<item>/<field>" > "$K/<file>"` to the clipboard (Universal Clipboard and
  clipboard managers keep history). If you must use the clipboard: `pbpaste > "$K/<file>"; pbcopy < /dev/null`.
- A key file must hold exactly one private key (the old note holds many): after writing it,
  `test "$(grep -c '^AGE-SECRET-KEY-' "$K/<file>")" -eq 1`.
- The only things that may be printed or pasted anywhere are **public** keys (`age1...`) and the output of
  `scripts/sops-rekey-verify.sh`.
- `rm -P` overwrites a file before removing it; on APFS and SSDs that is best effort only, so the
  protection is that the keys are retired, not that the files are unrecoverable.

## Step 0: pre-checks, old keys

```sh
# No environment secret may shadow the repository secret the e2e jobs read (both jobs use the
# environment `kubenuc-test`): this must list nothing for SOPS_AGE_KEY_*.
gh api repos/dark-vex/infra-cd/environments/kubenuc-test/secrets --jq '[.secrets[].name]'
gh secret list --repo dark-vex/infra-cd | grep SOPS_AGE_KEY_ | grep -E 'KUBENUC_TEST|K3S_PROD_TEST'   # both present

# The old private keys, one per file, from the 1Password note:
op read "op://<vault>/<SOPS Keys item>/<kubenuc-test field>" > "$K/kubenuc-test-old.txt"
op read "op://<vault>/<SOPS Keys item>/<k3s-prod-test field>" > "$K/k3s-prod-test-old.txt"
for area in kubenuc-test k3s-prod-test; do
  test "$(grep -c '^AGE-SECRET-KEY-' "$K/$area-old.txt")" -eq 1
  # The public key derived from the old private key must be the recipient in .sops.yaml:
  age-keygen -y "$K/$area-old.txt"
  grep -n "clusters/$area" -A1 .sops.yaml                 # the age: lines show the same public key
done
```

If the keys do not match, stop: you took the wrong key.

## Step 1: generate the new keys and store them

```sh
age-keygen -pq=false -o "$K/kubenuc-test-new.txt"
age-keygen -pq=false -o "$K/k3s-prod-test-new.txt"
age-keygen -y "$K/kubenuc-test-new.txt"                   # public key, safe to print
```

Create a **new** 1Password item per key (for example `SOPS age key kubenuc-test (2026-12)`) in a vault that
no Connect token can read and put the private key in it. Do not add it to the old `SOPS Keys` note, which
is the compromised container.

## Step 2: phase A, add the new recipient

```sh
git switch -c chore/sops-rekey-test-clusters-phase-a
OLD_PUB=$(age-keygen -y "$K/kubenuc-test-old.txt")
NEW_PUB=$(age-keygen -y "$K/kubenuc-test-new.txt")

# 2a. The rules first: old -> old,new. The last argument is how many rules must carry the old key
#     (kubenuc-test: 2, the vars rule and the test-credentials rule; k3s-prod-test: 1). The edit stops if
#     the count differs, or if the new key is already there, so a key shared with another area or a
#     second run can never change more than intended.
python3 - "$OLD_PUB" "$NEW_PUB" 2 <<'EOF'
import sys
old, new, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
s = open('.sops.yaml').read()
assert new not in s, "the new key is already in .sops.yaml: this step was already done"
assert s.count(old) == n, f"expected {n} occurrence(s) of the old key in .sops.yaml, found {s.count(old)}"
open('.sops.yaml', 'w').write(s.replace('age: ' + old, 'age: ' + old + ',' + new))
EOF

# 2b. Every file of the area gets the new recipient. `list` gives regular tracked files only (never a
#     symlink); `grep -L` keeps only files that do NOT have the new key yet, so a retry after a partial
#     failure cannot add it twice (sops would add the recipient again, and `--rm-age` later panics or leaves the duplicate).
test "$(scripts/sops-rekey-verify.sh list 'clusters/kubenuc-test/*.sops.yaml' | tr '\0' '\n' | wc -l)" -eq 6
scripts/sops-rekey-verify.sh list 'clusters/kubenuc-test/*.sops.yaml' \
  | xargs -0 grep -L --null "$NEW_PUB" \
  | SOPS_AGE_KEY_FILE="$K/kubenuc-test-old.txt" xargs -0 -I{} sops rotate -i --add-age "$NEW_PUB" {}
```

Repeat 2a and 2b for `k3s-prod-test` (its own keys, rule count `1`, pathspec
`'clusters/k3s-prod-test/*.sops.yaml'`, expect 1 file).

(`grep -L` and `grep -l` exit 1 when nothing matches, which is normal on a retry; do not enable `pipefail` for these
pipelines. `list` succeeds with empty output when nothing matches, so check the file count as shown.)
If 2b stops halfway, do not start over blindly: re-running the same command is safe (it skips the files
that already have the new key). If you are unsure about a file, `git checkout -- <file>` and run it again.

Prove it locally (the output has only file names and good/BAD):

```sh
python3 .github/scripts/check-sops-recipients.py                        # must pass
scripts/sops-rekey-verify.sh decrypt ok "$K/kubenuc-test-old.txt" 'clusters/kubenuc-test/*.sops.yaml'
scripts/sops-rekey-verify.sh decrypt ok "$K/kubenuc-test-new.txt" 'clusters/kubenuc-test/*.sops.yaml'
scripts/sops-rekey-verify.sh rotated origin/main 'clusters/kubenuc-test/*.sops.yaml'
git diff HEAD | grep -cE 'AGE-SECRET-KEY' || true                        # must print 0
git diff HEAD --stat                                                      # only .sops.yaml and the area's files
```

`decrypt` runs sops with an empty home and only the key file you name: sops would otherwise also read the
default key file of the machine (which may hold the old key) and "new key works" could be a lie.

## Step 3: give CI both keys, then open the phase A PR

CI builds the cluster's `sops-age` secret from the GitHub secret and Flux tries every identity in it. During
the overlap the secret must hold **both** private keys, one per line, and nothing else:

```sh
grep -h '^AGE-SECRET-KEY-' "$K/kubenuc-test-old.txt" "$K/kubenuc-test-new.txt" \
  | gh secret set SOPS_AGE_KEY_KUBENUC_TEST --repo dark-vex/infra-cd
grep -h '^AGE-SECRET-KEY-' "$K/k3s-prod-test-old.txt" "$K/k3s-prod-test-new.txt" \
  | gh secret set SOPS_AGE_KEY_K3S_PROD_TEST --repo dark-vex/infra-cd
```

Commit with `git commit -s`, push, open the PR. Expected CI: `sops-recipient-policy` green;
`validate-kubenuc` runs and decrypts `cluster-vars.sops.yaml` through Flux with the two-key secret;
`validate-k8s-vms` runs for the `k3s-prod-test` vars. Merge when green.

Do not rely on GitHub's log masking for these secrets: the workflows currently expand the secret into the
job's shell text (a follow-up, see "What this does not do"). The jobs run only for same-repository PRs on
the self-hosted e2e runners, which is the existing trust boundary.

## Step 4: phase B, remove the old recipient

Start from an up-to-date `main` after phase A merged.

```sh
git switch main && git pull --ff-only && git switch -c chore/sops-rekey-test-clusters-phase-b
OLD_PUB=$(age-keygen -y "$K/kubenuc-test-old.txt")
NEW_PUB=$(age-keygen -y "$K/kubenuc-test-new.txt")

# 4a. Rules: old,new -> new only. (The retired list is NOT touched here, see step 6.)
python3 - "$OLD_PUB" "$NEW_PUB" 2 <<'EOF'
import sys
old, new, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
s = open('.sops.yaml').read()
assert s.count('age: ' + old + ',' + new) == n, "unexpected number of old,new rules"
open('.sops.yaml', 'w').write(s.replace('age: ' + old + ',' + new, 'age: ' + new))
EOF

# 4b. Files: drop the old recipient and make a NEW DATA KEY. `grep -l` keeps only files that still have the
#     old key, so a retry does not fail on files already done. The NEW key unwraps here.
scripts/sops-rekey-verify.sh list 'clusters/kubenuc-test/*.sops.yaml' \
  | xargs -0 grep -l --null "$OLD_PUB" \
  | SOPS_AGE_KEY_FILE="$K/kubenuc-test-new.txt" xargs -0 -I{} sops rotate -i --rm-age "$OLD_PUB" {}
```

Prove it: the **old** key must now fail on every file, the new one must pass, the data key must be new:

```sh
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
scripts/sops-rekey-verify.sh decrypt fail "$K/kubenuc-test-old.txt" 'clusters/kubenuc-test/*.sops.yaml'
scripts/sops-rekey-verify.sh decrypt ok   "$K/kubenuc-test-new.txt" 'clusters/kubenuc-test/*.sops.yaml'
scripts/sops-rekey-verify.sh rotated origin/main 'clusters/kubenuc-test/*.sops.yaml'
git diff HEAD | grep -cE 'AGE-SECRET-KEY' || true                        # must print 0
```

Repeat for `k3s-prod-test` (rule count `1`), then commit with `-s`, push and open the PR. CI still has both
keys, so it decrypts with the new one. Merge when green.

## Step 5: finalize, CI on the new key only, canary

Before switching, make sure nothing in flight still needs the old key: `gh pr list --state open` (an open PR
branched before phase A has old-only files) and `gh run list --status in_progress`. Rebase or wait for
those, because a re-run of an old workflow run after the switch uses the new-only secret.

```sh
grep -h '^AGE-SECRET-KEY-' "$K/kubenuc-test-new.txt"  | gh secret set SOPS_AGE_KEY_KUBENUC_TEST  --repo dark-vex/infra-cd
grep -h '^AGE-SECRET-KEY-' "$K/k3s-prod-test-new.txt" | gh secret set SOPS_AGE_KEY_K3S_PROD_TEST --repo dark-vex/infra-cd
```

Canary: a throwaway PR from a branch of this repository (forks get no secrets) that makes the e2e jobs run on
the single new key, then closed unmerged with its branch deleted:

```sh
git switch main && git pull --ff-only && git switch -c canary/sops-rekey-test-clusters
# kubenuc-test: deploying forgejo, harbor and nextcloud makes Flux decrypt ALL FIVE test-credentials files
for a in forgejo harbor nextcloud; do printf '\n# canary\n' >> clusters/kubenuc-test/apps/$a/deploy.yaml; done
# k3s-prod-test: any change under apps/<app>/ runs the e2e, and its baseline always decrypts cluster-vars.sops.yaml
printf '\n# canary\n' >> clusters/k3s-prod-test/apps/node-exporter/deploy.yaml
git add -A clusters && git commit -s -m "canary: sops re-key test clusters (do not merge)" && git push -u origin HEAD
```

Both `validate-kubenuc` and `validate-k8s-vms` must be green. Then close the PR and delete the branch.

## Step 6: retire the old keys, clean up, record

### 6a. Retire (a tiny PR, the same day as the canary, with no other SOPS change in parallel)

Append the old public keys to `.sops-retired-recipients`; from then on the guardrail refuses them anywhere.
Derive the keys again from the retained old key files in this very block (shell variables from earlier steps
are gone or belong to the other area). The asserts stop the step before anything is written if a key is
empty, unknown, still in a rule, or already retired: an empty key would append a comment-only line that CI
accepts while nothing is retired.

```sh
git switch main && git pull --ff-only && git switch -c chore/sops-rekey-test-clusters-retire
python3 - "$K" <<'EOF'
import datetime, re, subprocess, sys
K = sys.argv[1]
rules = open('.sops.yaml').read()
retired = open('.sops-retired-recipients').read()
lines = []
for area in ('kubenuc-test', 'k3s-prod-test'):
    pub = subprocess.run(['age-keygen', '-y', f'{K}/{area}-old.txt'], capture_output=True, text=True, check=True).stdout.strip()
    assert re.fullmatch(r'age1[a-z0-9]{58}', pub), f'{area}: not a public key'
    assert pub not in rules, f'{area}: the old key is still in .sops.yaml, phase B is not done'
    assert pub not in retired, f'{area}: already retired'
    lines.append(f'{pub}  # {area}, retired {datetime.date.today().isoformat()}\n')
open('.sops-retired-recipients', 'a').write(''.join(lines))   # written only after every check passed
print('retired', len(lines), 'keys')
EOF
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
```

Commit with `-s`, push, open the PR. CI runs the guardrail with `--base-ref` and sees that the list only grew.

### 6b. Clean up and record

1. Delete the old key files: `rm -P "$K/kubenuc-test-old.txt" "$K/k3s-prod-test-old.txt"`. Keep the new files
   until the 1Password items are verified, then `rm -P` them too.
2. In the old `SOPS Keys` note, mark the two area entries `RETIRED` (do not delete the note until every area
   of CODE-139 is done).
3. Comment on CODE-139: the area, the **masked** retired key (`age1abcd...wxyz`), the date, the PR numbers, the
   green runs, and that `decrypt fail` for the old key and `rotated` passed. No key material, no hostnames.

## Rollback

| Where it went wrong | What to do |
|---|---|
| Phase A PR fails CI | Close it. The secret holds both keys, which is harmless. Nothing on `main` changed. |
| Phase A merged, something fails | `git revert` the PR. `main` is old-only again and the old key is still in the CI secret. |
| Phase B PR fails CI | Close it. `main` still has old and new recipients. |
| Phase B merged, CI or the canary fails | First put the known-good two-key value back into the CI secret (the same `grep -h ... old new \| gh secret set` as step 3, from the key files), since after step 5 the secret holds only the new key. Then diagnose, or `git revert` phase B (allowed: the retired list was not touched, `main` has old and new again), and redo it. |
| After step 6a (retired) | **Forward-only.** The guardrail now forbids the old key and a shorter retired list on purpose, so a revert cannot be green. Fix forward: put the new key back into the CI secret from its 1Password item. Re-introducing an old key needs a deliberate, owner-approved removal of its line from `.sops-retired-recipients` in a PR that says why. |

Never re-run a whole batch after a partial failure other than with the commands above (they skip finished
files); a recipient added twice leaves a malformed wrapper (`sops rotate --rm-age` was seen to panic on it, or to leave the duplicate behind), and the guardrail now rejects it.

## What this does not do

- It does not make old git history safe: the old ciphertext stays decryptable with the old key. Values that
  are credentials must be rotated at the source (CODE-137, 138, 140); hostnames and addresses are accepted
  as exposed topology.
- The guardrail is structural. It cannot prove that a file decrypts or that a data key was rotated: the
  `decrypt` and `rotated` checks above are that proof, run by the owner.
- Follow-up: `validate-kubenuc.yml` and `validate-k8s-vms.yml` expand `${{ secrets.SOPS_AGE_KEY_* }}` inside the
  shell text of the step and pass it to `kubectl create secret --from-literal`. Passing it through `env:` and
  `--from-file=age.agekey=/dev/stdin` would keep the key out of the generated script and the process arguments.

## For the next areas

Production clusters have no e2e canary: the proof there is Flux `Ready` and the kustomize-controller decrypt
events after the owner adds the new key to the in-cluster `sops-age` secret. Write that step and its rollback
before doing them. Also:
- the Zabbix rule is a folded `age: >-` with two keys (owner and AWX): the step 2a/4a text replace must be
  adapted to it, and AWX holds a single key (`zabbix_awx_update_secrets=true` in the bootstrap role);
- after replacing Connect credentials restart the Connect and operator pods (no Reloader);
- the `aws` and `backblaze` stacks share one key today: split them in the same change.

The same steps apply with these differences: Terraform stacks decrypt through the `carlpett/sops` provider
with `SOPS_AGE_KEY_<STACK>` (move those secrets into the `terraform-prod` environment while doing it; the plan
needs the reviewer's approval); production clusters need the new key in the in-cluster `sops-age` secret (owner,
in addition to the old one) before phase A merges, and the Connect credentials files are **replaced** by a new
Connect server rather than re-encrypted (CODE-136); Ansible files are decrypted from the owner's key file
(`SOPS_AGE_KEY_FILE`) and, for the Zabbix files, by AWX. `list` never returns the symlinked aliases: re-key their
targets.
