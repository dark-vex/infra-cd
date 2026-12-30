# SeaweedFS LXC deployment

> **Not deployed.** The two LXCs were decommissioned and the inventory has no hosts. The role
> starts every service on all interfaces with **no authentication**: add authentication or a
> host firewall allowlist before deploying it again.

This playbook installs SeaweedFS on the two Proxmox LXC containers created by Terraform:

- `seaweedfs-rabbit` on `rabbit-01-psp`
- `seaweedfs-hpelvisor` on `hpelvisor`

The SeaweedFS master is pinned explicitly via `seaweedfs_is_master: true` on
`seaweedfs-rabbit` in `inventory.yml` (never via `groups['seaweedfs'] | first`,
because AWX sorts imported inventories alphabetically). Both nodes run data services:

- `seaweedfs-master` on port `9333` plus gRPC port `19333` on `seaweedfs-rabbit`
- `seaweedfs-volume` on port `8080`
- `seaweedfs-filer` on port `8888`
- `seaweedfs-admin` on port `23646` on master hosts

The default replication is `100`, which means SeaweedFS keeps one additional replica in a different data center. The inventory therefore labels the two LXCs as different data centers:

- `bgy` for `seaweedfs-rabbit`
- `lug` for `seaweedfs-hpelvisor`

## Usage

Update `host_vars/*.sops.yaml` with the DHCP addresses assigned to the LXCs (SOPS-encrypted; set `SOPS_AGE_KEY_FILE` when running outside `ansible-agent`), then run:

```bash
ansible-playbook -i inventory.yml playbook.yml
```

The playbook connects as the `ansible` user (`seaweedfs_ansible_user`) and uses
`become`. On a new LXC that user does not exist yet; create it once, as root,
with the bootstrap play, which connects as root on its own (a 1Password Connect session is required, see
`ansible/CLAUDE.md`):

```bash
ansible-playbook -i inventory.yml bootstrap.yml --check --diff --limit <host>
ansible-playbook -i inventory.yml bootstrap.yml --limit <host>
```

It creates the user, authorizes exactly the two managed public keys (read from
1Password) and adds a validated passwordless sudoers drop-in.

`playbook.yml` then installs `/etc/ssh/sshd_config.d/00-seaweedfs-hardening.conf`
to disable root and password logins (`PermitRootLogin no`,
`PasswordAuthentication no`, `KbdInteractiveAuthentication no`). It is prefixed
`00-` so it takes precedence over later drop-ins (such as `50-cloud-init.conf`)
under OpenSSH first-match-wins ordering. SSH hardening intentionally lives in
`playbook.yml` rather than Terraform or `bootstrap.yml` so fresh LXCs can still
be bootstrapped as `root` before being locked down.

Before touching SSH configuration, `tasks/ssh-hardening.yml` runs a fail-closed
anti-lockout guard (`tasks/ssh-verify-user.yml`) verifying:

- `ansible_user`, `ansible_ssh_user`, and `seaweedfs_ansible_user` are not `root`; on SSH connections a non-empty user must be set and match either `seaweedfs_ansible_user` or `awx-ansible`
- the active non-root user (and `seaweedfs_ansible_user`, if distinct and present) exists with a non-zero UID
- its home directory, `.ssh` directory, and `authorized_keys` satisfy OpenSSH `StrictModes` (valid types, non-empty key file, owned by the user or `root`, not group/world-writable)
- `/usr/bin/ssh-keygen -lf` parses at least one valid SSH public key
- `sudo -k -n true` succeeds as that user (after clearing any cached sudo ticket)

After writing the drop-in, it validates the full merged configuration with
`sshd -t` and checks effective `sshd -T -C` settings for both `user=root`
(`permitrootlogin no`, `passwordauthentication no`, `kbdinteractiveauthentication no`,
falling back to `challengeresponseauthentication no` only when
`kbdinteractiveauthentication` is absent) and the active non-root user
(`pubkeyauthentication yes`, `passwordauthentication no`,
`kbdinteractiveauthentication no`). It requires an active `ssh.service`,
`sshd.service`, or `ssh.socket` unit outside check mode, reloading the running
service after validation succeeds (`ssh.socket` spawns fresh instances per
connection). On validation failure it restores the previous drop-in (or removes
the new one), re-runs `sshd -t`, and does not reload the daemon. If daemon
reload itself fails, it rolls back the drop-in, re-runs `sshd -t`, and reports
that the running daemon state is uncertain.

### Rollout & Break-Glass

- **Fresh LXC ordering:** always run `bootstrap.yml` first (as `root`), then run
  `playbook.yml` (as `ansible`). Running `playbook.yml` against an unbootstrapped
  host fails closed at the anti-lockout guard.
- **One host at a time:** `playbook.yml` sets `serial: 1` so multi-host runs
  process one LXC at a time. AWX templates enforce `ask_limit: true` (prompting
  for a limit; note operators currently have Execute). Roll out with
  `--limit <host>` one LXC at a time:
  1. Keep an existing `ansible` SSH session open on the target host.
  2. Run `--check --diff --limit <host>`, review the diff, then apply with `--limit <host>`.
  3. Open a *second* fresh `ansible` SSH login (and confirm `root` login is
     refused) before closing the first session or moving to the next host.
- **Break-glass recovery:** if SSH access is lost, use the Proxmox web console
  or run `pct exec <vmid> -- bash` on the hypervisor to inspect or revert
  `/etc/ssh/sshd_config.d/00-seaweedfs-hardening.conf` and reload `ssh`.

Override the SeaweedFS version when needed. The archive is verified against
`seaweedfs_download_checksum`, so override both together:

```bash
ansible-playbook -i inventory.yml playbook.yml \
  -e seaweedfs_version=4.23 -e seaweedfs_download_checksum=sha256:<digest>
```

### Download checksum

Upstream publishes only `.md5` files, so the pinned value is the sha256 digest
GitHub exposes for each release asset. A version bump needs a matching checksum
bump in `group_vars/seaweedfs.yml`:

```bash
gh api repos/seaweedfs/seaweedfs/releases/tags/<version> \
  --jq '.assets[] | select(.name == "linux_amd64.tar.gz") | .digest'
```

Renovate does this bump itself: a `postUpgradeTasks` rule runs
`.github/scripts/update_seaweedfs_checksum.sh`, which downloads the new asset and
rewrites the checksum line (trust on first use, since upstream signs nothing).
Run the script manually from the repo root to do the same by hand.

The `seaweedfs-checksum` workflow compares the pinned value with that digest on
every PR touching the file, so a Renovate version bump that forgets the checksum
fails the PR check instead of a deploy. Molecule sets the checksum to an empty
string because its stub tarball has no real digest.

SeaweedFS requires an odd number of masters. To run a three-master quorum, set
an odd-sized list of inventory master hosts and/or add external master peers:

```bash
ansible-playbook -i inventory.yml playbook.yml \
  -e '{"seaweedfs_master_hosts":["seaweedfs-rabbit","seaweedfs-hpelvisor"],"seaweedfs_external_master_peers":["<quorum-master-ip-or-dns>:9333"]}'
```

## Notes

Two master nodes are not supported by SeaweedFS. Keep the default single-master
topology, or add a third small master and include it via
`seaweedfs_external_master_peers` or as another inventory host.

All volume and filer nodes must be able to reach every configured master on the
HTTP port `9333` and the master gRPC port `19333`. Cross-site replication will
not work if routing or firewall policy blocks those ports between sites.

The Admin UI is a separate `weed admin` process, not the classic Master UI.
Open it at `http://<master-ip>:23646` after the playbook converges. It also
uses gRPC on port `33646` for worker connections.

## Testing

Molecule covers the role with two Debian 12 systemd containers, a master and a
worker. From `docker/agents`:

```bash
docker compose exec -w /workspace/ansible/seaweedfs ansible-agent molecule test
```

The `weed` binary is stubbed with a fake tarball built in `prepare.yml`, and
`openssh-server` plus `openssh-client` are installed with `ssh` started in
`prepare.yml`. The test proves unit rendering, the master versus non-master
handling (including removal of stale master and admin units), the topology and
OS asserts, the `ansible` user bootstrap (using valid throwaway `ssh-ed25519`
test public keys), SSH hardening (anti-lockout guards for root/unexpected
connection user, missing user, empty/comment-only/malformed `authorized_keys`
via `ssh-keygen -lf`, unsafe `StrictModes` permissions, and missing sudo;
`00-seaweedfs-hardening.conf` drop-in content; `sshd -t`; effective
`sshd -T -C` checks for `root` and `ansible`; live localhost `ssh` enforcement
refusing root and password auth while allowing `ansible` key login; task-level
check-mode safety; validation rollback restoring distinct previous content and
removing new drop-ins), and idempotence. It does not prove a full fresh-host
`--check` run (because `main.yml` requires the bootstrapped user and tarball),
the real GitHub download, or a working cluster.
