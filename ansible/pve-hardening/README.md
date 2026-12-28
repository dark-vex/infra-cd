# ansible/pve-hardening

Hardens SSH (key-only authentication via drop-in) on the three Proxmox VE nodes (`rabbit-01-psp`, `gozzi-pve`, `hpelvisor`) (CODE-154).

This playbook intentionally does **not** manage `fail2ban`: `rabbit-01-psp` already runs CrowdSec for brute-force protection, while `gozzi-pve` and `hpelvisor` are internal/LAN/tailnet-only and do not need `fail2ban` or CrowdSec.

No private IPs, FQDNs, or 1Password item UUIDs are committed in this directory. Pass `-e ansible_host=<addr>` with an explicit `--limit <host>`, or create encrypted `host_vars/<host>.sops.yaml` files before running.

## What It Configures

| Host | SSH password-disable drop-in | Brute-force protection (out of scope) |
|---|---|---|
| `rabbit-01-psp` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | Already runs CrowdSec |
| `gozzi-pve` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | Internal/LAN/tailnet-only (not needed) |
| `hpelvisor` | Yes (`/etc/ssh/sshd_config.d/10-no-passwords.conf`) | Internal/LAN/tailnet-only (not needed) |

- **SSH (`tasks/ssh.yml`)**:
  - Fails closed if `passwd -S root` is not `P` (unless `-e pve_hardening_allow_locked_root=true` is passed explicitly) so web/physical console fallback exists.
  - Fails closed if `/root/.ssh` or `/root/.ssh/authorized_keys` is missing, hard-linked, an untrusted symlink (only a regular file or Proxmox VE's standard symlink to `/etc/pve/priv/authorized_keys` is allowed), or contains no valid non-comment public key.
  - Ensures `/etc/ssh/sshd_config.d` exists (`0755`) and `Include /etc/ssh/sshd_config.d/*.conf` is present in `/etc/ssh/sshd_config` (inserted at `BOF`).
  - Writes `/etc/ssh/sshd_config.d/10-no-passwords.conf` (`0644`, `root:root`, `backup: true`) with:
    - `PermitRootLogin prohibit-password`
    - `PasswordAuthentication no`
    - `KbdInteractiveAuthentication no`
  - Runs `sshd -t` and verifies effective settings (`PermitRootLogin`, `PasswordAuthentication`, `KbdInteractiveAuthentication`, `PubkeyAuthentication yes`, and `AuthenticationMethods` if set) via `sshd -T` **before** flushing **`Reload sshd`** (strictly `state: reloaded`, never `restarted`), rolling back modified SSH files automatically on validation failure.

> **Check-mode note:** During `--check`, templates are not written to disk, so `sshd -t` validates the **existing** on-disk configuration (and `sshd -T` runs only on apply). Both `playbook.yml` and `bootstrap.yml` enforce single-host rollout (`--limit <host>`) unless `-e pve_hardening_allow_multi_host=true` is passed.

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

# 3. rabbit-01-psp (SSH drop-in only; already runs CrowdSec)
ansible-playbook -i inventory.yml playbook.yml --limit rabbit-01-psp -e ansible_host=<rabbit-addr> --check --diff
ansible-playbook -i inventory.yml playbook.yml --limit rabbit-01-psp -e ansible_host=<rabbit-addr>
```

- **Session C (verify before closing Session A)**:
  1. Open a **new** SSH session with your key (`ssh ansible@<addr>` and `ssh root@<addr>`).
  2. Confirm password auth is rejected: `ssh -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive root@<addr>`.
  3. Only then close Session A.

## Rollback (From Session A or Console)

```bash
# If 10-no-passwords.conf was newly created:
rm -f /etc/ssh/sshd_config.d/10-no-passwords.conf
# If /etc/ssh/sshd_config or an existing 10-no-passwords.conf was modified,
# restore the timestamped backup created by Ansible (backup: true):
ls -la /etc/ssh/sshd_config.* /etc/ssh/sshd_config.d/10-no-passwords.conf.*
sshd -t && systemctl reload ssh
```

## Validation

```bash
ansible-playbook --syntax-check playbook.yml bootstrap.yml
ansible-lint --offline .
molecule test
```
