# ansible/zabbix-proxy

Deploys a **Zabbix 7.0 active proxy** (`zabbix-proxy-sqlite3` + `fping` + `sqlite3`) from the official Zabbix apt repository (GPG key pinned by SHA-256) with **TLS-PSK** authentication (`CODE-167`).

## Architecture

- **Active mode only (`ProxyMode=0`):** The proxy initiates outbound connections to the Zabbix server over `Server=<host>:<port>` (current Zabbix 7.0+ syntax; legacy separate port key is omitted). Passive mode is refused by `tasks/preflight.yml`.
- **SQLite backend with disk buffer:** `ProxyBufferMode=disk` only (`ProxyOfflineBuffer=24` hours; `memory`/`hybrid` are refused because `ProxyMemoryBufferSize` is not managed) stores collected metrics locally in `/var/lib/zabbix/zabbix_proxy.db`. Before starting or repairing, the role checks `SELECT count(*) FROM dbversion;` (not just file size) and stops `zabbix-proxy` before touching an uninitialized file: Debian builds initialize atomically from `/usr/share/zabbix-proxy-sqlite3/schema.sql.gz` and clear stale `-wal`/`-shm`/`-journal` sidecars; official `repo.zabbix.com` builds remove any half-initialized DB and sidecars so Zabbix creates a clean DB on startup. Handlers are flushed (`meta: flush_handlers`) before `state: started` so a fresh install starts once with the final config instead of receiving `SIGTERM` mid-initialization.
- **Secrets isolation:**
  - `ansible_host`, `zabbix_proxy_hostname`, `zabbix_proxy_expected_hostname`, `zabbix_proxy_source_ip`, and `zabbix_proxy_server` live in SOPS-encrypted `host_vars/<host>.sops.yaml` (see `host_vars/zabbix-proxy-lgu.sops.yaml.example`).
  - TLS-PSK `identity` and `key` are fetched from 1Password via Connect in `playbook.yml` only (`community.general.onepassword`), never in `group_vars`, `tasks`, or `templates`, and materialized once into `_zabbix_proxy_psk_*` facts under `no_log: true`.
  - Both `/etc/zabbix/zabbix_proxy.psk` (`0400` `zabbix:zabbix`, written before config render for staged `zabbix_proxy -T -c <tmp>`) and `/etc/zabbix/zabbix_proxy.conf` (`0640` `root:zabbix`, carrying `TLSPSKIdentity`, `Server=`, and `SourceIP=`) run with `no_log: true` and `diff: false` so `--check --diff` and AWX job output never expose them.
- **Safety defaults:** `serial: 1`, `any_errors_fatal: true`, `force_handlers: true`, and a post-install `zabbix_proxy -V` assertion enforcing the `7.0.x` line matching the server.

## Prerequisites

1. **1Password item:** Create `Zabbix_Proxy_LGU_PSK` in vault `k8s_secrets` with fields:
   - `identity`: 1–128 chars from `[0-9A-Za-z_.:-]`
   - `key`: even-length hex string of 32–512 chars (e.g. `openssl rand -hex 32`)
2. **Firewall / ingress allow-list:** Ensure the LGU/BIO site's WAN IPv4 egress address is listed in Traefik's `zabbix-server-allow-list` middleware on the Hostbrr Zabbix VPS so outbound TCP `10051` reaches the Zabbix server. Note: PSK traffic relies on the host-local Traefik TCP passthrough edit documented in `CODE-124` (Track A), not `HostSNI` HTTP routing.
3. **Host access:** Provision the target LXC and onboard `awx-ansible` via `ansible/awx-guest-access` if running through AWX, or ensure root SSH access and `SOPS_AGE_KEY_FILE` / `OP_CONNECT_HOST` / `OP_CONNECT_TOKEN` are set for initial bootstrap.
4. **Zabbix proxy record:** Create the active proxy record (`zabbix-proxy-lgu`, matching `Hostname`) in the Zabbix UI or API with `tls_accept=3` (`mixed`) **before** deploying the proxy.
5. **Agent allowlist (`Server=`):** Before migrating any existing LGU hosts onto this proxy, add the proxy's LAN IPv4 address to `zabbix_agent_server` in `ansible/zabbix-agent/group_vars/sites_ddlns-lgu.sops.yaml` (keeping the existing server/router addresses during transition) and roll out `ansible/zabbix-agent` to those hosts. Otherwise passive LGU agents will reject checks from the proxy.

## Host Monitoring Interaction (`zabbix-hosts` / `zabbix-agent`)

`ansible/zabbix-hosts` creates a **disabled** Zabbix host record for every active NetBox VM/LXC with a primary IPv4 (including this proxy). `ansible/zabbix-agent` intentionally skips any host with a `zabbix-proxy-*` package installed (treats it as foreign). Monitor the proxy itself via internal items (`zabbix[proxy,"zabbix-proxy-lgu",lastaccess]`, `delay`, `queue`) on a server-monitored health host (matching the kubenuc Track A `zabbix-proxy-health` pattern), not via an agent host.

## Rollout Order

Use `mixed` (`tls_accept=3`) around every proxy-side transition so the link stays resilient:

1. **Create the active proxy record** (`zabbix-proxy-lgu`) in Zabbix with `tls_accept=3` (`mixed`).
2. **Deploy the proxy with PSK:** Run this playbook (`--check --diff` first, then apply) so `/etc/zabbix/zabbix_proxy.psk` and `TLSConnect=psk` are active on `zabbix-proxy-lgu`.
3. **Push PSK to the Zabbix proxy record (`ansible/zabbix-hosts`):**
   - Run `zabbix_hosts_proxy_psk_enable=true` with `zabbix_hosts_proxy_psk_mode=mixed` (`tls_accept=3`) using `ZBX_PROXY_PSK_IDENTITY` and `ZBX_PROXY_PSK_KEY` from 1Password.
   - Verify the proxy shows online and `lastaccess` updates in Zabbix.
   - Tighten to `zabbix_hosts_proxy_psk_mode=psk` (`tls_accept=2`).
4. **Update LGU agent `Server=` allowlist:** Add the proxy LAN IP to `ansible/zabbix-agent/group_vars/sites_ddlns-lgu.sops.yaml` and run `ansible/zabbix-agent` on the LGU hosts **before** moving them.
5. **Configure site mapping:** Map the site slug (`ddlns-lgu`) to `zabbix-proxy-lgu` in `zabbix_hosts_site_proxies` (`ansible/zabbix-hosts/group_vars/all.yml`).
6. **Migrate hosts in canary batches:** Move 1–2 non-critical hosts first with `zabbix_hosts_proxy_enable=true`, verify latest data and buffering (restart proxy or simulated WAN cut), then move the rest in small batches (1–5 hosts).

## Usage

```sh
# Check mode first (fresh hosts without the Zabbix repo report preview_only)
ansible-playbook -i inventory.yml playbook.yml --check --diff --limit zabbix-proxy-lgu

# Apply
ansible-playbook -i inventory.yml playbook.yml --limit zabbix-proxy-lgu
```

## Verification

- On the proxy host:
  - `systemctl status zabbix-proxy`
  - `/usr/sbin/zabbix_proxy -T -c /etc/zabbix/zabbix_proxy.conf`
  - `sudo -u zabbix fping 127.0.0.1` (verifies `CAP_NET_RAW`/setuid works inside the unprivileged LXC; run one ICMP check item as well)
  - `stat -c '%a %U:%G %n' /etc/zabbix/zabbix_proxy.psk /var/lib/zabbix /var/log/zabbix /etc/zabbix/zabbix_proxy.conf`
  - `tail -n 50 /var/log/zabbix/zabbix_proxy.log`
- In Zabbix UI / API: confirm `zabbix-proxy-lgu` reports online and encrypted (`tls_accept=2`), and migrated hosts update latest data.

## PSK Rotation

Because `TLSConnect` holds a single value, stage through `mixed` (`ProxyOfflineBuffer=24` hours covers the brief switchover):

1. Set the Zabbix proxy record to `zabbix_hosts_proxy_psk_mode=mixed` (`tls_accept=3`) with the **new** `ZBX_PROXY_PSK_IDENTITY` / `ZBX_PROXY_PSK_KEY` (`zabbix_hosts_proxy_psk_force=true`).
2. Update `Zabbix_Proxy_LGU_PSK` in 1Password and re-run `zabbix-proxy-apply` (or workstation playbook) so the proxy picks up the new identity and key.
3. Confirm `lastaccess` advances, then tighten the record back to `zabbix_hosts_proxy_psk_mode=psk` (`tls_accept=2`).

## Rollback (Workstation-Only)

AWX templates expose no launch extra-vars, so rolling back to unencrypted proxy-to-server transport must be run from a workstation:

1. In `ansible/zabbix-hosts`, set the proxy record to `zabbix_hosts_proxy_psk_mode=mixed` (`tls_accept=3`) and wait for one config-cache sync so the server accepts both PSK and unencrypted.
2. Re-run this playbook with `-e zabbix_proxy_tls_connect=unencrypted` (skips 1Password lookups, renders the config without `TLSPSK*`, validates, and removes `/etc/zabbix/zabbix_proxy.psk`).
3. Tighten the proxy record to `zabbix_hosts_proxy_psk_mode=unencrypted` (`tls_accept=1`).
4. If moving hosts back off the proxy, run `ansible/zabbix-hosts` with `zabbix_hosts_proxy_enable=true` and `zabbix_hosts_proxy_target=server`.

## Testing

```sh
ansible-lint --profile production ansible/zabbix-proxy/
ansible-playbook -i ansible/zabbix-proxy/inventory.yml ansible/zabbix-proxy/playbook.yml --syntax-check
cd ansible/zabbix-proxy && molecule test
```

On Apple Silicon (`arm64`), Zabbix's official 7.0 apt repo has no `arm64` packages, so the **first live Ubuntu 24.04 `amd64` `--check` and apply** are the proof for the official package path:
- `proxy-debian13` uses the Debian 13 distribution Zabbix 7.0 package (`zabbix_proxy_repo_version: ""`) to exercise fresh-host `--check`, `converge`, `idempotence`, `side_effect` (drift repair, unencrypted rollback, PSK rotation, preflight refusals including `memory` buffer mode), and `verify` (`zabbix_proxy -T`, SQLite schema tables > 0, permissions, active service stability, clean log).
- `proxy-ubuntu2404-repo` exercises the official Zabbix 7.0 repo setup (pinned GPG SHA-256, deb822 `zabbix.sources`, apt signature acceptance) and cleanly stops on missing `arm64` package (installs on `amd64`).
