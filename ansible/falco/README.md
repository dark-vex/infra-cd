# Falco Host-Level Role (CODE-180)

Installs and manages [Falco](https://falco.org/) (`>= 0.45.0`) on Debian 12 and 13 bare-metal/VM hosts using the `modern_ebpf` engine, JSON syslog output, `watch_config_files: false`, webserver disabled and bound to loopback by default, and `falcoctl-artifact-follow.service` masked by default.

## Prerequisites

- Debian 12 (bookworm) or 13 (trixie) bare-metal or VM host (never LXC/container)
- Kernel `>= 5.8` with BTF (`/sys/kernel/btf/vmlinux`) and systemd PID 1
- SSH access via `awx-ansible` (onboarded with `ansible/awx-guest-access`)
- Encrypted `host_vars/<alias>.sops.yaml` under the AWX ops SOPS rule (`#2880` covers `ansible/falco/host_vars/*.sops.yaml`; ensure the checkout used to create `host_vars` includes `#2880`; no 1Password Connect item required)

## What It Does

1. **Play 1 (controller-only guard):** enforces `falco_max_nodes_per_run: 1`, rejects overrides of `falco_allow_container_for_molecule_only` / `falco_manage_service`, and refuses missing/empty/alias-fallback `ansible_host` or missing/empty `falco_expected_hostname` before connecting.
2. **Play 2 host preflight:** verifies Debian 12/13, Linux/systemd, live short hostname match, non-container host, kernel `>= 5.8`, BTF, and basic variable bounds.
3. **APT repository:** installs `ca-certificates` and `python3-debian`, fetches the vendor ASCII key to `/usr/share/keyrings/falco-archive-keyring.asc` via `get_url`, removes the legacy `.list` file, and configures `falcosecurity.sources` with `deb822_repository`.
4. **Package install:** sets `FALCO_FRONTEND=noninteractive` and `FALCO_DRIVER_CHOICE=none` when installing/upgrading so Falco's `postinst` stops/disables all `falco-*` units and does not autostart on its package-default plaintext `0.0.0.0:8765` webserver (`falco` 0.45.2's `postinst` calls `systemctl` directly and ignores `/usr/sbin/policy-rc.d`). Installs `state: present` by default (`falco_upgrade: true` switches to `latest`) and checks the installed version is `>= 0.45.0`.
5. **Config & rules:** masks `falcoctl-artifact-follow.service` (since `falco-modern-bpf.service` declares `Wants=falcoctl-artifact-follow.service`), deploys `files/falco_rules.local.yaml`, then templates `/etc/falco/falco.yaml` (`backup: true`, `validate: /usr/bin/falco -c %s --dry-run -o engine.kind=nodriver`). The legacy `outputs:` block was dropped; `--dry-run` rejects YAML/enum/rules errors but only warns on unknown keys. Rules changes are validated with the same dry-run before restart.
6. **Service:** splits enable and start so a running-but-disabled unit still restarts on config/rules changes, flushes handlers, waits 10s (below `RestartSec=15s`), and retries `systemctl is-active falco-modern-bpf`. When `falco_falcoctl_enabled: true`, starts `falcoctl-artifact-follow.service` after Falco is running. Failure fails the run with no automatic rollback.

## Encrypted `host_vars` Keys

AWX cannot pass `-e`, so per-host settings live in `host_vars/<alias>.sops.yaml` (replace placeholder `falco-node-01` in `inventory.yml` with opaque real alias(es)):

| Key | Required | Purpose |
|---|---|---|
| `ansible_host` | Yes | Real target IP/address |
| `falco_expected_hostname` | Yes | Expected live short hostname |
| `ansible_port` | No | SSH port (omit only if TCP/22) |
| `falco_upgrade` | No | Set `true` to upgrade `falco` to `latest` (default `false`) |

Other tunables live in `group_vars/falco.yml` (`falco_log_level`, `falco_priority`, `falco_falcoctl_enabled`, `falco_webserver_*`, `falco_apt_key_checksum`, etc.) and may be overridden per host in encrypted `host_vars`.

## Running via AWX (Admin-Only, One Host per Run)

```bash
scripts/awx-run.py launch falco-check --limit <alias>
scripts/awx-run.py launch falco-apply --limit <alias> --check-job <check-job-id> --confirm-apply
```

**Check-mode note:** `Update apt cache` runs with `check_mode: false` (matching `pve-monitoring`) so check runs refresh stale package indexes; no durable config or package state is written. Package preview is deferred while repo/prereqs are pending, and config/service preview requires an installed package.

## GPG Key Caveat (Unpinned HTTPS)

The vendor signing key is downloaded over unpinned HTTPS (trust-on-first-use) with `ansible.builtin.get_url` (`falco_apt_key_checksum` defaults to empty; `get_url` issues a conditional GET for an existing unpinned file and can replace it without `force`). Set `falco_apt_key_checksum: "sha256:<digest>"` in `group_vars/falco.yml` or `host_vars/<alias>.sops.yaml` to pin the content.

## Recovery Runbook

If a change leaves Falco failing or misconfigured (no automatic rollback is performed). Note that a failure after `postinst` and before re-enablement **can** leave Falco stopped and disabled until a successful run (a download failure happens before `postinst` and changes nothing).

1. Locate timestamped backups created by Ansible (`backup: true`; unchanged files may have no new backup):
   ```bash
   ls -lt /etc/falco/falco.yaml.* /etc/falco/falco_rules.local.yaml.*
   ```
2. Select a known-good backup for **each changed file** (`falco.yaml` and `falco_rules.local.yaml`, preserving `root:root` `0644`). **Warning:** on first deployment the only backup of `falco.yaml` may be the vendor default (plaintext webserver on `0.0.0.0:8765`) — re-deploy the hardened template instead. Check effective webserver settings (including `/etc/falco/config.d` drop-ins):
   ```bash
   cp -a /etc/falco/falco.yaml.<timestamp>~ /etc/falco/falco.yaml
   cp -a /etc/falco/falco_rules.local.yaml.<timestamp>~ /etc/falco/falco_rules.local.yaml
   grep -rnE 'webserver|listen_address|enabled' /etc/falco/falco.yaml /etc/falco/config.d/
   ```
3. Validate, enable, and restart (required because `watch_config_files` is `false`: `enable --now` does not restart an already-active process, while `restart` also starts an inactive unit):
   ```bash
   /usr/bin/falco -c /etc/falco/falco.yaml --dry-run -o engine.kind=nodriver \
     && systemctl enable falco-modern-bpf \
     && systemctl restart falco-modern-bpf
   systemctl is-enabled falco-modern-bpf
   systemctl is-active falco-modern-bpf
   journalctl -u falco-modern-bpf -n 50 --no-pager
   ```

## Testing & Limitations

Molecule (`molecule/default/`) runs against `geerlingguy/docker-debian12-ansible:latest` (privileged systemd container) with `check`, `converge`, `idempotence`, and `verify`.

**Known limits / what Molecule/Docker cannot prove:**
- Real Falco `postinst` autostart suppression on bare-metal/VM Debian 12 or Debian 13 (or Debian 13 runtime behavior in general)
- Fresh-host reboot behavior and `modern_ebpf` probe attachment on real production kernels
- Molecule does not run `playbook.yml` itself (Play 1 → Play 2 wiring is only syntax-checked)
- An already-enabled `falco-kmod` or `falco-custom` unit makes enabling `falco-modern-bpf` fail (fail-closed)
- A failure after `postinst` and before re-enablement can leave Falco stopped and disabled until a successful run (a download failure happens before `postinst` and changes nothing)
- Live AWX check/apply launches and SOPS decryption

## Out of Scope

- Event shipping to Graylog/Grafana
- Fresh-host reboot rehearsal
- Automatic crash recovery
- Rolling back packages
