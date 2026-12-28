# ansible/pve-hardening

Hardens SSH on the three Proxmox VE nodes (`rabbit-01-psp`, `gozzi-pve`, `hpelvisor`) and configures `fail2ban` rate-limiting for `sshd` and `pvedaemon` (port `8006`) on `rabbit-01-psp` (CODE-154).

No private IPs, FQDNs, or 1Password item UUIDs are committed in this directory. Pass `-e ansible_host=<addr>` with an explicit `--limit <host>`, or create encrypted `host_vars/<host>.sops.yaml` files before running.

## What It Configures

| Host | SSH password-disable drop-in | `fail2ban` (`sshd` + `pvedaemon:8006`) |
|---|---|---|
| `rabbit-01-psp` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | **Enabled** |
| `gozzi-pve` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | Disabled |
| `hpelvisor` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | Disabled |

- **SSH (`tasks/ssh.yml`)**:
  - Fails closed if `passwd -S root` is not `P` (unless `-e pve_hardening_allow_locked_root=true` is passed explicitly) so web/physical console fallback exists.
  - Fails closed if `/root/.ssh` or `/root/.ssh/authorized_keys` is missing, hard-linked, an untrusted symlink (only a regular file or Proxmox VE's standard symlink to `/etc/pve/priv/authorized_keys` is allowed), or contains no valid non-comment public key.
  - Ensures `/etc/ssh/sshd_config.d` exists (`0755`) and `Include /etc/ssh/sshd_config.d/*.conf` is present in `/etc/ssh/sshd_config` (inserted at `BOF`).
  - Writes `/etc/ssh/sshd_config.d/10-no-passwords.conf` (`0644`, `root:root`, `backup: true`) with:
    - `PermitRootLogin prohibit-password`
    - `PasswordAuthentication no`
    - `KbdInteractiveAuthentication no`
  - Runs `sshd -t` and verifies effective settings (`PermitRootLogin`, `PasswordAuthentication`, `KbdInteractiveAuthentication`, `PubkeyAuthentication yes`, and `AuthenticationMethods` if set) via `sshd -T` **before** flushing **`Reload sshd`** (strictly `state: reloaded`, never `restarted`), rolling back modified SSH files automatically on validation failure.
- **`fail2ban` (`tasks/fail2ban.yml`, when `pve_hardening_fail2ban_enabled: true`)**:
  - Installs `fail2ban` and `python3-systemd` with `policy_rc_d: 101` so package postinst does not start with stock defaults before managed configs are deployed.
  - Deploys `/etc/fail2ban/filter.d/proxmox.conf` (anchored via `common.conf` `_daemon = pvedaemon` and `<ADDR>`) matching `pvedaemon` authentication failures.
  - Deploys `/etc/fail2ban/jail.d/10-pve-hardening.conf` for `sshd` (port `ssh`, `backend = systemd`) and `proxmox` (port `8006`, `backend = systemd`, `journalmatch = _SYSTEMD_UNIT=pvedaemon.service`, `maxretry = 5`, `findtime = 10m`, `bantime = 1h`, with `ignoreip` scoped to those two jails rather than `[DEFAULT]`, defaulting to loopback, RFC1918, and `100.64.0.0/10`).
  - Validates with `fail2ban-client -t` before enabling/starting/reloading.

> **Check-mode note:** During `--check`, templates are not written to disk, so `sshd -t` and `fail2ban-client -t` validate the **existing** on-disk configuration (and `sshd -T` runs only on apply). Both `playbook.yml` and `bootstrap.yml` enforce single-host rollout (`--limit <host>`) unless `-e pve_hardening_allow_multi_host=true` is passed.

## Pre-Rollout Checklist

1. **Confirm `root@pam` 2FA on `gozzi-pve` and `hpelvisor`** (TOTP or WebAuthn enabled and tested in the Proxmox UI).
2. **Confirm console fallback on all 3 nodes**: verify you can log in as `root` with a password on the physical/IPMI/Proxmox web console (the playbook checks `passwd -S root == P`).
3. **Confirm key-based SSH login works** for both `root` and `ansible` (if using the non-root user bootstrapped by `bootstrap.yml`).
4. **If `ansible` does not exist yet on a node**, run `bootstrap.yml` first (root SSH, leaves root password and `sshd_config` untouched):
   ```bash
   cd ansible/pve-hardening
   export OP_CONNECT_HOST="..."
   export OP_CONNECT_TOKEN="..."
   ansible-playbook -i inventory.yml bootstrap.yml --limit <host> \
     -e ansible_host=<addr> \
     -e '{"pve_hardening_ssh_key_items":["<item-1>","<item-2>"]}' \
     --check --diff
   ansible-playbook -i inventory.yml bootstrap.yml --limit <host> \
     -e ansible_host=<addr> \
     -e '{"pve_hardening_ssh_key_items":["<item-1>","<item-2>"]}'
   ```

## Two-Session Safe Rollout Procedure

Always run **one node at a time** with **two terminals open**:

- **Session A (safety net)**: open an SSH session as `root` (or keep IPMI/Proxmox console open) and do **not** close it until Session C succeeds.
- **Session B (apply)**: run check mode first, review the diff, then apply:

```bash
cd ansible/pve-hardening

# 1. gozzi-pve (SSH drop-in only)
ansible-playbook -i inventory.yml playbook.yml --limit gozzi-pve -e ansible_host=<gozzi-pve-addr> --check --diff
ansible-playbook -i inventory.yml playbook.yml --limit gozzi-pve -e ansible_host=<gozzi-pve-addr>

# 2. hpelvisor (SSH drop-in only)
ansible-playbook -i inventory.yml playbook.yml --limit hpelvisor -e ansible_host=<hpelvisor-addr> --check --diff
ansible-playbook -i inventory.yml playbook.yml --limit hpelvisor -e ansible_host=<hpelvisor-addr>

# 3. rabbit-01-psp (SSH drop-in + fail2ban for sshd and pvedaemon:8006)
ansible-playbook -i inventory.yml playbook.yml --limit rabbit-01-psp -e ansible_host=<rabbit-addr> --check --diff
ansible-playbook -i inventory.yml playbook.yml --limit rabbit-01-psp -e ansible_host=<rabbit-addr>
```

- **Session C (verify before closing Session A)**:
  1. Open a **new** SSH session with your key (`ssh ansible@<addr>` and `ssh root@<addr>`).
  2. Confirm password auth is rejected: `ssh -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive root@<addr>`.
  3. On `rabbit-01-psp`, confirm both jails are active: `sudo fail2ban-client status sshd` and `sudo fail2ban-client status proxmox`.
  4. Only then close Session A.

## Rollback (From Session A or Console)

```bash
# If 10-no-passwords.conf was newly created:
rm -f /etc/ssh/sshd_config.d/10-no-passwords.conf
# If /etc/ssh/sshd_config or an existing 10-no-passwords.conf was modified,
# restore the timestamped backup created by Ansible (backup: true):
ls -la /etc/ssh/sshd_config.* /etc/ssh/sshd_config.d/10-no-passwords.conf.*
sshd -t && systemctl reload ssh

# On rabbit-01-psp, remove only the managed fail2ban drop-ins if reverting
# (restore timestamped backups or disable fail2ban only if it was not active before):
rm -f /etc/fail2ban/jail.d/10-pve-hardening.conf /etc/fail2ban/filter.d/proxmox.conf
fail2ban-client -t && systemctl reload fail2ban
```

## Validation

```bash
ansible-playbook --syntax-check playbook.yml bootstrap.yml
ansible-lint --offline .
molecule test
```
