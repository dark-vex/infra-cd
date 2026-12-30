# AWX Hardening Runbook (CODE-171 & CODE-179)

Operational runbook for AWX controller-side enforcement (`CODE-171`) and supply-chain, SSH, and credential hardening (`CODE-179`). No hostnames, internal IP addresses, tokens, or vault/item identifiers are recorded here.

---

## Controller-Side Enforcement Overview (CODE-171)

- **Launch-time revision race eliminated (residual cross-workflow caveat):** the `infra-cd` project is configured with `scm_update_on_launch: false`, so check and apply no longer auto-advance the project when each job starts. Project sync runs explicitly as Node 1 of every `<base>-workflow` Workflow Job Template. **Residual limitation:** in AWX 24.6.1, a *separate concurrent* workflow run or manual project sync during the 1800s approval window can still advance the shared `infra-cd` project revision before `<base>-apply` starts (`allow_simultaneous: false` only serializes runs of the same workflow). Avoid triggering overlapping workflows or manual syncs while an approval is pending, or pin an immutable commit SHA when running sensitive changes.
- **4-node check-before-apply workflows:**
  `Project Sync (infra-cd)` → `on_success` → `<base>-check` → `on_success` → `Approval Node` (`timeout: 1800`) → `on_success` → `<base>-apply`.
- **RBAC split:**
  - Operator teams (`Monitoring operators`, `Infrastructure operators`) receive `Execute` on non-admin-only `*-check` and `*-workflow` templates only.
  - Direct `Execute` on **all** `*-apply` templates and all admin-only templates (`zabbix-agent-*-all`, `awx-guest-access-*`, `k3s-embedded-registry-*`, `teleport-server-*`, `pve-host-netmon-*`, `pve-monitoring-*`, `iredapd-*`) is revoked and verified via `/api/v2/roles/<id>/(teams|users)/` and single-page fail-closed `/api/v2/job_templates/<id>/access_list/?page_size=200`.
  - **Approval Node approvers:** AWX organization/workflow admins only (or an explicit `approval` role granted to a separate approvers team). Operator teams explicitly have `approval` revoked on all workflows and cannot self-approve their own applies.
  - **Break-glass direct apply:** `scripts/awx-run.py launch <base>-apply --check-job <id> --confirm-apply` remains for AWX administrators and emergency recovery only; operators are refused by AWX itself once bootstrap runs.
- **Strict team membership reconciliation:** `tasks/reconcile_team_members.yml` queries `/api/v2/teams/<id>/users/?page_size=200` (failing closed if paginated or malformed), adds listed users, revokes any unlisted member, and asserts exact final membership. **Always pass your declared `zabbix_awx_operator_users` / `awx_ops_operator_users` list in extra vars when running bootstrap**, or existing members will be removed.
- **Check-mode job output RBAC:** check-mode job stdout and diffs hold infrastructure topology (hostnames, internal addresses, service settings) even when secret-bearing tasks set `no_log: true` and `diff: false`. Only AWX organization auditors, organization/workflow admins, and operator teams with `Execute` on a given template can read its job output; keep `*_auditor_users` empty unless explicitly required.
- **`ALLOW_JINJA_IN_EXTRA_VARS`:** enforced as `"never"` via `/api/v2/settings/jobs/` so Jinja templates inside survey answers or launch-time `extra_vars` are never evaluated.

---

## 1. Reinstalled-Host SSH Host-Key Update Procedure

When `awx_enforce_host_key_checking: true` is enabled, AWX mounts the SOPS-encrypted `known_hosts` file via the `infra-cd-known-hosts` credential (`AWX_ENFORCE_HOST_KEY_CHECKING=true` + `AWX_KNOWN_HOSTS_FILE`), and `awx-ee/awx-ssh-wrapper` enforces `StrictHostKeyChecking=yes` with `GlobalKnownHostsFile=/dev/null`.

1. **Confirm the reinstall was legitimate** (hypervisor/cloud console or ticket) before updating any key — never accept a changed key blindly.
2. **Collect the new host key out-of-band** (from the hypervisor/console directly via `cat /etc/ssh/ssh_host_ed25519_key.pub`, or verify its SHA-256 fingerprint via `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` before running `ssh-keyscan`).
3. **Update the SOPS-encrypted `known_hosts` file** (kept outside plaintext git):
   - Remove the stale line(s) for the target address/host (`ssh-keygen -R <target-addr> -f <temp-file>`).
   - Append the verified new entry (hashed `-H` entries are preferred, or plain `<addr> ssh-ed25519 <pubkey>` inside the SOPS-encrypted file).
   - Re-encrypt with SOPS (confirming only intended owner/AWX recipients are listed).
4. **Account for `awx_target_address` overrides:** when a host is reached via `awx_target_address` (which sets `-o HostName=<override-ip>`), OpenSSH checks `known_hosts` against **`<override-ip>`** (unless `HostKeyAlias` is configured). Ensure the SOPS `known_hosts` file includes the verified host key for the override address as well as the normal `ansible_host` address (and port syntax `[<addr>]:<port>` for non-22 SSH ports).
5. **Push the updated credential to AWX** (run from `ansible/awx-zabbix-bootstrap/` with a mode-`0600` extra-vars file containing `awx_enforce_host_key_checking: true` and the updated `awx_known_hosts_content`):
   ```bash
   ansible-playbook playbook.yml -e @<extra-vars.yml> -e zabbix_awx_update_secrets=true
   ansible-playbook ops-playbook.yml -e @<ops-extra-vars.yml> -e awx_ops_update_secrets=true
   ```
6. **Verify** by running `<host-role>-check` (or `<host-role>-workflow`) against the reinstalled host and confirming SSH succeeds with strict checking enabled.

---

## 2. Safe Overlapping Two-Key Rotation for `awx-ansible`

`ansible/awx-guest-access` installs **one** SSH public key in `~awx-ansible/.ssh/authorized_keys`, so rotating in place with AWX locks AWX out of the first host. Perform rotation from a **workstation** using a temporary overlapping window:

1. **Generate the new Ed25519 key pair** offline/on the workstation (`ssh-keygen -t ed25519 -a 100 -C "awx-ansible-<YYYY-MM>" -f /tmp/awx_new`). Store the new private key in a new 1Password item (or stage it in Notes) and record the new public key. Never commit either half.
2. **Pre-stage the new public key alongside the old key** on every target host (from a workstation with break-glass/personal SSH access, never from AWX):
   - Append the new public key line (with the same `from="<cidrs>"` restriction) to `~awx-ansible/.ssh/authorized_keys` while keeping the old line intact.
   - Verify permissions remain `0700` on `.ssh` and `0600` on `authorized_keys`.
3. **Canary login with the new private key** to confirm it succeeds from an allowed egress address (and is refused from an unallowed address if testable).
4. **Cut over 1Password + AWX:**
   - Replace the private key (in Notes, `notesPlain`) and `public_key` text field in the 1Password `awx_guest_ssh` item with the new key pair.
   - Re-run `ansible/awx-zabbix-bootstrap/playbook.yml` with `-e zabbix_awx_update_secrets=true` to update the `awx-guest-ssh` Machine credential (and update the template-level public key on `awx-guest-access-*`).
5. **Verify AWX works with the new key** by running a harmless `-check` job against one host at each site.
6. **Remove the old public key:** once every managed host passes a `-check` job from AWX, run `ansible/awx-guest-access/playbook.yml` from the workstation with `--limit <host>` (one host at a time, checking `--check --diff` first) to replace `authorized_keys` with the new single key and re-apply `from=`.
7. **Shred temporary local key files** (`rm -P` / `shred -u /tmp/awx_new /tmp/awx_new.pub`) and confirm the old key is rejected.

---

## 3. Per-Site `from=` Restriction Policy & Keys vs Short-Lived Certificates

### Per-Site `from=` Policy
- **Never use `awx_access_allow_any_source=true`** on production guests, hypervisors, or mail hosts.
- Always restrict `awx_access_from` to canonical IP addresses or CIDRs with zero host bits (never `/0`).
- **Site-masqueraded LAN/DMZ guests:** restrict to the site routing peer's masquerade egress IP(s) seen by `sshd` (verify in `journalctl -u ssh` / `/var/log/auth.log`).
- **Internet-reachable hosts (e.g. bare-metal hypervisors):** restrict to the exact `/32` public egress address of the AWX site. Re-check if the ISP reassigns a dynamic address.
- **Avoid widening via batch AWX runs:** `awx-guest-access-*` applies one `awx_access_from` list to every host in the run. Do not batch hosts from different sites with narrower policies into the same launch.

### Per-Site Keys vs Short-Lived SSH Certificates (Evaluation)

| Approach | Blast Radius | Operational Overhead | Recommendation |
|---|---|---|---|
| **Single shared `awx-ansible` key + narrow `from=`** (current) | High if key leaks alongside AWX egress network access | Low (one Machine credential) | Acceptable interim baseline with `from=` and `known_hosts` pinning |
| **Per-site `awx-ansible` keys + narrow `from=`** | Medium (compromise contained to one site's hosts) | Moderate (one Machine credential + `awx-guest-access` var per site) | **Recommended near-term step** for internet-facing / high-sensitivity hosts (hypervisors, mail policy nodes) |
| **Short-lived SSH certificates (e.g. OpenSSH CA / Teleport / Vault)** | Lowest (minutes/hours TTL, instant revocation by ceasing signing, built-in principal & source constraints) | Higher (requires CA infrastructure, AWX signing/cert injection flow, `TrustedUserCAKeys` rollout + break-glass static key fallback) | **Recommended long-term target** once Teleport or a dedicated signing helper is integrated with AWX |

---

## 4. Least-Privilege Zabbix API User & Role Permission Matrix

### Exact API Methods Called by `ansible/zabbix-hosts` & `ansible/zabbix-agent`

Audited from `tasks/`, `files/`, and the `community.zabbix` modules (`zabbix_host_info`, `zabbix_host`, `zabbix_group`) across both roles (excluding `molecule/` test fixtures):

| Method | Called By | Needed for Routine AWX Sync (`zabbix-hosts-*`)? | Privilege Level |
|---|---|---|---|
| `apiinfo.version` | `zabbix-hosts/tasks/main.yml` | Yes (when renames enabled) | Unauthenticated |
| `user.login` / `user.logout` | `rename`, `proxy*`, `reconcile_*.py` | Only if password auth fallback is used | User (avoid; use Bearer API token) |
| `hostgroup.get` | `zabbix_group` module, `reconcile_router_ha.py` | Yes | Admin (scoped to managed host groups) |
| `hostgroup.create` | `zabbix_group` module (new site groups only) | **No** (pre-provision groups separately) | **Super Admin** (Zabbix 7.0 restricts `hostgroup.create` to Super Admin) |
| `template.get` | `zabbix_host` module, `reconcile_service_checks.py` | Yes | Admin (read on linked templates) |
| `host.get` | `zabbix_host_info`, `rename`, `proxy*`, `tls`, `reconcile_*.py` | Yes | Admin (read/write on managed host groups) |
| `host.create` | `zabbix_host` module | Yes | Admin |
| `host.update` | `zabbix_host` module, `rename`, `tls_host`, `proxy` | Yes (TLS/rename) | Admin |
| `host.massadd` / `host.massremove` | `reconcile_service_checks.py` | Yes (when `service_checks` configured) | Admin |
| `hostinterface.get` | `zabbix_host_info`, `zabbix_host` modules | Yes | Admin (read on managed host groups) |
| `item.get` / `item.create` / `item.update` | `reconcile_service_checks.py`, `reconcile_router_ha.py` | Yes (when checks/router HA configured) | Admin |
| `httptest.get` / `httptest.create` / `httptest.update` | `reconcile_service_checks.py` | Yes (when web scenarios configured) | Admin |
| `trigger.get` / `trigger.create` / `trigger.update` | `reconcile_service_checks.py`, `reconcile_identity_triggers.py`, `reconcile_router_ha.py` | Yes | Admin |
| `proxy.get` | `proxy_prepare`, `proxy_move_prepare`, `proxy_psk_prepare` | Only when `site_proxies` / `proxy_*` enabled | Admin (read) |
| `proxy.update` | `proxy_psk` | **No** (workstation-only) | Super Admin / Admin |
| `autoregistration.get` / `autoregistration.update` | `autoregistration.yml` (`reconcile_autoregistration.py`) | **No** (split to workstation-only if moving off Super Admin) | **Super Admin** |

### Recommended Role Split (Zabbix 7.0)
1. **`AWX Host Automation` (User type: Admin, API token stored in `zabbix_server.sops.yaml`):**
   - Host groups: Read-write on the NetBox-managed guest groups only (pre-create any new site host groups with the Super Admin account first — Zabbix 7.0 restricts `hostgroup.create` to Super Admin).
   - API access: **Allow list** containing only:
     `apiinfo.version`, `hostgroup.get`, `template.get`, `host.get`, `host.create`, `host.update`, `host.massadd`, `host.massremove`, `hostinterface.get`, `item.get`, `item.create`, `item.update`, `httptest.get`, `httptest.create`, `httptest.update`, `trigger.get`, `trigger.create`, `trigger.update`, `proxy.get`.
   - Explicitly **excluded** (denied by allowlist): `hostgroup.create`, `user.*`, `role.*`, `token.*`, `script.*`, `action.*`, `configuration.*`, `proxy.update`, `autoregistration.update`.
   - Verify with `zabbix-hosts-check` and confirm the "API user can see at least one host" guard passes.
2. **Workstation-only Super Admin token (stored in owner Private vault, never in AWX SOPS):**
   - Used solely for `hostgroup.create` (new site groups), `autoregistration.get` / `autoregistration.update` (`CODE-178`, passing `-e zabbix_hosts_autoregistration_enable=true`), and `proxy.update` (`zabbix_hosts_proxy_psk_enable`).

### Emergency Rotation Procedure (AWX Age Key Leak)

If either AWX age key (`infra-cd-sops` for Zabbix or `infra-cd-sops-ops` for operational roles) is suspected compromised:

1. **Disable / pause affected AWX schedules and revoke the leaked key immediately:**
   - Generate a replacement age keypair offline (`age-keygen -pq=false`).
   - Replace the compromised recipient in `.sops.yaml` **FIRST** (do not re-encrypt secrets to the old recipient!).
   - **Zabbix AWX key:** `scripts/sops-rekey-area.py` handles `ansible-zabbix` (`awx-old` → `awx-new`).
   - **Ops AWX key:** `scripts/sops-rekey-area.py` explicitly *keeps* `awx-ops` (`"keep": ["awx-ops"]`) during normal owner-key rotation — **do not assume it rotates `awx-ops`**. Instead, replace the `awx-ops` public recipient in `.sops.yaml` and re-encrypt every file matching the `ansible-ops` rule using `sops updatekeys -y <file>` followed by `sops rotate -i <file>` (or explicit `--add-age <new-ops-pub> --rm-age <old-ops-pub>`). Confirm the old key fails `env -i HOME=$(mktemp -d) SOPS_AGE_KEY_FILE=<old-key> sops -d <file>` on every affected file.
2. **Rotate every secret encrypted under the compromised key:**
   - **Zabbix AWX key:**
     1. Revoke the Zabbix API token and issue a new one; update `ansible/zabbix-hosts/host_vars/zabbix_server.sops.yaml`.
     2. Rotate the TLS-PSK master (`ansible/zabbix-agent/secrets/tls-psk.sops.yaml`), bump `zabbix_agent_tls_generation` in `ansible/zabbix-agent/vars/tls_derivation.yml`, and roll out every PSK host safely (`agent mixed` → host record `tls_connect=1` → push new key/identity/tag → `agent psk`; never rotate one side alone on a PSK-only host).
     3. Rotate autoregistration PSK from a workstation (with the Super Admin token) via `-e zabbix_hosts_autoregistration_enable=true -e zabbix_hosts_autoregistration_force_rekey=true`.
   - **Ops AWX key:**
     1. Rotate `op-token-awx` in 1Password Connect (`CODE-22`).
     2. Rotate any service credentials stored inside ops `host_vars/*.sops.yaml` files and review git history / access logs for affected hosts.
3. **Update AWX credentials** with the new age key and rotated Connect token:
   ```bash
   ansible-playbook ansible/awx-zabbix-bootstrap/playbook.yml -e @<new-awx-extra-vars.yml> -e zabbix_awx_update_secrets=true
   ansible-playbook ansible/awx-zabbix-bootstrap/ops-playbook.yml -e @<new-ops-extra-vars.yml> -e awx_ops_update_secrets=true
   ```
4. **Verify** affected workflows pass `-check` and confirm the retired key can no longer decrypt any current file (`env -i HOME=$(mktemp -d) SOPS_AGE_KEY_FILE=<old-key> sops -d <file>` must fail).
5. **Follow up:** audit AWX job history, `access_list`, and team memberships; confirm no unauthorized users or jobs ran during the exposure window.

---

## 5. Git-History Policy (Consistent with CODE-166)

- **Do not rewrite git history** on `main` (no `git filter-repo` / force-push history scrubbing of past commits or ciphertexts).
- Rewriting history breaks commit signatures, pull request links, mirrors, and local clones, and cannot retract data already cloned, indexed, or cached by third parties.
- **Treat any credential, key, or SOPS ciphertext ever exposed to an untrusted recipient as permanently compromised:** revoke and rotate the live credential immediately, replace the SOPS recipient in `.sops.yaml`, and re-encrypt current files going forward.

---

## Owner Live-Execution Checklist (Post-Merge)

1. Run `ansible/awx-zabbix-bootstrap/playbook.yml` with your declared `zabbix_awx_operator_users` and `zabbix_awx_allowed_admin_users` (reconciles team membership, disables `scm_update_on_launch`, sets `ALLOW_JINJA_IN_EXTRA_VARS: "never"`, creates Zabbix workflows, revokes direct `*-apply` Execute).
2. Run `ansible/awx-zabbix-bootstrap/ops-playbook.yml` with your declared `awx_ops_operator_users` and `awx_ops_allowed_admin_users` (creates ops workflows, revokes direct `*-apply` Execute, reconciles `Infrastructure operators`).
3. Bump `zabbix_awx_ee_image` to the new GHCR digest built by `.github/workflows/build-awx-ee.yml` and re-run `playbook.yml` so AWX pulls the image with `constraints.txt` and `awx-ssh-wrapper`.
4. Populate the SOPS-encrypted `known_hosts` file (including any `awx_target_address` override IPs and non-22 `[host]:port` entries), then re-run both bootstraps with `awx_enforce_host_key_checking: true` and `awx_known_hosts_content`. **Once enabled, always keep `awx_enforce_host_key_checking: true` in your bootstrap extra-vars file** — omitting it reverts templates to the default `false` and detaches `infra-cd-known-hosts`.
5. Create the scoped `AWX Host Automation` Zabbix Admin user/role and API token per Section 4, separating Super Admin workstation-only operations (`autoregistration.update`, `proxy.update`).
6. *(Done via `#2902`)* `ansible/graylog/playbook.yml` now enforces the Play 1 target guard.
