# ansible/sogo

Deploys **SOGo** (Webmail + CalDAV/CardDAV, Debian 12 `sogo` package — no third-party APT repo) and `memcached` on an **ISPConfig 3** master/web server, connecting to the mail-role node over the local private network with TLS (`imaps://` on 993, `smtp://...?tls=YES` on 587). Note: SOGo does not enforce explicit CA certificate verification on IMAP/SMTP connections unless configured separately.

## Design choices

- **MariaDB-only, no `community.mysql` dependency:** `files/reconcile_sogo_db.py` uses Python stdlib + local `mariadb` CLI (`ADD COLUMN IF NOT EXISTS` is MariaDB-specific) with a short-lived mode-`0600` temp defaults file in `/run` passed via exclusive `--defaults-file=` (so `/root/.my.cnf` can never override credentials). In `--check` mode, the controller's script is streamed over `stdin` with `--check --config-env` so check mode always validates against the version under review.
- **Least-privilege SQL auth & tenant privacy:** Creates a dedicated `sogo` database and user (`ALL PRIVILEGES ON sogo.*` only — zero grants on `dbispconfig.*`). Authentication uses a non-updatable `ALGORITHM=TEMPTABLE SQL SECURITY DEFINER` view (`sogo.sogo_users`) over `dbispconfig.mail_user` joined with active `dbispconfig.mail_domain` rows filtered to `server_id = sogo_ispconfig_mail_server_id`, `postfix = 'y'`, and `disableimap = 'n'`, with `userPasswordAlgorithm = crypt`. Accepted trade-offs: the `sogo` DB user can read crypt password hashes through the view, and `ALL PRIVILEGES ON sogo.*` is broader than strict DML/DDL needs so SOGo can manage schema migrations. **`isAddressBook = NO` is enforced by default** (`sogo_address_book_enabled: false`) so users cannot enumerate mailboxes across other domains/customers on a shared mail server.
- **Apache modules & ISPConfig-safe vhost:** Explicitly installs/starts `memcached` and enables required Apache modules (`proxy`, `proxy_http`, `headers`, `rewrite`, `setenvif`, plus `ssl` when `sogo_ispconfig_ssl == 'y'`). Disables Debian's global `/etc/apache2/conf-enabled/SOGo.conf` so `/SOGo` never leaks to other hosted sites. Reconciles the dedicated vhost (`php=no`, `subdomain=none`, `http_port=80`, `https_port=443`, `pm=ondemand` / `pm_process_idle_timeout=10` / `pm_max_requests=0` on create, scoped `apache_directives` unsetting spoofed `x-webobjects-*` headers and preserving `/.well-known/acme-challenge/`) through ISPConfig's Remote JSON API (`/remote/json.php`). Existing records are only updated when `server_id`, `type=vhost`, `vhost_type=name`, and either the `Managed by ansible/sogo` marker or an explicit `sogo_ispconfig_expected_sys_groupid` (with empty directives) match.
- **ISPConfig API compatibility notes:** Verified live on both ISPConfig **3.3.2** (read-only API shape inspection) and **3.4.0** (full `sogo-staging` rehearsal, Debian 12 + MariaDB `STRICT_TRANS_TABLES`):
  - `sites_web_domain_get` with `primary_id: {"domain": "<fqdn>"}` returns a JSON array of matching records (rejected if it returns a mapping).
  - `remote_api_allowed=no` is the default on fresh ISPConfig 3.4.0 installs; enable it in `/usr/local/ispconfig/security/security_settings.ini` if needed.
  - **Let's Encrypt rollback caveat:** With `ssl=y` and `ssl_letsencrypt=y`, ISPConfig requests the cert asynchronously on the next `server.sh` tick. If issuance fails (e.g. DNS not pointing at web1 yet or rate-limit hit), ISPConfig flips `ssl_letsencrypt` back to `n` and skips `apache_directives` on `:80`, causing drift on subsequent runs. Stage rollout with `sogo_ispconfig_ssl=n`, `sogo_ispconfig_ssl_letsencrypt=n`, `sogo_ispconfig_rewrite_to_https=n` until DNS/ACME are ready, then enable `"y"`. Re-test `sites_web_domain_add` against a scratch domain after future ISPConfig major upgrades.
- **ISPConfig ownership preserved:** `SOGoPasswordChangeEnabled = NO` and `SOGoSieveScriptsEnabled = NO`.
- **Backups:** Daily `/usr/local/sbin/sogo-backup.sh` uses `flock`, exclusive `--defaults-file=/etc/sogo/backup.my.cnf`, runs `sogo-tool backup` (when `sogo_user_profile` has >0 rows) and `mariadb-dump --ignore-table=sogo.sogo_users` independently into atomic `.tmp` files verified with `gzip -t` before rename, logs with `>>` to `/var/log/sogo-backup.log`, and prunes old archives only when all backup steps succeed.

## Secrets & host vars

- Connection details, public hostname, mail host, and domain live in `host_vars/<host>.sops.yaml` (see `host_vars/web1-bio.sops.yaml.example`).
- `db_password`, `ispconfig_api_user`, and `ispconfig_api_password` are fetched from 1Password via Connect in `playbook.yml` only (never in Molecule).
- `sogo_ispconfig_api_validate_certs: false` is enforced by preflight to be allowed only for loopback URLs (`127.0.0.1`, `localhost`, `[::1]`).
- Required collections in the AWX execution environment: `community.general` (1Password lookup) and `community.sops` (`ansible.cfg`).

## Testing

```sh
docker compose -f docker/agents/docker-compose.yml exec -w /workspace/ansible/sogo ansible-agent ansible-lint playbook.yml
docker compose -f docker/agents/docker-compose.yml exec -w /workspace/ansible/sogo ansible-agent molecule test
```

## Rollout

Live runs default to **AWX** via `scripts/awx-run.py` (check job first, then apply with check-job pairing and confirmation — per `ansible/CLAUDE.md`):

```sh
scripts/awx-run.py launch sogo-check
scripts/awx-run.py launch sogo-apply --check-job <check-job-id> --confirm-apply
```

`sogo-check` / `sogo-apply` are single-host templates (`ask_limit: false`, so omit `--limit`) defined in `ansible/awx-zabbix-bootstrap/ops-playbook.yml`. Before production cutover: run `ops-playbook.yml` against AWX, provision the `SOGo_web1_bio` 1Password item and `host_vars/web1-bio.sops.yaml`, and onboard `awx-ansible` onto `web1`. Local `ansible-playbook` is reserved for Molecule testing, linting, syntax checks, staging rehearsals, and documented exceptions in `ansible/CLAUDE.md`.
