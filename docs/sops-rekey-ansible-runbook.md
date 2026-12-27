# SOPS age re-key runbook: Ansible (CODE-139)

The companion of `docs/sops-rekey-runbook.md` (read it first: the idea, the hygiene rules, phase A and
phase B, why `sops rotate` and not `updatekeys`, the rollback logic) and of
`docs/sops-rekey-terraform-runbook.md`. This one covers the SOPS files under `ansible/` and only what is
different for them. Everything that touches a private key is done by the owner on the owner's machine.

## What is different for Ansible

1. **Nothing in CI decrypts these files.** No workflow and no Molecule scenario loads them (Molecule uses
   stand-ins). The proof of a re-key is local (`scripts/sops-rekey-verify.sh`) plus, for the Zabbix files, a
   run in AWX. The guardrail (`sops-recipient-policy`) still checks the recipients of every PR.
2. **Two areas, one per creation rule** of `.sops.yaml` (first match wins; the narrow rule is above the shared one):

   | Area | Rule | Files | Recipients now | Recipients at the end |
   |---|---|---|---|---|
   | `ansible-conn` | `ansible/.*\.sops\.(yaml\|yml\|json)$` | 3 | the owner key `O` | the new owner key `N` |
   | `ansible-zabbix` | the folded `age: >-` rule for the Zabbix files | 6 | `O` and the AWX key `W` | `N` and the new AWX key `V` |
   | `ansible-ops` | the per-role rule for the `host_vars` the AWX ops templates read (CODE-170; ten roles, listed in the rule) | 20 | `O` and the AWX ops key `P` | `N` and `P` |

   The 3 `ansible-conn` and the 20 `ansible-ops` files are connection data (`ansible_host`, users, service maps,
   an endpoint, one email list); the ops ones are the files an AWX ops template must decrypt, so the AWX ops key `P`
   is a recipient there (`P` is never rotated by this runbook: it is a "kept" key of the area). The 6 Zabbix files hold
   real secrets (the Zabbix Super Admin API token and the TLS-PSK master) and server addresses.
3. **Four keys, two of them new.** `O` and `W` are the old ones; `N` is ONE new owner key for both areas;
   `V` is the new AWX key. One new owner key, not one per family: every consumer on the workstation, and the
   `ansible-agent` container, hold all the owner keys in one combined key file anyway, so a split gives no
   boundary; the only real boundary is AWX, and it has its own key.
4. **AWX holds exactly one key.** The credential type `infra-cd-sops` injects it as `SOPS_AGE_KEY`, and the
   bootstrap role refuses anything but a single complete key. So AWX can never hold `W` and `V` at once: the
   FILES carry both recipients while AWX switches from `W` to `V` (step 5), then phase B removes `W`.
5. **Symlink aliases are never re-keyed in place.** `awx-guest-access` -> the Zabbix `group_vars/all`;
   `graylog-alerting` and `llm-spam-milter` (two) -> files of the connection area. `sops-rekey-area.py` skips
   symlinks and re-keys their targets; the consumers keep working as long as they hold a key of the target.

## Who reads what, and with which key

| Family (under `ansible/`) | Run from | Key it needs |
|---|---|---|
| `k3s-embedded-registry`, `seaweedfs`, `teleport-client`, `teleport-server`, `pve-host-netmon`, `netbird-peer`, `haproxy`, `graylog`, `graylog-cert-renewal`, `iredmail` (the email list), `awx-zabbix-bootstrap` (`localhost` host_vars) | workstation or the `ansible-agent` container | owner key (`O`, then `N`) |
| `graylog-alerting`, `llm-spam-milter` (symlinks to `graylog*`) | workstation / container | owner key |
| `zabbix-agent`, `zabbix-hosts` | AWX job templates `zabbix-hosts-*`, `zabbix-agent-*`, `zabbix-agent-*-all` | AWX key (`W`, then `V`) |
| `awx-guest-access` (symlink to the Zabbix `group_vars/all`) | AWX template `awx-guest-access-*` and the workstation / container | AWX key in AWX, owner key elsewhere |
| `awx-zabbix-bootstrap` itself | workstation | owner key (for its `localhost` host_vars) and the AWX key's value (1Password) |

## Decisions the owner already made, and ones still open

- **Made (2026-12-13):** the Zabbix TLS-PSK master and the Super Admin API token are NOT rotated for now. The six
  files are re-keyed like the others and their values stay. Be clear about what that means: a re-key makes
  the files unreadable to the old keys *from now on*, it does not un-expose the old ciphertext in git history,
  so anyone holding `O` or `W` can still read the API token and, since every host's PSK is derived as
  `sha256(master ":" name)`, every host PSK. The re-key is the prerequisite of rotating them, not a substitute.
- **Open, D1:** one new owner key `N` for both areas (this runbook) or one per area. It is cheap to split
  later (re-key again).
- **Settled, D2:** the new keys, `N` and `V`, live in NEW 1Password items in the owner's Private vault, which no
  Connect token can read. The bootstrap normally reads the AWX key through Connect (`op read`), which that vault
  forbids, so `V` is given to it with an extra-vars file (step 5): no change under `ansible/` is needed to switch.
- **Open, D3 (optional, cheap):** while `zabbix_server.sops.yaml` is open for the re-key, also replace the Super
  Admin API token (create a new one in Zabbix, put it in that file, delete the old one). It protects against
  the old token, not against the PSK master.

## Prerequisites

Those of the first runbook, plus: `ansible-playbook` with the `awx.awx` collection and the 1Password CLI `op`
for step 5, access to the AWX controller as an admin, `OP_CONNECT_HOST` and `OP_CONNECT_TOKEN` valid in your
shell (the bootstrap reads other secrets through Connect: if CODE-136 changed the Connect tokens, use the new
ones), and `K=~/.sops-rekey` with mode 700 (`umask 077; export K=~/.sops-rekey; mkdir -p "$K"; chmod 700 "$K"`).

## Step 0: a clean worktree, and the old keys

**Work from a clean worktree off `origin/main`, not from your everyday checkout.** `git pull` can be blocked
there by local changes (for example a modified `.claude/settings.json`), and the area script refuses any stray
change in the tree anyway. Never `git pull` in the main checkout; if you must update it, `git merge --ff-only
origin/main`.
```sh
git fetch origin main
git worktree add -b chore/sops-rekey-ansible-phase-a .claude/worktrees/sops-rekey-ansible origin/main
cd .claude/worktrees/sops-rekey-ansible
```
The later phases reuse this worktree: `git fetch origin main && git switch -c <branch> origin/main`.

The four key files are `$K/ansible-old.txt` (`O`), `$K/awx-old.txt` (`W`), `$K/ansible-new.txt` (`N`) and
`$K/awx-new.txt` (`V`). `python3 scripts/sops-rekey-area.py list` prints which key files each area uses.

The old keys are `.agekey` **files attached** to the 1Password note `SOPS Keys` (two comment lines and one key
line each), not fields. List the attachment names (names only), read each into a file and keep only the key line:
```sh
export K=~/.sops-rekey; umask 077; mkdir -p "$K"; chmod 700 "$K"
op item get "<SOPS Keys item>" --vault "<vault>" --format json \
  | python3 -c 'import json,sys; [print(f.get("name")) for f in json.load(sys.stdin).get("files", [])]'
op read --out-file "$K/ansible-old.agekey" "op://<vault>/<SOPS Keys item>/<owner key attachment name>"
op read --out-file "$K/awx-old.agekey"     "op://<vault>/<SOPS Keys item>/age-awx-zabbix.agekey"
for s in ansible awx; do
  grep '^AGE-SECRET-KEY-' "$K/$s-old.agekey" > "$K/$s-old.txt"; rm -P "$K/$s-old.agekey"
  test "$(grep -c '^AGE-SECRET-KEY-' "$K/$s-old.txt")" -eq 1 && echo "$s-old ok"
done
```
An item title with parentheses breaks an `op read` reference: use the item's ID in the reference instead. Never let
`op` print a key: `--out-file` writes it to the file with the mode your `umask` gives. The area script checks that
each old key really is a recipient of the area's files and stops otherwise.

## Step 1: the new keys

```sh
age-keygen -pq=false -o "$K/ansible-new.txt"          # N
age-keygen -pq=false -o "$K/awx-new.txt"              # V
```
Store each private key in a **new** 1Password item in your Private vault (for example the titles `SOPS age key
ansible 2026-12` and `SOPS age key awx-zabbix 2026-12`: no parentheses), never in the old `SOPS Keys` note.
Attach the key file to a secure note (in the app, or with `op item create`). Mind two 1Password behaviours: a `[file]`
assignment whose label contains a dot creates a *section* named before the dot and a *field* named after it, which
changes the reference path, so prefer a dot-free label; and the reference you can rely on is the one the app shows
(`Copy secret reference`). **Prove the copy before you rely on it** (this prints no key):
```sh
op read --out-file "$K/verify.tmp" "<the secret reference of the attachment>"
test "$(grep '^AGE-SECRET-KEY-' "$K/verify.tmp" | age-keygen -y)" = "$(age-keygen -y "$K/ansible-new.txt")" && echo "1Password copy of N matches"
rm -P "$K/verify.tmp"
```
Do the same for `V` (`awx-new.txt`).

## Step 2: phase A, add the new recipients (three areas, one PR, three clean commits)

`sops-rekey-area.py` requires a clean working tree (or changes only in `.sops.yaml` and the selected area), so
commit each area on the branch before running the next (`ansible-conn`, `ansible-ops`, `ansible-zabbix`) — all the commits go into the same phase A PR. `ansible-ops` also needs the AWX ops key `P` as `$K/awx-ops.txt` (generated with `age-keygen -pq=false`); it is never rotated here, only kept:
```sh
# in the clean worktree of step 0, on the branch chore/sops-rekey-ansible-phase-a
python3 scripts/sops-rekey-area.py a ansible-conn      # K must be exported
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): add new owner recipient to ansible-conn (CODE-139, phase A)"
python3 scripts/sops-rekey-area.py a ansible-ops
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): add new owner recipient to ansible-ops (CODE-139, phase A)"
python3 scripts/sops-rekey-area.py a ansible-zabbix
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): add new recipients to ansible-zabbix (CODE-139, phase A)"
```
`sops-rekey-area.py` is **fail-closed and resumable**. Before it changes anything it checks that you are on a
branch (not `main`, not detached) that contains `origin/main`, that nothing is modified or untracked except
`.sops.yaml` and the selected area's SOPS files, that the key files each hold one key, and that the rule and EVERY file of
the area are in the expected recipient state (a file with a third recipient is refused, not carried along). It
maps files to areas by the **first matching rule**, skips symlinks, edits the rule with the layout kept
(`sops-rekey-rules.py set`), adds the new recipients to each file as ONE comma-separated flag (`sops` 3.13.3
silently drops all but the last of a repeated `--add-age`), skips files already done, and ends with a proof:
the guardrail, which of the four keys opens which file (old and new must all open them in phase A), that the
data keys changed, and that no private key is in the diff or an untracked file. Each run must end with
`OK: phase a of <area> is done and proven`.

## Step 3: the key files that the workstation and the container read

During the overlap they must hold the old and the new owner key:
```sh
grep -h '^AGE-SECRET-KEY-' "$K/ansible-old.txt" "$K/ansible-new.txt" > "$K/ansible-keys.txt"
export SOPS_AGE_KEY_FILE="$K/ansible-keys.txt"
```
- **The container.** `docker/agents/docker-compose.yml` bind-mounts ONE file (`${SOPS_AGE_KEY_FILE}`, read only).
  A single-file bind mount follows the inode: if you replace the file with `mv` or an editor's atomic save, the
  container keeps the OLD content. Write the key file in place (as above, `>` keeps the inode) and then
  `docker compose -f docker/agents/docker-compose.yml up -d --force-recreate ansible-agent`, in a shell where
  `SOPS_AGE_KEY_FILE` is exported (otherwise compose mounts `/dev/null` and the container silently has no key).
  Check what the container sees by COUNT only:
  `docker compose -f docker/agents/docker-compose.yml exec ansible-agent sh -c 'grep -c "^AGE-SECRET-KEY-" "$SOPS_AGE_KEY_FILE"'`
  must print `2`.
- The same combined file serves the aliases consumed from the workstation (`awx-guest-access` reads the Zabbix
  `group_vars/all`).

## Step 4: open and merge the phase A PR

Commit with `git commit -s`, push, open the PR. The checks that must be green are `sops-recipient-policy`,
`gitleaks` and `GitGuardian`; nothing else decrypts these files. Do **not** touch `ansible/` files other than the
SOPS ones: a change to a role needs its Molecule scenario. Merge when green.

## Step 5: switch AWX from `W` to `V` (Zabbix only)

The files on `main` now carry `W` and `V`. AWX still holds `W`; nothing breaks until you switch, and it
keeps working after.

**Before you start.** `zabbix_awx_update_secrets=true` rewrites three credentials (below), so check that the two
other sources are right and nothing else is changing them: the 1Password items of the NetBox token and of the
guest SSH key are the ones AWX should have, and CODE-138 is not rotating the NetBox token at this moment. **Drain
AWX:** pause the schedules of the `zabbix-*` and `awx-guest-access-*` templates, wait until no such job is
running, and do not launch any until step 5.4 is done. A job that is already running keeps the key it started with,
and a launch that happens during the switch may start with either: the credential switch is not atomic with the
jobs that are queued.

1. **Make sure AWX runs the phase A files.** The project `infra-cd` syncs from `main` on launch with a 60 s cache,
   so do not rely on it: in AWX, sync the project and check that its revision is the merge commit of the phase A PR.
   No Zabbix job may be running (a running job keeps the key it started with, but do not mix).
2. **The new key as an extra-vars file, never on a command line** (D2). The bootstrap reads the key through a play
   variable; an extra var overrides it, so `op read` and Connect are not used for this key. Validate that
   `$K/awx-new.txt` holds **exactly one** private key and set `umask 077` **before** creating the file, so a
   malformed or loose-permission secret file is never written:
   ```sh
   (
     umask 077
     test "$(grep -c '^AGE-SECRET-KEY-' "$K/awx-new.txt")" -eq 1 || { echo "awx-new.txt must hold exactly one key" >&2; exit 1; }
     tmp="$K/awx-extra-vars.yml.tmp"
     trap 'rm -f "$tmp"' EXIT
     { printf 'zabbix_awx_sops_age_key: '; grep -h '^AGE-SECRET-KEY-' "$K/awx-new.txt"; } > "$tmp"
     chmod 600 "$tmp"
     test "$(wc -l < "$tmp" | tr -d ' ')" -eq 1 \
       && test "$(grep -c '^zabbix_awx_sops_age_key: AGE-SECRET-KEY-[A-Z0-9]\{59\}$' "$tmp")" -eq 1 \
       || { echo "malformed extra-vars file; nothing written" >&2; exit 1; }
     mv -f "$tmp" "$K/awx-extra-vars.yml"
     echo "extra-vars file: verified (one key, mode 600)"
   )
   ```
   Never edit `$K/awx-extra-vars.yml` by hand: with a YAML syntax error on a later line, ansible-core can print the
   offending line, which is the key, to stderr.
3. **Run the bootstrap** from the workstation (no `-v`: the credential task has `no_log`, keep it that way):
   ```sh
   cd ansible/awx-zabbix-bootstrap
   ansible-playbook playbook.yml -e @"$K/awx-extra-vars.yml" -e zabbix_awx_update_secrets=true
   cd -
   ```
   `zabbix_awx_update_secrets=true` rewrites **three** AWX credentials, not one: the age key (`infra-cd-sops`), the
   NetBox token (`infra-cd-netbox`) and the guest SSH key, the last two from their current 1Password items
   through Connect. Run it when nothing else is rotating those (CODE-138 rotates the NetBox token), and with
   `OP_CONNECT_*` and `SOPS_AGE_KEY_FILE` (for `host_vars/localhost.sops.yaml`) set.
4. **Verify with CHECK runs, not apply runs, and cover all three rewritten credentials.** AWX never prints a
   credential, so the proof is that jobs that use each one run: launch `zabbix-hosts-check` and
   `zabbix-agent-check` (host limit required: two or three hosts that span both sites and the active-checks tag),
   then `awx-guest-access-check`, and force a sync of the `netbox` inventory source of both inventories
   (`zabbix-hosts` and `zabbix-agent`; it refreshes on launch with a 300 s cache, so force it). That covers the
   age key (every job), the NetBox token (the inventory source) and the guest SSH key (`zabbix-agent-*` and
   `awx-guest-access-*`). `awx-guest-access-check` also needs a host limit. A job that cannot decrypt the group
   variables fails as soon as it loads them, before any host is changed, but the PSK master is loaded lazily:
   the task `Load the TLS-PSK master from its own SOPS file` runs only for a host the Zabbix agent role owns and is
   skipped for a host that already runs an agent of its own. So include **at least one role-managed host** in the
   limit and look in the job output for that task showing `ok`. Resume the schedules only after all of them pass.
5. **Rollback before phase B:** repeat step 3 with `W` in the extra-vars file (it still opens every file; this needs
   only `$K/awx-old.txt`, not the 1Password attachment). After phase B the way back is closed on purpose: fix
   forward with `V`.
6. **Mandatory gate before step 6: close the `W` restore footgun now.** The playbook's default
   `zabbix_awx_op_sops_ref` still points at the OLD attachment `W`, so any `zabbix_awx_update_secrets=true` run
   without the extra-vars file would silently put `W` back into AWX. **Do not start step 6** until you have done
   at least one of:
   - **Delete the `age-awx-zabbix.agekey` attachment** from the old `SOPS Keys` note right after step 5.4 passes
     (safe because rollback before phase B uses `$K/awx-old.txt`, not the 1Password attachment; deleting it turns a
     rerun without `-e @...` into a loud `op read` failure), **or**
   - **Merge the fail-closed bootstrap PR now** (step 7's change replacing the `op read` default of
     `zabbix_awx_sops_age_key` with a required extra var, verified with `ansible-lint`).

## Step 6: phase B, remove the old recipients (three areas, one PR, three clean commits)

Only after the step 5.6 gate is complete. As in step 2, commit each area before running the next:
```sh
git fetch origin main && git switch -c chore/sops-rekey-ansible-phase-b origin/main   # the clean worktree of step 0
python3 scripts/sops-rekey-area.py b ansible-conn
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): remove old owner recipient from ansible-conn (CODE-139, phase B)"
python3 scripts/sops-rekey-area.py b ansible-ops
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): remove old owner recipient from ansible-ops (CODE-139, phase B)"
python3 scripts/sops-rekey-area.py b ansible-zabbix
git diff --name-only -z -- .sops.yaml ansible/ | xargs -0 git add --
git commit -s -m "chore(sops): remove old recipients from ansible-zabbix (CODE-139, phase B)"
```
It needs phase A in the base, replaces every data key (a file that lost its old recipients without a
rotation, for instance after a stray `sops updatekeys`, is rotated again; a changed MAC is not trusted), and
proves that **neither old key opens any file** and the new keys do. Commit with `-s`, push, open the PR, merge when
green. Then:
```sh
grep -h '^AGE-SECRET-KEY-' "$K/ansible-new.txt" > "$K/ansible-keys.txt"      # in place, then recreate the container
docker compose -f docker/agents/docker-compose.yml up -d --force-recreate ansible-agent
docker compose -f docker/agents/docker-compose.yml exec ansible-agent sh -c 'grep -c "^AGE-SECRET-KEY-" "$SOPS_AGE_KEY_FILE"'   # must print 1
```
`SOPS_AGE_KEY_FILE` must be exported in that shell and must be the file your environment normally exports and the
container mounts: if that is not `$K/ansible-keys.txt`, rewrite THAT file in place instead (a throwaway file in
`$K` changes nothing for your usual runs). Then repeat the step 5.4 check runs once more (the files are now
new-only).

## Step 7: retire the old keys (the last PR), then clean up

Only after step 6 is proven. Both old keys, once (`O` is shared by the two areas, so it is retired once). The
retirement step is **fail-closed and atomic**: run the guardrail first, preflight every old key against `.sops.yaml`,
`.sops-retired-recipients`, and **every tracked SOPS file**, write atomically, then run the post-write guardrail
inside the same script and **restore the original `.sops-retired-recipients` on any guardrail failure** (so nothing
unverified is left written):
```sh
git fetch origin main && git switch -c chore/sops-rekey-ansible-retire origin/main   # the clean worktree of step 0
python3 .github/scripts/check-sops-recipients.py --base-ref origin/main
STEMS=(ansible awx)
python3 - "$K" "${STEMS[@]}" <<'EOF'
import datetime, os, re, subprocess, sys, tempfile
K, stems = sys.argv[1], sys.argv[2:]
with open('.sops.yaml', encoding='utf-8') as fh:
    rules = fh.read()
with open('.sops-retired-recipients', encoding='utf-8') as fh:
    retired = fh.read()
mode = os.stat('.sops-retired-recipients').st_mode & 0o7777
def atomic_write(content):
    tmp = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir='.', prefix='.retired-', delete=False)
    try:
        tmp.write(content)
        tmp.close()
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, '.sops-retired-recipients')
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)
sops_re = re.compile(r'\.sops\.(yaml|yml|json)$')
tracked = []
for rec in subprocess.run(['git', 'ls-files', '-s', '-z'], capture_output=True, text=True, check=True).stdout.split('\0'):
    if not rec:
        continue
    meta, _, path = rec.partition('\t')
    if meta.split()[0] in ('100644', '100755') and sops_re.search(path) and path != '.sops.yaml':
        tracked.append(path)
lines = []
for stem in stems:
    pub = subprocess.run(['age-keygen', '-y', f'{K}/{stem}-old.txt'], capture_output=True, text=True, check=True).stdout.strip()
    if not re.fullmatch(r'age1[a-z0-9]{58}', pub):
        sys.exit(f'{stem}: not a public key')
    if pub in rules:
        sys.exit(f'{stem}: the old key is still in .sops.yaml, phase B is not done')
    if pub in retired:
        sys.exit(f'{stem}: already retired')
    still_in = [p for p in tracked if pub in open(p, encoding='utf-8').read()]
    if still_in:
        sys.exit(f'{stem}: the old key still appears in SOPS file(s): {", ".join(still_in)}')
    lines.append(f'{pub}  # ansible {stem}, retired {datetime.date.today().isoformat()}\n')
prefix = '\n' if retired and not retired.endswith('\n') else ''
atomic_write(retired + prefix + ''.join(lines))
guard = subprocess.run([sys.executable, '.github/scripts/check-sops-recipients.py', '--base-ref', 'origin/main'], capture_output=True, text=True)
if guard.returncode != 0:
    atomic_write(retired)
    sys.exit('post-write guardrail failed; restored .sops-retired-recipients:\n' + (guard.stdout + guard.stderr).strip())
print(guard.stdout.strip())
print('retired', len(lines), 'keys')
EOF
```
Commit with `-s`, push, open the PR, merge.

**Then clear the retired keys from every place `sops` reads on your machines.** `sops` also reads its own default
key file even when `SOPS_AGE_KEY_FILE` is set, so a retired key left there keeps decrypting silently and a
re-added recipient would go unnoticed. Check by COUNT, never by printing:
```sh
for f in "$HOME/.config/sops/age/keys.txt" "$HOME/Library/Application Support/sops/age/keys.txt" "$K/ansible-keys.txt"; do
  [ -f "$f" ] && echo "$f: $(grep -c '^AGE-SECRET-KEY-' "$f") key(s)"
done
env | grep -c '^SOPS_AGE_KEY=' || true       # a key in the environment, and in your shell profile
```
Each must hold only the new key (or none). Remove `O` and `W` from them, rebuild `$K/ansible-keys.txt` in place with
`N` only, recreate the container as in step 6, and check the container's count (`1`). Do the same on any other
machine that runs these playbooks.

In the **same sitting** (if you deleted the old attachment in step 5.6 rather than merging the bootstrap change early),
a separate PR updates what now lies:
`ansible/CLAUDE.md` (the "Key" and "AWX age key" paragraphs and the "one keypair for all of ansible/**" claim),
the header comments of `ansible/awx-zabbix-bootstrap/playbook.yml`, and the comment in
`docker/agents/docker-compose.yml`. In the bootstrap playbook, do **not** repoint the default
`zabbix_awx_op_sops_ref` at the new key: that key sits in a vault Connect cannot read (D2). Replace the `op read`
default of `zabbix_awx_sops_age_key` with a **required** extra var (an assertion whose message points to the
extra-vars file of step 5), so that a later `zabbix_awx_update_secrets=true` run without it fails loudly instead
of putting the retired key `W` back. That PR changes files under `ansible/`: run `ansible-lint`, and Molecule
for any role you touch (the bootstrap has no scenario).
Then `rm -P` the old key files (`ansible-old.txt`, `awx-old.txt`), the extra-vars file and, once the new
keys are verified in their 1Password items, the new key files; mark the entries `RETIRED` in the old note; comment
on CODE-139 (areas, **masked** retired keys, PR numbers, the AWX check runs, `decrypt fail` for both old keys).
Open a follow-up ticket for the source-side rotation of the Zabbix API token and the PSK master (a re-key does
not revoke them), so the accepted risk has an owner and a date.

## Rollback

| Where it went wrong | What to do |
|---|---|
| Phase A PR fails | Close it. Nothing on `main` changed. |
| Phase A merged, a workstation or container run cannot decrypt | The files still carry `O`: rebuild `ansible-keys.txt` with both keys, recreate the container (the inode trap), or `git revert` the PR. |
| AWX check run fails after step 5.3 | Repeat step 5.3 with `W` (allowed until phase B). Find the cause (project revision, key file content), redo. |
| Phase B PR fails, or a check run fails after it | `git revert` it (allowed: nothing is retired). Put `W` back into AWX (step 5.3) if AWX already runs on `V` and a file needs both, then redo phase B. |
| After step 7 | **Forward-only.** The guardrail refuses the old keys and a shorter retired list on purpose, so a revert cannot be green. Restore `V` into AWX and `N` into the key file from their 1Password items. |

## What this does not do

- It does not make old git history safe: the old ciphertext stays decryptable with `O` and `W`. Any secret
  held in old ciphertext stays exposed to anyone holding `O`/`W` until rotated at the source (the Zabbix API
  token and TLS-PSK master were rotated at the source on 2026-12-27 under `CODE-158` via PRs #2885 and #2886).
  Hostnames and addresses in the connection files are accepted as exposed topology.
- No CI proves a decrypt; the owner's local checks and the AWX check runs are the proof.
- It does not rotate the Connect tokens or the other AWX credentials' values (CODE-136, CODE-138).
