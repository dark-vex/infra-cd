# Credential Rotation Checklist (CODE-137, CODE-138, CODE-140)

> **Structured source of truth:** See [`docs/credential-map.yaml`](credential-map.yaml) (validated in CI by `.github/scripts/check-credential-map.py` via `.github/workflows/validate-credential-map.yml`) for the machine-readable credential-to-consumer map covering quota, overlap, refresh method, proof, rollback, and `same_key_as` attestation status.

## Why

HCP Terraform was breached (HCSEC-2026-64). Every Terraform state held in HCP Terraform prior to the migration — including historical versions — stores plaintext values read via `data "onepassword_item"`, `data "external"`, and provider-imported/computed sensitive attributes. Re-keying SOPS (CODE-139) rotated the age keys protecting topology files; rotating these credentials at the source is what actually closes the exposure.

- **CODE-137 (P0):** Cloud and VPS credentials (Cloudflare, Hetzner, OCI x2 tenancies, Backblaze B2, Hostbrr/VirtFusion, AWS).
- **CODE-138 (P0):** Identity, control-plane, and Proxmox credentials (Auth0, Authentik + OAuth2 client secrets, Portainer control plane, NetBox, Grafana Cloud, Proxmox API tokens and host root passwords).
- **CODE-140 (P1):** Portainer stack application secrets (`env_item`s), the shared LXC root password, and Slack incoming webhooks.
- **CODE-136 (separate checklist):** 1Password Connect servers and tokens (`OP_TOKEN` in `terraform-prod` was already rotated and scoped on 2026-12-13; full Connect server replacement is tracked in `docs/sops-rekey-clusters-runbook.md` and CODE-136). Do not redo CODE-136 here.

## Operating Rules

1. **Owner-only execution.** Every credential is rotated by the owner in vendor consoles and 1Password; no assistant handles secret values, calls `op`, or touches live consoles.
2. **One credential at a time.** Complete the proof before revoking the old value, and never revoke an overlapping credential until every listed consumer is verified on the new one.
3. **Keep the old credential valid until the proof passes** wherever the vendor supports overlapping credentials. Where a vendor invalidates immediately (Auth0 M2M secret, Cloudflare "Roll", Harbor "Refresh secret", GitHub "Regenerate"), either create a parallel identity/token or accept a brief planned cutover window.
4. **No secret values anywhere.** Never paste tokens, keys, passwords, vault IDs, item UUIDs, or hostnames into git, PRs, or Jira.
5. **Restart 1Password Connect after every 1Password item edit.** Terraform reads 1Password through the Connect server on `kubenuc`, which caches items (`terraform/CLAUDE.md:26`). After editing an item, run between CI jobs:
   ```sh
   kubectl --context <kubenuc-context> -n 1password rollout restart deployment/onepassword-connect
   kubectl --context <kubenuc-context> -n 1password rollout status deployment/onepassword-connect
   ```
   Coordinate restarts with the CODE-136 Connect replacement so restarts do not collide.
6. **Whole-item exposure rule.** `data "onepassword_item"` writes **every field, section, note, and attachment** of the item into Terraform state — not just the fields referenced in HCL. For every 1Password item below, inspect *all* fields on that item and rotate or remove any extra secret stored alongside the primary credential (for example, the Portainer service user's login password if stored on `"Portainer-Terraform"`).
7. **Never modify item `url`/`hostname` fields** unless explicitly instructed — Terraform reads those as API endpoints.
8. **How to run a CI plan proof.** All Terraform stack workflows (`terraform*.yml`) support `workflow_dispatch` for plan-only proofs (CODE-159; see also the CI Capacity Note below). Dispatch the stack's workflow for a plan-only run, approve the `terraform-prod` deployment, and confirm the plan summary is **`No changes`**. If a workflow ever lacks dispatch support for a specific proof, fall back to a draft PR with a trivial comment-only change under `terraform/<stack>/` and close it without merging. Where Terraform writes credentials *into* a remote system (Portainer registries, Portainer GitOps source, Portainer stack `env_item`s, Grafana Slack contact point), an **`apply`** (local or merged PR) is required to push the new value.
9. **Break-glass recovery.** If GitHub Actions or 1Password Connect is unavailable during a rotation, or an SSO/console cutover locks you out, follow [`docs/break-glass-runbook.md`](break-glass-runbook.md).

## Handling a Credential Safely

Apply these rules for every command or interactive session referenced below:

- **Private terminal only:** no screen recording, screen sharing, or terminal transcript/session logging.
- **Keep shell history out of it before touching any secret.** The simplest rule that works in any shell: do the work in a throwaway shell that never saves history and discard it afterwards, `env HISTFILE=/dev/null zsh -f` (or `env HISTFILE=/dev/null bash --noprofile --norc`), then `exit`. Inside an existing session: bash `set +o history; unset HISTFILE` (and `set -o history` afterwards); zsh `fc -p /dev/null` pushes a fresh, unsaved history list and `fc -P` pops it when you are done. Note that `HISTFILE=/dev/null` alone only stops history being written to disk: the commands stay in the session's memory until it exits, and `unsetopt HIST_SAVE_BY_COPY` does not disable history at all, so do not rely on either on its own.
- **Never pass a secret as a CLI argument** (exposes it in shell history and process listings). Read it via a non-echoing prompt (`read -rs SECRET`), pass it only through stdin or a single-command environment variable, and clear it immediately (`unset SECRET`).
- **Database password changes:** use an interactive client with client history disabled (`PSQL_HISTORY=/dev/null psql` with `\password <user>`, or `MYSQL_HISTFILE=/dev/null mysql` typing the statement interactively) — never put passwords inline on a shell command line.
- **One-time secrets printed by a CLI:** prefer generating the credential in the vendor web console and copying it straight into 1Password; if a CLI must be used, pipe its output straight into `op item edit`/`op item create` over stdin without echoing to the terminal.
- **Store and clear immediately:** save every new credential directly into 1Password, clear clipboard/shell variables (`unset VAR`), and verify revocations in the vendor console (or audit logs) rather than replaying an old secret on a command line.

---

## Summary Table

| # | Credential | Ticket | Stack(s) | Other Consumers (Repo) | Blast Radius | Status |
|---|---|---|---|---|---|---|
| 1 | Cloudflare API Tokens (`CLOUDFLARE_API_TOKEN_DNS`, `CLOUDFLARE_API_TOKEN_TUNNEL`) | CODE-137 / 138 / 165 | `terraform/DNS`, `terraform/cloudflare-tunnel` (split per stack) | None (separate 1P items for K8s `external-dns`/tunnels) | High (DNS + tunnel ingress; **IOC seen from Azure**) | Todo |
| 2 | Hetzner Cloud API Token | CODE-137 | `terraform/hetzner` | None in repo | Low (TF plans only; server has delete protection) | Todo |
| 3 | OCI API Key — Primary Tenancy (`"OCI API Key"`) | CODE-137 | `terraform/oci/{k8s-armchair,teleport,test_vpn}` | None in repo | Medium (3 stacks share 1 item; fingerprint binding) | Todo |
| 4 | OCI API Key — AMS Tenancy | CODE-137 | `terraform/oci/ams_vpn` | None in repo | Low (1 stack; fingerprint binding) | Todo |
| 5 | Backblaze B2 App Key (`"Backblaze Nextcloud-Fastnetserv bucket"`) | CODE-137 | `terraform/backblaze` | Check overlap with K8s `velero-cloud-credentials` | Medium (Velero backups if same keyID) | Todo |
| 6 | Hostbrr / VirtFusion API Key (`"Hostbrr API - Terraform"`) | CODE-137 | `terraform/hostbrr` | None in repo | Low (TF plans only; `prevent_destroy`) | Todo |
| 7 | AWS Static IAM Key (former `"AWS backup-s3"` item) | CODE-137 | Formerly `terraform/aws` (now OIDC) | None in repo | Done for TF (match key ID in IAM before deleting) | Done (TF) / Verify IAM |
| 7b | Live K8s AWS S3 Backup IAM Keys (5 `OnePasswordItem`s) | CODE-137 | None (not in HCP state; K8s backup consumers) | `kubenuc` & `k8s-vms-daniele` DB backup CronJobs | Medium (backup failure if old key deleted before sync) | Todo (with consumers) |
| 8 | Auth0 M2M Client Secret (`"Auth0 Terraform M2M"`) | CODE-138 | `terraform/auth0` | None in repo | Medium (no overlap on rotate; 24h issued JWTs) | Todo |
| 9 | Authentik Service Account Token (`"Authentik Terraform"`) | CODE-138 | `terraform/authentik` | None in repo | Low (TF plans only; overlap supported) | Todo |
| 10 | Authentik OAuth2 Client Secrets (`Harbor`, `Pangolin`) | CODE-138 | `terraform/authentik` (imported into state) | Harbor UI (`kubenuc`), Pangolin (outside repo) | High (SSO login for Harbor & Pangolin) | Todo |
| 11 | Portainer API Key (`"Portainer-Terraform"` `api_key`) | CODE-138 | `terraform/portainer` | None in repo | Low (TF only; overlap supported) | Todo |
| 12 | Portainer CF Access Token (`"Portainer-Terraform"` `cf_access_*`) | CODE-138 | `terraform/portainer` | None in repo | Low (TF only; native overlap grace period) | Todo |
| 13 | Portainer Harbor Robot (`"Portainer-Registry-Harbor"`) | CODE-138 | `terraform/portainer` | None in repo | Medium (needs `apply`; image pulls until apply) | Todo |
| 14 | Portainer DockerHub Cred (`"Portainer-Registry-DockerHub"`) | CODE-138 | `terraform/portainer` | None in repo | Low (needs `apply`; anonymous rate limit fallback) | Todo |
| 15 | Portainer GitOps PAT (`"Portainer-GitOps-Source"`) | CODE-138 | `terraform/portainer` | None in repo (separate from Forgejo mirror PAT) | Medium (needs `apply`; 16 stacks stop polling if revoked early) | Todo |
| 16 | NetBox API Tokens (`"NetBox API token"` for TF; `"NetBox API token - AWX"` for AWX) | CODE-138 / 165 | `terraform/netbox` (HCP May 2026 only; now R2) | AWX `infra-cd-netbox` (dedicated RO item), `.mcp.json`, Ansible inventories, `docker/agents` | Medium–High (split TF/AWX; AWX needs explicit flag) | Split (AWX) |
| 17 | Grafana Cloud SA Token | CODE-138 | `terraform/grafana` | None (MCP, Alloy, Ansible use separate tokens) | Low (overlap + `workflow_dispatch` proof) | Todo |
| 18 | Proxmox API Tokens (`rabbit`, `gozzi`, `hpelvisor`) | CODE-138 | `terraform/proxmox/{rabbit,gozzi-hpelvisor,runners}` | None in repo (monitoring/MCP use separate tokens) | High (hypervisor API; rotate 1 host at a time) | Todo |
| 19 | Proxmox Host Root Passwords (`rabbit`, `gozzi`, `hpelvisor`, `ec200`) | CODE-138 | `terraform/proxmox/{rabbit,gozzi-hpelvisor,runners}` (+ removed `ec200`) | Break-glass host SSH & web UI | Critical (SSH lock-out risk; plans cannot prove SSH) | Todo |
| 20 | Proxmox Guest SSH Public Keys + `PUB_KEY` | CODE-138 | `terraform/proxmox/*`, `terraform/hetzner` | `ansible/seaweedfs/bootstrap.yml` | Conditional (public keys only; rotate only if private key exposed) | Conditional |
| 21 | Portainer Bareos Secrets (`env-6`, `env-8`) | CODE-140 | `terraform/portainer` | Check S3 target & Slack overlap | High (DB initdb pitfall + remote Bareos clients) | Todo |
| 22 | Portainer `env-6/n8n` DB Passwords | CODE-140 | `terraform/portainer` | None in repo | Medium (interactive DB `\password` before `terraform apply`) | Todo |
| 23 | Portainer `env-7` NAS Secrets (`minio`, `seaweedfs`, `acme-nas-certificate`) | CODE-140 | `terraform/portainer` | Check S3 clients & CF token overlap | High (NAS window Fri ~21:00–Mon 10:00 local only) | Todo |
| 24 | Portainer `env-6/grafana-unifi` unused `password` | CODE-140 | `terraform/portainer` | Check upstream (likely UniFi) — value was in HCP state | Low–Medium (rotate at source if valid, then drop field) | Todo |
| 25 | Shared LXC Root Password (`lxc_access`) | CODE-140 | `terraform/proxmox/{rabbit,gozzi-hpelvisor}` (+ removed `ec200`) | 17 declared LXCs (8 `started=true`, 9 `started=false`) | Medium (TF ignores changes; rotate out-of-band on LXCs) | Todo |
| 26 | Slack Incoming Webhooks (all 10 consumers; split per consumer in CODE-165) | CODE-140 / 165 | `terraform/grafana` (`slack-url`), `terraform/portainer` | Graylog (`slack-url-graylog`), FluxCD (`slack-url-flux-{kubenuc,k8s-vms-daniele,k3s-rabbit}`), Falco x2, AWX UI | Low–Medium (each consumer rotates independently) | Split |
| — | 1Password Connect (`OP_TOKEN`) & GH Secrets | CODE-136 | All 1P-using stacks | K8s 1P Operator, Ansible | Reference CODE-136 (`OP_TOKEN` rotated 2026-12-13) | Done / CODE-136 |

---

## Recommended Execution Order

Work top-to-bottom. Each wave groups credentials by exposure urgency, blast radius, and operational window.

1. **Wave 0 — Active IOC & Immediate P0s (do first):**
   - **#1 Cloudflare `CLOUDFLARE_API_TOKEN`** (confirmed Azure-range usage in CODE-141).
   - **#7 AWS former `"AWS backup-s3"` key** (match its access-key ID in IAM first, check CloudTrail/last-used, then deactivate/delete that key).
   - **#8 Auth0 M2M Secret** (no native overlap, 24h issued-token tail — rotate early so the 24h window closes quickly).
   - **#18 Proxmox API Tokens** (preserve CODE-141 `pveproxy`/journal logs first, then rotate one host at a time).
   - **#19 Proxmox Host Root Passwords** (including `ec200` if still powered on; keep an open console session per host).
2. **Wave 1 — Quick-Win Low-Blast-Radius Overlap P0s:**
   - **#17 Grafana Cloud SA Token** (instant proof via `workflow_dispatch` on `terraform-grafana-drift.yml`).
   - **#2 Hetzner Cloud API Token** (simple overlap, single stack).
   - **#9 Authentik Service Account Token** (overlap, single stack).
   - **#11 & #12 Portainer API Key + CF Access Service Token** (rotate together with one Connect restart).
   - **#6 Hostbrr / VirtFusion API Key** (open support ticket early if reseller panel lacks self-service API tokens).
   - **#24 `env-6/grafana-unifi` unused `password`** (check & rotate at source if still valid, then drop from `env_vars` and delete in 1P).
3. **Wave 2 — Shared / Multi-Consumer P0s:**
   - **#3 & #4 OCI API Keys** (primary shared 3-stack tenancy first, then AMS tenancy; check 3-key quota first).
   - **#5 Backblaze B2 Application Key** (verify Velero keyID overlap before revoking).
   - **#7b Live K8s AWS S3 Backup IAM Keys** (rotate with their K8s backup consumers under CODE-137).
   - **#13, #14, #15 Portainer Harbor Robot, DockerHub PAT, GitOps Source PAT** (require `terraform apply` before revoking old credentials).
   - **#10 Authentik OAuth2 Client Secrets (`Harbor`, `Pangolin`)** (coordinated SSO cutover in Harbor + Pangolin).
   - **#16 NetBox API Token** (update 1P, restart Connect, run TF proof, re-run AWX bootstrap with `-e zabbix_awx_update_secrets=true`, update local shell env, then revoke).
4. **Wave 3 — CODE-140 Application Secrets, Shared LXC Password, Slack Webhooks (P1):**
   - **#26 Slack Incoming Webhooks** (create new webhook URL(s) first, propagate to all 10 consumers, test every one, then delete old URL).
   - **#25 Shared LXC Root Password (`lxc_access`)** (rotate out-of-band on running + stopped LXCs, then update 1P).
   - **#22 `env-6/n8n` DB Passwords** and **#21 `env-6`/`env-8` Bareos Secrets** (always update DB passwords interactively with history disabled before `terraform apply`).
   - **#23 `env-7` NAS Stacks (`minio`, `seaweedfs`, `acme-nas-certificate`)** — **ONLY during the weekend NAS window (Friday ~21:00 to Monday 10:00 local / 08:00 UTC; never start within the final hour before Monday 10:00 local).**
5. **Wave 4 — Conditional / Cleanup:**
   - **#20 Proxmox Guest SSH Public Keys + `PUB_KEY`** (only if a private half was exposed).
   - Delete `TF_API_TOKEN` and HCP workspaces under **CODE-145** once all evidence is exported.

---

## CODE-137 — Cloud & VPS Credentials (P0)

### 1. Cloudflare API Tokens (`CLOUDFLARE_API_TOKEN_DNS`, `CLOUDFLARE_API_TOKEN_TUNNEL`)
1. **What & ticket:** Split Cloudflare API tokens authenticating Terraform DNS and Tunnel configuration separately (`CODE-137` / `CODE-138` / `CODE-165`; legacy shared token seen from Azure ranges, recorded on CODE-141 and in the 2026-12-15 version of `docs/code139-owner-checklist.md` in git history). Note: env-var tokens are not written into Terraform state; the exposure path here was HCP Terraform workspace variables / remote runs.
2. **Where they are read:** GitHub Environment `terraform-prod` secrets injected as env var `CLOUDFLARE_API_TOKEN`:
   - `CLOUDFLARE_API_TOKEN_DNS` → `terraform/DNS/provider.tf:35-37` (`.github/workflows/terraform-dns.yml:93,143,222`), scoped to `Zone:DNS:Edit` + `Zone:Read`.
   - `CLOUDFLARE_API_TOKEN_TUNNEL` → `terraform/cloudflare-tunnel/provider.tf:28-30` (`.github/workflows/terraform-cloudflare-tunnel.yml:91,141,220`), scoped to `Account:Cloudflare Tunnel:Edit`.
   Not stored in 1Password. The legacy repo-level `CLOUDFLARE_API_TOKEN` secret is kept untouched during cutover and removed after both PR plans prove `No changes` and the split PR is merged.
3. **All other consumers:** None in the repo share these GitHub secrets. Separate Cloudflare credentials exist in 1Password and clusters (all three 1P items were verified distinct on 2027-01-01; confirm `cert-manager` separately in the Cloudflare dashboard):
   - K8s `external-dns`: `OnePasswordItem`s `Cloudflare_kubenuc` (`clusters/kubenuc/apps/external-dns/secrets/cloudflare-api-token.yml:11`) and `Cloudflare_k8s-vms-daniele` (`clusters/k8s-vms-daniele/apps/external-dns/secrets/cloudflare-api-token.yml:11`).
   - K8s `cloudflared` tunnel tokens: `cloudflare-tunnel-kubenuc` and `cloudflare-tunnel-prod-k3s` (`clusters/*/apps/cloudflare/secrets/tunnel-token.yml:12`).
   - K8s `cert-manager`: references Secret `cloudflare-api-token-secret` (`clusters/*/apps/cert-manager/manifests/cluster-issuer.yml:14-17,32-35`) — **not provisioned in git** (check cluster / 1Password outside repo).
   - `Portainer-Stack-env7-acme-nas-certificate` (`CF_Token`, entry #23).
   - Check outside the repo for local CLI/scripts using the legacy `Terraform` token.
4. **How to rotate at the vendor:** Cloudflare Dashboard → **My Profile → API Tokens** (or Account API Tokens, verified against Cloudflare docs). **Do not use "Roll"** (invalidates the old token immediately with zero overlap). Instead click **Create Token** to create a second token (overlapping) with only that stack's least-privilege permissions (`Zone:DNS:Edit` + `Zone:Read` for DNS; `Account:Cloudflare Tunnel:Edit` for Tunnel).
5. **Where the new values go:** Update `CLOUDFLARE_API_TOKEN_DNS` and/or `CLOUDFLARE_API_TOKEN_TUNNEL` in GitHub Environment `terraform-prod` (remove the legacy repo-level `CLOUDFLARE_API_TOKEN` after cutover is verified and merged).
6. **Proof it works:** Trigger PR plans (or `workflow_dispatch`) for both `.github/workflows/terraform-dns.yml` and `.github/workflows/terraform-cloudflare-tunnel.yml`; both must return **`No changes`**.
7. **Order and blast radius:** **Wave 0 / Wave 1A (highest priority — confirmed external use).** Creating a second token gives zero downtime; rollback is restoring the previous secret value in `terraform-prod` before revocation.
8. **Done = revoke the old one:** In Cloudflare **API Tokens**, click **Delete / Revoke** on the old token (`DELETE /user/tokens/{id}`). Confirm it disappears from active tokens and verify `GET /client/v4/user/tokens/verify` with the old token returns `401`/invalid.

### 2. Hetzner Cloud API Token
1. **What & ticket:** Hetzner Cloud project API token (`CODE-137`).
2. **Where it is read:** The item read at `terraform/hetzner/main.tf:6-9` (field `password`, wired to `provider "hcloud"` at `terraform/hetzner/provider.tf:32`). Workflow: `.github/workflows/terraform.yml`. (Note: the second item at `terraform/hetzner/main.tf:11-14` holds only a server hostname, not a credential.)
3. **All other consumers:** None found in the repo. Check outside the repo (local `hcloud` CLI contexts or scripts).
4. **How to rotate at the vendor:** Hetzner Cloud Console → select project → **Security → API Tokens → Generate API Token** with **Read & Write** scope (verified against Hetzner Cloud docs). Hetzner allows multiple concurrent tokens per project (full overlap); tokens cannot be generated via API and do not expire automatically. Also audit the token list and project Activity for any unexpected tokens.
5. **Where the new value goes:** Update field `password` in the 1Password item read at `terraform/hetzner/main.tf:6-9`, then restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform.yml`; gate = **`No changes`**.
7. **Order and blast radius:** Wave 1 (quick win). Affects Terraform only; the managed server has delete/rebuild protection. Rollback: restore prior `password` in 1Password and restart Connect.
8. **Done = revoke the old one:** In Hetzner Console → **Security → API Tokens**, delete the old token (revocation is instant). Confirm it no longer appears in the project's API Tokens list (if you also run an API `401` check, feed the header via stdin per *Handling a Credential Safely* rather than inline on the command line).

### 3. OCI API Key — Primary Tenancy (`"OCI API Key"`, Shared Across 3 Stacks)
1. **What & ticket:** Oracle Cloud Infrastructure API signing keypair (`api_key_pem` + fingerprint) for the primary tenancy (`CODE-137`).
2. **Where it is read:** Item title `"OCI API Key"` read in **three** stacks:
   - `terraform/oci/k8s-armchair/data.tf:1-4,9-13`
   - `terraform/oci/teleport/data.tf:1-4,9-13`
   - `terraform/oci/test_vpn/data.tf:1-4,9-13`
   Fields read by section-field label: `username` (tenancy OCID — unchanged), `password` (user OCID — unchanged), `hostname` (**key fingerprint**), `api_key_pem` (**private key**). `note_value` holds SSH public keys (not a secret; `oci-instance` ignores `metadata` changes so changing it does not replace instances). Workflow: `.github/workflows/terraform-oci.yml` (any change under `terraform/oci/` triggers all 4 jobs: `terraform-k8s-armchair`, `terraform-teleport`, `terraform-test-vpn`, and `terraform-ams-vpn`). (Note: `terraform/oci/teleport/data.tf:6-8` `fetch-hostname.sh` reads only the non-credential `teleport-server` proxy hostname.)
3. **All other consumers:** None found in the repo. Check outside the repo (`~/.oci/config`, local scripts).
4. **How to rotate at the vendor:** OCI Console → **Identity & Security → Users → (user) → API Keys → Add API Key** (or `oci iam user api-key upload`, verified against OCI docs). **Hard limit: 3 active API keys per OCI user** — check count first and delete any stale 3rd key before adding a new one. Generate a fresh 2048+ bit RSA PEM keypair, upload the public key, and record the exact **fingerprint** OCI displays. Overlap is supported while both keys are uploaded.
5. **Where the new value goes:** Edit `"OCI API Key"` in 1Password and update **both `api_key_pem` AND `hostname` (fingerprint) in one atomic edit** (a mismatch immediately returns `401 NotAuthenticated` across all 3 stacks). Do not alter `username` or `password` (OCIDs). Restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-oci.yml`; `terraform-k8s-armchair`, `terraform-teleport`, and `terraform-test-vpn` must all return **`No changes`**.
7. **Order and blast radius:** Wave 2. Medium blast radius because one item drives 3 stacks simultaneously (instances have `prevent_destroy`; running VMs are unaffected). Rollback: revert both `api_key_pem` and `hostname` from 1Password item history and restart Connect.
8. **Done = revoke the old one:** In OCI Console → **API Keys** (or `oci iam user api-key delete --user-id <ocid> --fingerprint <old>`), delete the old key by its fingerprint. Verify `oci iam user api-key list` shows only the new fingerprint and re-confirm a clean plan.

### 4. OCI API Key — AMS Tenancy (Separate Tenancy)
1. **What & ticket:** OCI API signing keypair for the separate AMS tenancy (`CODE-137`).
2. **Where it is read:** The item read at `terraform/oci/ams_vpn/data.tf:1-4,9-13` (referred to as `"OCI AMS API Key"` in `terraform/CLAUDE.md:23`; same labels `username`, `password`, `hostname` = fingerprint, `api_key_pem` = private key; `note_value` = public SSH keys at `main.tf:21`). Workflow: `.github/workflows/terraform-oci.yml` (`terraform-ams-vpn` job).
3. **All other consumers:** None found in the repo. Check outside the repo (`~/.oci/config` AMS profile).
4. **How to rotate at the vendor:** Same procedure as #3 in the AMS OCI tenancy console (**Identity & Security → Users → API Keys → Add API Key**; same 3-key limit per user, overlap supported).
5. **Where the new value goes:** Update both `api_key_pem` and `hostname` (fingerprint) together in the 1Password item read at `terraform/oci/ams_vpn/data.tf:1-4`, then restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-oci.yml`; `terraform-ams-vpn` must return **`No changes`**.
7. **Order and blast radius:** Wave 2 (immediately after #3). Low blast radius (1 stack; running VPN instance unaffected).
8. **Done = revoke the old one:** Delete the old key by fingerprint in the AMS tenancy console and verify via `oci iam user api-key list`.

### 5. Backblaze B2 Application Key (`"Backblaze Nextcloud-Fastnetserv bucket"`)
1. **What & ticket:** Backblaze B2 application key (`keyID` + `applicationKey`) used by `terraform/backblaze/` (`CODE-137`).
2. **Where it is read:** `terraform/backblaze/data.tf:1-4` (item title `"Backblaze Nextcloud-Fastnetserv bucket"`), fields `username` (`application_key_id`) and `credential` (`application_key`) at `terraform/backblaze/provider.tf:2-3`. Workflow: `.github/workflows/terraform-backblaze.yml`.
3. **All other consumers:** **Verify overlap with Velero on `kubenuc`!** `clusters/kubenuc/apps/velero/secrets/velero-cloud-credentials.yml:11` reads a *different* 1Password item (`velero-cloud-credentials`, field `cloud`, INI format) targeting the same Backblaze B2 bucket (used by Velero `nextcloud`/`harbor`/`jenkins` schedules). The repo cannot prove whether those two 1Password items hold the same B2 `keyID` or two distinct keys — **compare their `keyID` values in the Backblaze console before revoking anything.** (Note: `kubenuc` DB backup CronJobs `nx_backup_key`, `harbor_backup_key`, `forgejo_backup_key`, and `postgres-object-store-credentials` use AWS S3 `eu-south-1`, not B2.) Check outside the repo for any rclone/backup scripts.
4. **How to rotate at the vendor:** Backblaze Web Console → **B2 Cloud Storage → Application Keys → Add a New Application Key** (verified against Backblaze docs; multiple keys supported simultaneously for zero-downtime overlap). Match the existing key's bucket restriction and capabilities (note: verify existing capabilities in the console before deleting; `terraform/backblaze` uses a bucket-restricted key per `terraform/CLAUDE.md:29`; for Velero/S3-API keys, keep `listAllBucketNames` if required). Record the new `keyID` and `applicationKey` (shown once). Never use the Master Application Key for these workloads.
5. **Where the new value goes:** Update both `username` (`keyID`) and `credential` (`applicationKey`) together in `"Backblaze Nextcloud-Fastnetserv bucket"` and restart 1Password Connect. **If `velero-cloud-credentials` shares the same `keyID`**, either rotate it onto its own dedicated B2 key or update its `cloud` INI field too, wait for the 1Password Operator to sync the Secret on `kubenuc`, and restart the Velero deployment so it reloads credentials.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-backblaze.yml`; gate = **`No changes`**. If Velero was also updated, run a test `velero backup create` and confirm `Completed`.
7. **Order and blast radius:** Wave 2. Medium blast radius if shared with Velero (revoking a shared key breaks `kubenuc` cluster backups). Keep the old key active until both Terraform and (if shared) Velero succeed.
8. **Done = revoke the old one:** In Backblaze Console → **Application Keys**, delete the old key (revocation is immediate). Confirm the old `keyID` no longer appears in the console.

### 6. Hostbrr / VirtFusion API Key (`"Hostbrr API - Terraform"`)
1. **What & ticket:** VirtFusion REST API bearer token for Hostbrr VPS management (`CODE-137`).
2. **Where it is read:** `terraform/hostbrr/data.tf:1-4` (item title `"Hostbrr API - Terraform"`), field `credential` (`terraform/hostbrr/provider.tf:3`). Section field `url` (`data.tf:10-15`) is the endpoint URL — do not change it. Workflow: `.github/workflows/terraform-hostbrr.yml`.
3. **All other consumers:** None found in the repo (`terraform/proxmox/gozzi-hpelvisor/virtfusion-vm.tf` is an unrelated Proxmox VM). Check outside the repo for any local scripts.
4. **How to rotate at the vendor:** In VirtFusion Admin Area → **Configuration → API → Create Token** (verified against VirtFusion docs; supports multiple concurrent tokens for overlap). **Unverified for reseller panel:** Hostbrr is a reseller — confirm whether the customer portal exposes self-service API token creation/revocation; if not, request a new token (and later revocation of the old one) via a Hostbrr support ticket.
5. **Where the new value goes:** Update field `credential` in `"Hostbrr API - Terraform"` and restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-hostbrr.yml`; gate = **`No changes`**.
7. **Order and blast radius:** Wave 1. Low blast radius (import-only stack with `prevent_destroy`; running VPS is unaffected).
8. **Done = revoke the old one:** Revoke/delete the old token in the VirtFusion API panel (or via support ticket confirmation). Confirm the old token returns `401 Unauthorized` against `/api/v1/connect`.

### 7. AWS Static IAM Key (Former `"AWS backup-s3"` Item) — Done for Terraform
1. **What & ticket:** Static AWS IAM access key formerly used by `terraform/aws/` (`CODE-137`). **Note:** the repo cannot prove which IAM user owns the key stored in `"AWS backup-s3"` — the legacy user `terraform-s3-read` named in the 2026-12-15 version of `docs/code139-owner-checklist.md` (git history) is a **hypothesis, not a confirmed fact**.
2. **Where it is read:** **No longer read anywhere in the repo.** `terraform/aws/` was migrated off 1Password onto the dedicated OIDC management role `terraform-aws-s3-manage` (`TF_AWS_MANAGE_ROLE`) in CODE-144 (`terraform/aws/provider.tf:1-6`, `.github/workflows/terraform-aws.yml:42-51`).
3. **All other consumers:** Zero live consumers in the repo for `"AWS backup-s3"`. (K8s database backups use separate 1Password items — see #7b below.) Check AWS CloudTrail / IAM Access Key Last Used for the matched key ID to rule out external scripts.
4. **How to rotate at the vendor:** No replacement static key is needed for Terraform (OIDC replaced it).
5. **Where the new value goes:** None (archive the `"AWS backup-s3"` 1Password item once the matched IAM key is deleted).
6. **Proof it works:** `.github/workflows/terraform-aws.yml` already runs cleanly via OIDC (`No changes`).
7. **Order and blast radius:** Wave 0 verification. Zero Terraform blast radius, but deleting the wrong IAM key without matching its ID first would leave the exposed key active while breaking an unrelated consumer.
8. **Done = revoke the old one:** Before deleting anything:
   1. Open `"AWS backup-s3"` in 1Password and read its non-secret access-key identifier (`AKIA...` prefix).
   2. Match that **exact access-key ID** to its owning IAM user in AWS Console → **IAM → Users → Security credentials** (or `aws iam list-access-keys` across users).
   3. Inspect **Access Key Last Used** and CloudTrail events for **that matched key ID**.
   4. Confirm **that matched key** is **Inactive** (reversible), wait a week with zero usage, then **Delete** it. Separately verify and clean up the idle keys named in the 2026-12-15 version of `docs/code139-owner-checklist.md` (git history; deactivated by the owner 2026-12-20) (`terraform-s3-read`, `aws-cli`, `birrificiosottobisio-backups`).

### 7b. Live K8s AWS S3 Backup IAM Keys (`CODE-137`)
1. **What & ticket:** Live static AWS IAM user keys used by Kubernetes database backups to S3 (`eu-south-1`), tracked in the 2026-12-15 version of `docs/code139-owner-checklist.md` (git history; "the four live keys are rotated later with their consumers", `CODE-137`). Not in HCP Terraform state directly, but in scope if exposed via Connect (`k8s_secrets` vault).
2. **Where it is read:** Five Kubernetes `OnePasswordItem` CRDs:
   - `clusters/kubenuc/apps/nextcloud/secrets/nx-db-s3-backup.yml:7` (`nx_backup_key`)
   - `clusters/kubenuc/apps/harbor/secrets/harbor-db-s3-backup.yml:7` (`harbor_backup_key`)
   - `clusters/kubenuc/apps/forgejo/secrets/forgejo-db-s3-backup.yml:7` (`forgejo_backup_key`)
   - `clusters/kubenuc/apps/postgresql/secrets/postgresql-backup-secret.yml` (`postgres-object-store-credentials`)
   - `clusters/k8s-vms-daniele/apps/awx/secrets/awx-secret.yml:20-23` (`awx_backup_key`)
3. **All other consumers:** Consumed by the corresponding backup CronJobs / Zalando Postgres backup pods in `kubenuc` (`clusters/kubenuc/components/db-backup-cronjob/backup.yml:52-66`) and `k8s-vms-daniele` (`clusters/k8s-vms-daniele/apps/awx/backup/backup.yml`). Check IAM console to map each 1Password item to its exact IAM user and rule out external scripts.
4. **How to rotate at the vendor:** AWS Console → **IAM → Users → (user) → Security credentials → Create access key** (AWS allows up to **2 active access keys per IAM user** for full overlap; if a user already has 2 keys, deactivate/delete the unused one first).
5. **Where the new value goes:** Update the access key ID and secret access key fields in each corresponding 1Password item (one user/item at a time), restart 1Password Connect, and wait for the 1Password Operator to sync the Kubernetes `Secret` (CronJobs read the Secret fresh at next run; for long-running Zalando Postgres pods, verify Reloader or roll pods if needed).
6. **Proof it works:** Prefer waiting for the next scheduled backup CronJob run and confirming `Completed` plus a fresh object in S3. If immediate proof is required, run an **approved, namespaced one-off** Job (`kubectl --context <ctx> -n <ns> create job --from=cronjob/<name> verify-rot-<date>`), confirm completion and S3 upload, then **immediately delete the one-off Job** (`kubectl --context <ctx> -n <ns> delete job verify-rot-<date>`) and verify `kubectl --context <ctx> -n <ns> get jobs` shows no leftover manual job.
7. **Order and blast radius:** Wave 2 (one IAM user at a time, after Connect rotation). Medium blast radius: backups fail if the old key is deactivated before the K8s Secret syncs.
8. **Done = revoke the old one:** In AWS IAM → **Security credentials**, **Deactivate** the old access key first, confirm the next backup run passes, then **Delete** the old key.

---

## CODE-138 — Identity, Control Plane & Proxmox Credentials (P0)

### 8. Auth0 M2M Application Secret (`"Auth0 Terraform M2M"`)
1. **What & ticket:** Auth0 Management API Machine-to-Machine `client_secret` (`CODE-138`).
2. **Where it is read:** `terraform/auth0/data.tf:12-15` (item title `"Auth0 Terraform M2M"`), fields `url` (domain, `data.tf:22`), `username` (`client_id`), `password` (`client_secret`) at `terraform/auth0/provider.tf:2-4`. Workflow: `.github/workflows/terraform-auth0.yml`.
3. **All other consumers:** None found in the repo. The Terraform M2M application is deliberately unmanaged in `terraform/auth0/main.tf`, so rotating it causes zero drift. (Note: `auth0/auth0` provider v1.x does not store `client_secret` on `auth0_client` resources — secrets live on `auth0_client_credentials`, which is unmanaged — so the 4 managed `regular_web` apps' client secrets were not written into HCP state.) Check outside the repo for local Auth0 scripts.
4. **How to rotate at the vendor:** Auth0 Dashboard → **Applications → Applications → (Terraform M2M app) → Settings / Credentials → Rotate Secret** (or `POST /api/v2/clients/{id}/rotate-secret`, verified against Auth0 docs). **No native overlap:** rotating immediately invalidates the old secret (up to ~30s global propagation). For zero-downtime overlap, create a second M2M app with identical Management API grants, swap `username` + `password` in 1Password, verify, then delete the old app. **Gotcha:** Already-issued Management API JWTs remain valid until `exp` (default 24h) and cannot be revoked — rotate early in Wave 0 so the 24h window closes quickly. Audit Management API grant scopes at the same time.
5. **Where the new value goes:** Update field `password` (and `username` if using a new M2M app) in `"Auth0 Terraform M2M"`, keep `url` untouched, and restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-auth0.yml`; gate = **`No changes`**.
7. **Order and blast radius:** Wave 0. Terraform-only blast radius (end-user logins are unaffected). Rollback: if using a second M2M app, revert 1Password to the old app; if rotated in place, wait ~30s and re-update 1Password with the newly issued secret.
8. **Done = revoke the old one:** In-place rotation revokes the old secret immediately (or delete the old M2M app if the parallel-app method was used). Confirm a token request to `/oauth/token` with the old `client_secret` returns `401 access_denied`.

### 9. Authentik Service Account API Token (`"Authentik Terraform"`)
1. **What & ticket:** Authentik service account API token (`CODE-138`; least-privilege `terraform-ci` RBAC role cutover and expiry policy documented in [`terraform/authentik/README.md`](../terraform/authentik/README.md), `CODE-156`).
2. **Where it is read:** `terraform/authentik/data.tf:9-12` (item title `"Authentik Terraform"`), fields `url` (`data.tf:21`) and `password` (`terraform/authentik/provider.tf:3`). Workflow: `.github/workflows/terraform-authentik.yml`.
3. **All other consumers:** None found in the repo. The bootstrap service account, role (`terraform-ci`, replacing `authentik Admins` per `CODE-156` — see [`terraform/authentik/README.md`](../terraform/authentik/README.md)), group, and token are deliberately unmanaged (`terraform/authentik/data.tf:1-3`). Check outside the repo.
4. **How to rotate at the vendor:** Authentik Admin UI → **Directory → Tokens and App passwords → Create**: select the Terraform service account user, Intent = **API**, **Expiring = OFF** (critical repo gotcha at `terraform/CLAUDE.md:26` — expiring tokens silently fail with `403 Token invalid/expired`; see the expiry policy and compensating controls in [`terraform/authentik/README.md`](../terraform/authentik/README.md) for pairing `Expiring = OFF` with a calendar/monitoring reminder and periodic manual rotation cadence, e.g., annually or on incident). **Never edit an existing token in the UI** (editing can silently regenerate its key). Authentik allows multiple tokens per user (full overlap). Before deleting the old token, review **Events → Logs** for unexpected callers (CODE-141).
5. **Where the new value goes:** Update field `password` in `"Authentik Terraform"` (leave `url` untouched) and **restart 1Password Connect** (skipping restart causes `403 Authentication credentials were not provided` while `op`/curl work).
6. **Proof it works:** Trigger a plan-only proof (`gh workflow run terraform-authentik.yml --repo dark-vex/infra-cd`, or local plan after `git pull`); gate = **`No changes`**.
7. **Order and blast radius:** Wave 1. Low blast radius (Terraform plans and applies fail if the token is invalid; existing SSO sessions and logins are unaffected by token rotation itself; further bounded once cut over from `authentik Admins` to `terraform-ci` per [`terraform/authentik/README.md`](../terraform/authentik/README.md)).
8. **Done = revoke the old one:** In Authentik Admin UI → **Directory → Tokens and App passwords**, delete the old token. Confirm an API request with the old bearer token returns `403`.

### 10. Authentik Imported OAuth2 Client Secrets (`Harbor-provider`, `Provider for Pangolin`)
1. **What & ticket:** Server-generated OAuth2 `client_secret`s for confidential providers `authentik_provider_oauth2.harbor` and `authentik_provider_oauth2.pangolin` (`CODE-138`; **discovered via state sweep — not in starter list**). Even though omitted from HCL (`terraform/authentik/providers.tf:2-3`), Terraform stores computed `client_secret` values in state when imported, so both were present in pre-breach HCP state. (`netbird` at `providers.tf:38-41` is `client_type = "public"` and has no client secret; `wiz` at `providers.tf:115` is SAML using a signing cert with `fetch_key = false` at `lookups.tf:44-47`.)
2. **Where it is read:** `terraform/authentik/providers.tf:5-36` (`Harbor-provider`) and `terraform/authentik/providers.tf:72-110` (`Provider for Pangolin`). Workflow: `.github/workflows/terraform-authentik.yml`.
3. **All other consumers:**
   - **Harbor (`kubenuc`):** Configured in Harbor Admin UI → **Configuration → Authentication (OIDC)** (not stored in Kubernetes manifests in git).
   - **Pangolin:** Configured in Pangolin's OIDC identity provider settings (outside this repo).
4. **How to rotate at the vendor:** First record/confirm the current `client_secret` is retained securely in 1Password item history (never in terminal logs) for rollback. Then in Authentik Admin UI → **Applications → Providers → (`Harbor-provider` / `Provider for Pangolin`) → Edit → Client Secret**, replace with a newly generated high-entropy secret and Save (verified against Authentik docs: the Client Secret field is editable and accepts an arbitrary pasted value). **No native dual-secret overlap** — saving invalidates the old secret immediately for new OIDC token exchanges (existing user sessions continue until token/session expiry).
5. **Where the new value goes:** Immediately update the matching OIDC Client Secret in Harbor Admin UI (for Harbor) and Pangolin UI/config (for Pangolin), and save the new secret in its 1Password item (keeping the prior revision until proof passes). No HCL change is needed because `client_secret` is omitted from `providers.tf`.
6. **Proof it works:** Sign out and complete a fresh OIDC SSO login into Harbor and Pangolin, then trigger a PR plan on `.github/workflows/terraform-authentik.yml` to confirm **`No changes`** (state refreshes the computed secret cleanly without diff).
7. **Order and blast radius:** Wave 2 (one provider at a time during a low-traffic window). High blast radius on interactive SSO logins until both sides match; keep a break-glass local admin login ready for Harbor and Pangolin before clicking Save. **Rollback (supported by Authentik):** because Authentik's OAuth2 **Client Secret** field accepts a pasted custom value, if the fresh SSO login fails you can restore the securely retained prior `client_secret` from 1Password item history on **both** sides (Authentik provider → Edit → Client Secret → Update, and Harbor/Pangolin UI) and verify login recovers; alternatively perform **forward recovery** by generating a second fresh secret, pasting it into Authentik then the consumer, and verifying a fresh OIDC login before proceeding.
8. **Done = revoke the old one:** Saving the new `client_secret` in Authentik immediately revokes the old one. Confirm old credentials cannot exchange an authorization code (and check Authentik Events for any `invalid_client` errors from missed consumers).

### 11. Portainer API Key (`"Portainer-Terraform"` `api_key`)
1. **What & ticket:** Portainer Personal Access Token (`ptr_...`) for the dedicated Terraform service user (`CODE-138`).
2. **Where it is read:** `terraform/portainer/data.tf:12-15,25-29` (item title `"Portainer-Terraform"`), section field `api_key` (`terraform/portainer/provider.tf:3`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo. Check outside the repo for local scripts.
4. **How to rotate at the vendor:** Log into Portainer **as the dedicated Terraform service user** (Portainer does not allow an admin to mint access tokens for another user, verified against Portainer docs) → **My account → Access tokens → Add access token** (requires the service user's password — confirm it is in 1Password first; **per Rule 6, if that service user's login password sits on `"Portainer-Terraform"`, it was also in HCP state and must be rotated too**). Multiple tokens can coexist (full overlap).
5. **Where the new value goes:** Update section field `api_key` in `"Portainer-Terraform"` (leave `url` untouched) and restart 1Password Connect. (Combine with #12 in one sitting.)
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-portainer.yml`; gate = **`No changes`**.
7. **Order and blast radius:** Wave 1. Low blast radius (Terraform → Portainer API only; running stacks and agents are unaffected).
8. **Done = revoke the old one:** Under **My account → Access tokens**, click the Trash icon on the old token (revocation is immediate). Confirm `GET /api/status` or `/api/endpoints` with header `X-API-Key: <old>` returns `401`.

### 12. Portainer Cloudflare Access Service Token (`"Portainer-Terraform"` `cf_access_client_secret`)
1. **What & ticket:** Cloudflare Zero Trust Access Service Token protecting the Portainer API endpoint (`CODE-138`).
2. **Where it is read:** `terraform/portainer/data.tf:12-15,25-29` (item title `"Portainer-Terraform"`), section fields `cf_access_client_id` and `cf_access_client_secret` (`terraform/portainer/provider.tf:8-9`, sent as `CF-Access-Client-Id` / `CF-Access-Client-Secret`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo (the Access app and token are not managed in `terraform/cloudflare-tunnel`). Check outside the repo for curl/MCP scripts reaching Portainer through Cloudflare Access.
4. **How to rotate at the vendor:** Cloudflare Zero Trust Dashboard → **Access controls → Service credentials → Service Tokens → (Portainer token) → ⋯ → Rotate secret** (verified against Cloudflare docs). Select a short overlap grace period (e.g., 1–24h): the Client ID stays unchanged while both old and new secrets work simultaneously (`previous_client_secret_expires_at`). Copy the new Client Secret immediately (shown once). Also audit the Portainer Access app's Service Auth policy to ensure no extra tokens are allowed.
5. **Where the new value goes:** Update only section field `cf_access_client_secret` in `"Portainer-Terraform"` (`cf_access_client_id` is unchanged), then restart 1Password Connect.
6. **Proof it works:** Trigger a PR plan on `.github/workflows/terraform-portainer.yml`; gate = **`No changes`** (a broken token produces an HTML login redirect flagged by `tf-error-hint.sh:17`).
7. **Order and blast radius:** Wave 1 (rotate alongside #11). Low blast radius (Terraform → Portainer API only; Portainer UI via user SSO is unaffected).
8. **Done = revoke the old one:** In Zero Trust → **Service Tokens**, shorten the grace period to **now** (or call `POST /accounts/{id}/access/service_tokens/{id}/rotate` without grace / expire previous secret). Confirm an HTTP request with the old secret receives a Cloudflare Access redirect instead of Portainer's API response.

### 13. Portainer Harbor Registry Robot (`"Portainer-Registry-Harbor"`)
1. **What & ticket:** Harbor read-only pull robot account credentials stored in Portainer (`CODE-138`).
2. **Where it is read:** `terraform/portainer/registries.tf:10-13,25-31` (item title `"Portainer-Registry-Harbor"`, fields `username` and `password` on `portainer_registry.harbor`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo (no `imagePullSecret` or `dockerconfigjson` references this robot). Check Harbor UI for any external pull clients.
4. **How to rotate at the vendor:** Harbor UI → **Administration → Robot Accounts** (or Project → Robot Accounts). **"Refresh secret" invalidates the old secret immediately** (verified against Harbor docs). For zero-downtime overlap, **create a new read-only pull robot account** with identical project pull permissions (new `robot$...` username + secret), switch Portainer via Terraform apply, then delete the old robot.
5. **Where the new value goes:** Update `username` (if new robot) and `password` in `"Portainer-Registry-Harbor"`, restart 1Password Connect, and **run `terraform apply`** in `terraform/portainer/` (Portainer only receives the new password via an apply; registry-only apply does not touch `env-7` NAS stacks).
6. **Proof it works:** Confirm `terraform-portainer.yml` post-apply drift check is clean (`0` drifting resources), then run a **non-mutating** registry auth check — use Portainer's registry connection check (or a read-only authenticated Harbor OCI manifest `HEAD` / `/v2/` token check with the new robot credentials via stdin per *Handling a Credential Safely*; do **not** click "Pull and redeploy" in the UI, which mutates live state outside GitOps and can pass from a cached image).
7. **Order and blast radius:** Wave 2. Medium blast radius: if refreshed in place, Harbor image pulls from Portainer fail until `terraform apply` runs (running containers are unaffected).
8. **Done = revoke the old one:** Delete (or disable then delete) the old robot account in Harbor UI and confirm it no longer appears in the Robot Accounts list (if also verifying `401` via CLI, pass credentials on stdin per *Handling a Credential Safely*).

### 14. Portainer DockerHub Registry Credential (`"Portainer-Registry-DockerHub"`)
1. **What & ticket:** Docker Hub pull credentials stored in Portainer (`CODE-138`).
2. **Where it is read:** `terraform/portainer/registries.tf:15-18,43-49` (item title `"Portainer-Registry-DockerHub"`, fields `username` and `password` on `portainer_registry.dockerhub`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo. Check outside the repo (local Docker logins or other hosts).
4. **How to rotate at the vendor:** Docker Hub → **Account Settings → Personal Access Tokens → Generate new token** (Public Repo Read-Only; multiple PATs supported for full overlap). If the 1Password item currently stores the Docker Hub account password rather than a PAT, change the account password and switch the item to a read-only PAT.
5. **Where the new value goes:** Update `password` (and `username` if needed) in `"Portainer-Registry-DockerHub"`, restart 1Password Connect, and **run `terraform apply`** in `terraform/portainer/`.
6. **Proof it works:** Confirm clean post-apply drift check and a successful Docker Hub image pull in Portainer.
7. **Order and blast radius:** Wave 2. Low blast radius (worst case before apply: anonymous Docker Hub pull rate limits).
8. **Done = revoke the old one:** Delete the old PAT in Docker Hub → **Personal Access Tokens** (if verifying failure via `docker login`, use `--password-stdin` per *Handling a Credential Safely*).

### 15. Portainer GitOps Source GitHub PAT (`"Portainer-GitOps-Source"`)
1. **What & ticket:** Fine-grained GitHub PAT (read-only on private `infra-cd-docker`) used by Portainer GitOps polling (`CODE-138`).
2. **Where it is read:** `terraform/portainer/sources.tf:1-14` (item title `"Portainer-GitOps-Source"`, field `password`, literal username `x-access-token` on `portainer_gitops_source.compose`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo (`scripts/forgejo-github-mirror.py:23` uses a separate PAT). Check outside the repo.
4. **How to rotate at the vendor:** GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token** scoped strictly to `dark-vex/infra-cd-docker` with **Contents: Read-only** and a bounded expiry. **Do not click "Regenerate"** (invalidates immediately); creating a second token gives full overlap.
5. **Where the new value goes:** Update `password` in `"Portainer-GitOps-Source"`, restart 1Password Connect, and **run `terraform apply`** in `terraform/portainer/`.
6. **Proof it works:** Confirm `terraform-portainer.yml` post-apply drift check is clean (`0` drifting resources), then wait for the next scheduled 30-minute Portainer GitOps Source poll and confirm in Portainer's stack status and activity logs that the poll succeeded against `infra-cd-docker` with zero authentication errors (do **not** use "Pull and redeploy" in the UI, which mutates live state outside GitOps).
7. **Order and blast radius:** Wave 2. Medium blast radius: revoking the old PAT before `terraform apply` breaks 30m GitOps polling for all 16 Portainer stacks (running containers keep running).
8. **Done = revoke the old one:** Delete the old fine-grained PAT in GitHub → **Settings → Developer settings → Fine-grained tokens** and confirm it no longer appears in active tokens (revocation is immediate; if also testing `401/403` via CLI, pass the token via stdin per *Handling a Credential Safely*).

### 16. NetBox API Tokens (`"NetBox API token"` and `"NetBox API token - AWX"`)
1. **What & ticket:** NetBox Cloud API token with write access for Terraform (`CODE-138`), split from AWX's dedicated read-only token `"NetBox API token - AWX"` (`CODE-165`). Note exposure nuance: `terraform/netbox/` was only on HCP between 2026-05-02 (#1362) and 2026-05-15 (#1404) before moving to Cloudflare R2, so HCP only holds the token if it has not been rotated since May 2026. Rotate anyway to close both the May HCP window and any old-runner exposure.
2. **Where they are read:**
   - **Terraform (`"NetBox API token"`):** `terraform/netbox/data.tf:6-9`, fields `url` (`terraform/netbox/provider.tf:7`) and `password` (`provider.tf:8`). Workflow: `.github/workflows/terraform-netbox.yml`.
   - **AWX credential `infra-cd-netbox` (`"NetBox API token - AWX"`, dedicated read-only):** `ansible/awx-zabbix-bootstrap/playbook.yml:123-133` and `tasks/main.yml:168-177` read fields `url_ansible` and `password` to inject `NETBOX_API`/`NETBOX_TOKEN` into `zabbix-hosts` and `zabbix-agent` AWX jobs. **Gotcha:** `zabbix_awx_update_secrets` defaults to `false`, so AWX keeps the old token unless re-run with `-e zabbix_awx_update_secrets=true`.
3. **All other consumers:**
   - **Operator shell `NETBOX_TOKEN` (verify if distinct from `"NetBox API token"`):** consumed by `.mcp.json:18-25`, `docker/agents/docker-compose.yml:90-91`, `ansible/zabbix-hosts/netbox.yml`, `ansible/graylog-cert-renewal/netbox.yml:46-47`, and `ansible/zabbix-agent/playbook.yml:6`.
4. **How to rotate at the vendor:** NetBox UI → **User menu → API Tokens** (or Admin → Authentication → API Tokens) → **Add a token** (Write enabled for Terraform, read-only for AWX; verified against NetBox docs — multiple tokens per user supported for full overlap). **v2 token check:** NetBox 4.7 defaults to v2 tokens (`nbt_<key>.<secret>`, `Authorization: Bearer`); before committing to v2, test locally with `terraform plan` that `e-breuninger/netbox ~> 6.0` sends `Bearer` cleanly — if not, issue a v1 token (`Authorization: Token`).
5. **Where the new value goes:**
   1. Update **only `password`** in the relevant item (`"NetBox API token"` for Terraform, or `"NetBox API token - AWX"` for AWX; preserve `url` and `url_ansible`).
   2. Restart 1Password Connect (required for Terraform).
   3. If rotating AWX, re-run `ansible-playbook` for `ansible/awx-zabbix-bootstrap/` with `-e zabbix_awx_update_secrets=true`.
   4. Update operator shell `NETBOX_TOKEN` / `docker/agents` environment if sharing the Terraform token.
6. **Proof it works:** (a) Trigger a PR plan on `.github/workflows/terraform-netbox.yml` → **`No changes`**; (b) launch one AWX `zabbix-hosts-check` job and confirm NetBox inventory sync succeeds; (c) test a read-only NetBox MCP query.
7. **Order and blast radius:** Wave 2 / CODE-165 Wave 1A. Terraform and AWX now rotate independently; keep the old token valid until the rotated consumer's proof passes.
8. **Done = revoke the old one:** Delete the old token in NetBox → **API Tokens** and confirm it no longer appears in the token list (revocation is immediate; if also testing `401/403` against `/api/status/`, feed the authorization header via stdin per *Handling a Credential Safely*).

### 17. Grafana Cloud Service Account Token
1. **What & ticket:** Grafana Cloud Service Account token (`glsa_...`, Editor role) (`CODE-138`).
2. **Where it is read:** The item read at `terraform/grafana/providers.tf:39-42`, fields `url` (`providers.tf:45`) and `password` (`providers.tf:46`). Workflows: `.github/workflows/terraform-grafana.yml` and `.github/workflows/terraform-grafana-drift.yml` (daily 06:17 UTC + `workflow_dispatch`).
3. **All other consumers:** None of this token in the repo. Separate Grafana credentials exist and must not be confused with it: `.mcp.json:10-16` (`GRAFANA_API_KEY`, Viewer MCP token), Alloy remote-write `OnePasswordItem`s `Grafana_Cloud_kubenuc` and `Grafana_Cloud_k8s-vms-daniele` (`clusters/*/apps/grafana-alloy/secrets/grafana-cloud-credentials.yml`), the dedicated `Grafana_Cloud_pve_netmon` item (`ansible/pve-host-netmon`, metrics-write-only; rotation requires running AWX template `pve-host-netmon-apply`), and the dedicated `Grafana_Cloud_pve_monitoring` item (`ansible/pve-monitoring`, metrics-write-only; rotation requires running AWX template `pve-monitoring-check` followed by `pve-monitoring-apply --check-job <id> --confirm-apply`). Check outside the repo for scripts using the Terraform SA token.
4. **How to rotate at the vendor:** Grafana Cloud UI → **Administration → Users and access → Service accounts → (Terraform SA) → Add service account token** (verified against Grafana docs; multiple tokens per SA supported for full overlap). Avoid rotating right at 06:17 UTC when the daily drift cron runs.
5. **Where the new value goes:** Update `password` in the 1Password item read at `terraform/grafana/providers.tf:39-42` (keep `url` untouched), then restart 1Password Connect.
6. **Proof it works:** Manually trigger `.github/workflows/terraform-grafana-drift.yml` via **`workflow_dispatch`** (plan-only, requires no PR); confirm green run with no drift and no `error` issue opened.
7. **Order and blast radius:** Wave 1 (fastest quick win). Low blast radius (Terraform & drift check only; live dashboards and alerts keep running).
8. **Done = revoke the old one:** Delete the old token on the Service Account page in Grafana UI and confirm it no longer appears in active tokens (revocation is immediate; if also testing `401` against `/api/org`, feed the authorization header via stdin per *Handling a Credential Safely*).

### 18. Proxmox API Tokens — 3 Active Hosts (`rabbit`, `gozzi`, `hpelvisor`)
1. **What & ticket:** Proxmox VE API tokens (`user@realm!tokenid=secret`) for the PSP (`rabbit`) and BIO (`gozzi`, `hpelvisor`) hypervisors (`CODE-138`, `CODE-182`). Formerly fetched via `data "external"` `setup-*.sh` wrappers (which wrote tokens into pre-breach HCP/S3 state); now read ephemerally via `ephemeral.onepassword_item.<host>.section` from each item's named **`Terraform`** section so tokens never enter current state.
2. **Where it is read:**
   - **PSP (`rabbit`):** `terraform/proxmox/rabbit/data.tf` (`ephemeral.onepassword_item.rabbit_01_psp` → `local.rabbit_01_psp_api_token` → `provider.tf`) AND `terraform/proxmox/runners/data.tf` (`ephemeral.onepassword_item.rabbit_01_psp` → `local.rabbit_01_psp_api_token` → `provider.tf`).
   - **BIO (`gozzi`):** `terraform/proxmox/gozzi-hpelvisor/data.tf` (`ephemeral.onepassword_item.gozzi_01_bio` → `local.gozzi_01_bio_api_token` → `provider.tf`).
   - **BIO (`gen8` / `hpelvisor`):** `terraform/proxmox/gozzi-hpelvisor/data.tf` (`ephemeral.onepassword_item.hpelvisor_bio` → `local.hpelvisor_bio_api_token` → `provider.tf`) AND `terraform/proxmox/runners/data.tf` (`ephemeral.onepassword_item.hpelvisor_bio` → `local.hpelvisor_bio_api_token` → `provider.tf`).
   Workflows: `.github/workflows/terraform-psp.yml` (`[self-hosted, PSP, terraform]`), `.github/workflows/terraform-bio.yml` (`[self-hosted, LGU, terraform]`), plus local hand-applied `terraform/proxmox/runners/`.
3. **All other consumers:** None in the repo read these 1Password `api_token` fields. Separate Proxmox credentials exist outside these items (audit and rotate separately if exposed): `monitoring@pve!exporter` (`ansible/pve-monitoring`, dedicated 1Password items `PVE_Monitoring_API_Token` (LUG cluster) and `PVE_Monitoring_API_Token_BGY` (BGY node, `mon-bgy`), field `password`; rotation requires running AWX template `pve-monitoring-check` followed by `pve-monitoring-apply --check-job <id> --confirm-apply`), `netbox-discover` tokens (`scripts/netbox-proxmox-ip-discover.py:11,17`), `scripts/proxmox-discover.py`, `.mcp.json:27-38` (`$PROXMOX_MCP_CONFIG_DIR` outside repo), and the Auth0 "Proxmox" OIDC realm secret.
4. **How to rotate at the vendor:** Proxmox cannot regenerate an existing token ID's secret; create a **new token ID** (e.g., `terraform-2612`) for full overlap (preserve CODE-141 `pveproxy`/journal logs and audit existing tokens via **Datacenter → Permissions → API Tokens** or `pveum user token list <user>` first). **Prefer the Proxmox Web UI** (**Datacenter → Permissions → API Tokens → Add**; mirror the old token's privilege separation and copy ACLs under **Datacenter → Permissions → Add → API Token Permission**) so the one-time secret is copied straight into 1Password without printing to terminal output. If using the CLI (`pveum user token add`), follow *Handling a Credential Safely* (private terminal, no transcript, history off, pipe JSON directly into 1Password without echoing). Tokens are cluster-wide in `/etc/pve/priv/token.cfg` if nodes are clustered, and independent of the root password.
5. **Where the new value goes:** Update field labelled **exactly `api_token`** inside the named **`Terraform`** section (`user@realm!newid=<secret>`) on that host's 1Password item (do not rename the section/label or edit `hostname`), then restart 1Password Connect.
6. **Proof it works:** One host at a time, confirm **`No changes`**:
   - PSP (`rabbit`): PR plan on `.github/workflows/terraform-psp.yml` **AND** local `terraform plan` in `terraform/proxmox/runners/`.
   - `gozzi`: PR plan on `.github/workflows/terraform-bio.yml`.
   - `hpelvisor` (`gen8`): PR plan on `.github/workflows/terraform-bio.yml` **AND** local `terraform plan` in `terraform/proxmox/runners/`.
   *(Note: running `terraform plan` in `terraform/proxmox/runners/` refreshes its local state file; securely delete old `.tfstate.backup` files holding prior tokens.)*
7. **Order and blast radius:** **Wave 0, freeze Proxmox merges during rotation, rotate API tokens BEFORE root passwords, one host at a time (`rabbit` → `gozzi` → `hpelvisor`).** Runners hold no Proxmox credentials themselves (only per-job `OP_TOKEN`), so rotating tokens cannot lock runners out. Rollback: restore prior `api_token` from 1Password history and restart Connect.
8. **Done = revoke the old one:** Run `pveum user token remove <user@realm> <oldid>`, confirm via `pveum user token list <user@realm>`, and re-run the proof plan.

### 19. Proxmox Host Root Passwords (`rabbit`, `gozzi`, `hpelvisor`, and `ec200`)
1. **What & ticket:** PAM `root` password on each Proxmox hypervisor (`CODE-138`), used by `bpg/proxmox` `ssh {}` (disk imports, cloud-init snippets — in CI no SSH agent key is loaded, so password auth is used) and break-glass Proxmox web UI (`root@pam`). **`ec200` is included** because even though `terraform/proxmox/ec200/` is being removed, its HCP workspace `proxmox-ec200` held `onepassword_item.ec200` username/password in pre-breach state.
2. **Where it is read:** Field `password` on each host's 1Password item:
   - PSP (`rabbit`): `terraform/proxmox/rabbit/provider.tf:22`, `terraform/proxmox/runners/provider.tf:21`.
   - `gozzi`: `terraform/proxmox/gozzi-hpelvisor/provider.tf:23`.
   - `hpelvisor` (`gen8`): `terraform/proxmox/gozzi-hpelvisor/provider.tf:47`, `terraform/proxmox/runners/provider.tf:43`.
   - `ec200`: formerly `terraform/proxmox/ec200/provider.tf:13,19` (removed in #2712, cited at pre-removal commit `c82f240b`; API login + SSH).
3. **All other consumers:** Break-glass Proxmox web UI (`root@pam`) and direct SSH password login. Ansible connects to Proxmox hosts with the operator's SSH key, not this password. Check outside the repo for manual scripts.
4. **How to rotate at the vendor:** **No overlap** (single PAM password per host, independent of API tokens and cluster SSH keys). Audit `/root/.ssh/authorized_keys` and `/etc/pve/priv/authorized_keys` first. With an **already-open root SSH session or physical/IPMI console** as safety net, run `passwd root` on each node (PAM is per-node even in a cluster). For `ec200`: rotate root password on the host if still powered on, or confirm host decommissioned and archive the item.
5. **Where the new value goes:** Generate and save the new password into field `password` of that host's 1Password item **first** (so 1Password history preserves the old one), then apply it with `passwd root` on the host, then restart 1Password Connect.
6. **Proof it works:** **CRITICAL: `terraform plan` CANNOT prove the root password** (plans use the API token only; SSH is only invoked on apply for disk imports/snippets, and `runners/provider.tf:7-11` warns broken SSH creates an empty VM). Prove each host manually: open a *new* SSH password login (`ssh -o PubkeyAuthentication=no root@<host>`) AND a Proxmox web UI `root@pam` login using the new password before closing your safety-net console session.
7. **Order and blast radius:** **Wave 0, after #18 API tokens, one host at a time.** Critical lock-out risk if `passwd` is mistyped without a second console open; never schedule a VM-image `apply` until SSH proof succeeds.
8. **Done = revoke the old one:** `passwd root` overwrites `/etc/shadow` immediately. Confirm SSH login with the old password is rejected (`Permission denied`). For `ec200`, delete HCP workspace `proxmox-ec200` under CODE-145.

### 20. Proxmox Guest SSH Public Key Items & `PUB_KEY` (Conditional)
1. **What & ticket:** Two 1Password SSH **public** key items (`ssh_public_key`, `ssh_public_key_new`) plus GitHub secret `PUB_KEY` (`CODE-138`). **Public keys are not secrets** — rotate **only** if a corresponding *private* key was stored where exposed Connect tokens or SOPS keys could reach it.
2. **Where it is read:**
   - 1P items read at `terraform/proxmox/rabbit/data.tf:10-18`, `terraform/proxmox/gozzi-hpelvisor/data.tf:15-23`, `terraform/proxmox/runners/data.tf:15-23` (and formerly `terraform/proxmox/ec200/data.tf:10-18` at `c82f240b`) (`note_value`).
   - GitHub secret `PUB_KEY`: `.github/workflows/terraform.yml:52` (`hcloud_ssh_key.default`), `terraform-psp.yml:52`, `terraform-bio.yml:52` (3 active workflows — do **not** delete casually; `terraform-mxp.yml` was removed in #2712).
3. **All other consumers:** `ansible/seaweedfs/bootstrap.yml:19-33` (injects both 1P public keys for the `ansible` user), plus cloud-init / LXC `authorized_keys` on all Proxmox VMs (8 on `rabbit`, generated VMs on `gozzi-hpelvisor`, 4 runner VMs in `runners.tf`), LXCs, and the Hetzner server.
4. **How to rotate at the vendor:** Generate a new `ed25519` keypair offline.
5. **Where the new value goes:** **Order matters:** (a) deploy the new public key and remove the compromised public key on existing guests via Ansible first (cloud-init and LXC `ignore_changes` do not retro-apply); (b) update the compromised slot in 1Password (`note_value`) keeping the second slot valid throughout; (c) update `PUB_KEY` only if that keypair's private half was exposed.
6. **Proof it works:** Run `terraform plan` on all three active Proxmox stacks (`rabbit`, `gozzi-hpelvisor`, `runners`) and `hetzner` **before merging**. **Gotcha (`docs/proxmox-modules-cloud-init-handoff-plan.md:74-93`):** changing `initialization` SSH keys on existing VMs can plan a replacement blocked by `prevent_destroy` (freezing applies, including runners) — stop and handle `ignore_changes` in the module if any replace appears.
7. **Order and blast radius:** Wave 4 (conditional). High blast radius if done out of order (SSH lock-out or `prevent_destroy` deadlock).
8. **Done = revoke the old one:** Confirm SSH login with the old private key is rejected on every guest and host.

---

## CODE-140 — Portainer App Secrets, Shared LXC Password & Slack Webhooks (P1)

All 7 `Portainer-Stack-*` items are read via `data.onepassword_item.stack_env` (`terraform/portainer/stacks.tf:155-160`) and written into `portainer_stack.this` `env {}` blocks, so every listed `env_vars` secret (plus every other field on those items per Rule 6) lived in plaintext in pre-breach HCP state (`terraform/CLAUDE.md:66`). **Every Portainer `env_item` rotation requires `terraform apply` in `terraform/portainer/`** after restarting 1Password Connect — Portainer does not poll 1Password.

### 21. Portainer Bareos Secrets (`env-6/bareos` and `env-8/bareos`)
1. **What & ticket:** Application, DB, S3, and Slack secrets for both Bareos backup stacks (`CODE-140`).
2. **Where it is read:** `terraform/portainer/stacks.tf:21-36` (`env-8/bareos`, item `Portainer-Stack-env8-bareos`) and `stacks.tf:37-52` (`env-6/bareos`, item `Portainer-Stack-env6-bareos`).
   - Secret `env_vars`: `BAREOS_FD_PASSWORD`, `BAREOS_SD_PASSWORD`, `BAREOS_WEBUI_PASSWORD`, `DB_ADMIN_PASSWORD`, `DB_PASSWORD`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `SLACK_WEBHOOK_URL` (non-secret: `DB_ADMIN_USER`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** Zero other repo files reference these item titles, **but check live value overlaps in private repo `infra-cd-docker` before revoking:**
   - `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY`: check whether they point to `env-7/minio`, `env-7/seaweedfs`, AWS S3, or Backblaze B2 (if `env-7` NAS, rotate in lockstep during the NAS window!).
   - `SLACK_WEBHOOK_URL`: check whether it shares the `#infrastructure` webhook (entry #26).
   - `BAREOS_FD_PASSWORD`/`BAREOS_SD_PASSWORD`: check external Bareos File Daemons / clients (rotating only the stack breaks remote backup clients) and whether persisted Bareos config files in Docker volumes ignore env vars after first boot.
4. **How to rotate at the vendor:**
   - **DB passwords (`DB_ADMIN_PASSWORD`, `DB_PASSWORD`) — CRITICAL `initdb` pitfall:** Postgres/MySQL containers only read DB password env vars on initial empty-volume `initdb`. Back up the DB volume, then update both DB user passwords inside an interactive DB session with history disabled (`PSQL_HISTORY=/dev/null` + `\password` for Postgres, or `MYSQL_HISTFILE=/dev/null` for MySQL — per *Handling a Credential Safely*, never inline on the shell command line), **before** updating 1Password and running `terraform apply`.
   - **S3 keys:** Create a second key on the target S3 service (AWS IAM / B2 / MinIO / SeaweedFS) for overlap, switch via 1P + `terraform apply`, then revoke old key.
   - **Bareos FD/SD/WebUI:** Update persisted Bareos configs and any external clients in lockstep with the 1P env vars.
   - **Slack:** Coordinate with entry #26.
5. **Where the new value goes:** Update the matching section fields in `Portainer-Stack-env6-bareos` / `Portainer-Stack-env8-bareos`, restart 1Password Connect, and run `terraform apply` in `terraform/portainer/` (one stack at a time).
6. **Proof it works:** Clean post-apply drift check in `terraform-portainer.yml`; log into Bareos WebUI with the new password; run a test Bareos backup/status job verifying DB auth, SD/FD handshake, S3 write, and Slack notification.
7. **Order and blast radius:** Wave 3 (do `env-6/bareos` and `env-8/bareos` separately, outside scheduled nightly backup windows). High blast radius if DB `ALTER USER` or remote clients are skipped.
8. **Done = revoke the old one:** Revoke the old S3 key at the storage backend, verify old WebUI/DB passwords fail, and remove old Slack webhook under #26.

### 22. Portainer `env-6/n8n` Database Passwords
1. **What & ticket:** PostgreSQL admin and application user passwords for `n8n` (`CODE-140`).
2. **Where it is read:** `terraform/portainer/stacks.tf:109-120` (item `Portainer-Stack-env6-n8n`). Secret `env_vars`: `POSTGRES_PASSWORD`, `POSTGRES_NON_ROOT_PASSWORD` (non-secret: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_NON_ROOT_USER`). Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** None found in the repo. Check `infra-cd-docker` compose for any sidecar reading these env vars.
4. **How to rotate at the vendor:** **CRITICAL `initdb` pitfall:** Back up the `n8n` Postgres volume (`terraform/CLAUDE.md:70`), then open an interactive `psql` session inside the running Postgres container with history disabled (`PSQL_HISTORY=/dev/null`, per *Handling a Credential Safely*) and run `\password <admin>` and `\password <non_root>` (prompts without echoing; never put passwords inline in shell or SQL history). (Changing only 1Password + `terraform apply` breaks `n8n` DB login immediately because Postgres ignores `POSTGRES_PASSWORD` on an initialized data dir.)
5. **Where the new value goes:** Update `POSTGRES_PASSWORD` and `POSTGRES_NON_ROOT_PASSWORD` in `Portainer-Stack-env6-n8n`, restart 1Password Connect, and run `terraform apply` in `terraform/portainer/`.
6. **Proof it works:** Clean post-apply drift check; confirm `n8n` container starts healthy, connects to Postgres cleanly, and runs a workflow.
7. **Order and blast radius:** Wave 3 (brief `n8n` downtime between changing the DB passwords and the `terraform apply` redeploy). Rollback: restore the old passwords interactively via `\password` (history disabled) + revert 1Password item + apply.
8. **Done = revoke the old one:** `\password` immediately invalidates the old Postgres passwords. Confirm interactive `psql` auth (prompted, never inline) with the old passwords fails.

### 23. Portainer `env-7` NAS Stack Secrets (`minio`, `seaweedfs`, `acme-nas-certificate`)
1. **What & ticket:** Three NAS-hosted Portainer stack credential sets (`CODE-140`):
   - `env-7/minio` (`stacks.tf:76-84`, item `Portainer-Stack-env7-minio`): `MINIO_ROOT_PASSWORD` (non-secret: `MINIO_ROOT_USER`).
   - `env-7/seaweedfs` (`stacks.tf:85-94`, item `Portainer-Stack-env7-seaweedfs`): `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `SEAWEEDFS_ADMIN_PASSWORD`.
   - `env-7/acme-nas-certificate` (`stacks.tf:95-108`, item `Portainer-Stack-env7-acme-nas-certificate`): `CF_Token`, `SYNO_PASSWORD` (non-secret: `CF_Email`, `SYNO_CERTIFICATE`, `SYNO_HOSTNAME_FQDN`, `SYNO_HOSTNAME_IP`, `SYNO_USERNAME`).
2. **Where it is read:** `terraform/portainer/stacks.tf:76-108,155-160`. Workflow: `.github/workflows/terraform-portainer.yml`.
3. **All other consumers:** Zero other repo references to these item titles, **but verify live consumers outside the repo before rotating:**
   - `env-7/minio` and `env-7/seaweedfs` run side-by-side during S3 client migration (`terraform/CLAUDE.md:79`, distinct from `kubenuc`'s Helm SeaweedFS and `ansible/seaweedfs`); audit every S3 backup client (including Bareos #21 and NAS/host scripts) pointing at `env-7` so clients are updated in lockstep.
   - `acme-nas-certificate` `CF_Token`: confirm in Cloudflare whether it is a dedicated DNS-01 token or shared with another consumer.
4. **How to rotate at the vendor:**
   - **`env-7/minio`:** MinIO supports rotating `MINIO_ROOT_PASSWORD` via `MINIO_ROOT_PASSWORD_OLD` (or updating the env var if no persisted KMS/IAM mismatch — verify MinIO's persisted credentials behavior on restart first). **CRITICAL (`terraform/CLAUDE.md:79`):** MinIO's container image no longer exists on any registry — **never prune Docker images on `env-7` or enable `pull_image`.**
   - **`env-7/seaweedfs`:** Generate new `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `SEAWEEDFS_ADMIN_PASSWORD` (check `infra-cd-docker` whether `weed mini` loads them fresh from env on restart or persists an `s3.json` in its volume).
   - **`env-7/acme-nas-certificate`:** Create a new Cloudflare API token (`Zone:DNS:Edit` for the NAS certificate zone — overlap supported), and change the Synology DSM user's password in DSM → **Control Panel → User & Group** (keep an admin DSM session open).
5. **Where the new value goes:** Update section fields in each `Portainer-Stack-env7-*` item, restart 1Password Connect, and run `terraform apply` in `terraform/portainer/` **strictly inside the NAS power window**.
6. **Proof it works:** Clean post-apply drift check; test MinIO console + S3 client access; test SeaweedFS Admin UI + S3 access; trigger an `acme.sh` dry-run/renewal test on `acme-nas-certificate` verifying both Cloudflare DNS-01 and Synology DSM certificate deploy.
7. **Order and blast radius:** **Wave 3 — WEEKEND WINDOW ONLY (`terraform/CLAUDE.md:75`): `env-7` (NAS) is powered on only Friday ~21:00 to Monday 10:00 local (08:00 UTC).** Applying outside this window fails with API 502 and leaves persistent post-apply drift red; **never start within the last hour before Monday 10:00 local** (mid-deploy shutdown leaves stacks in failed status 4). Rotate one stack at a time.
8. **Done = revoke the old one:** Delete the old Cloudflare `CF_Token` in Cloudflare dashboard; confirm old MinIO, SeaweedFS, and Synology DSM passwords are rejected.

### 24. Portainer `env-6/grafana-unifi` Unused `password` Field
1. **What & ticket:** Unused `password` field still exported into `env-6/grafana-unifi` (`CODE-140`, documented as a zero-diff refactor leftover at `terraform/CLAUDE.md:77`). **Because it was in HCP state, treat its value as exposed.**
2. **Where it is read:** `terraform/portainer/stacks.tf:61-70` (item `Portainer-Stack-env6-grafana-unifi`, `env_vars` includes `password`; the other two vars `SELFHOSTED_LOGS_HOST`/`SELFHOSTED_METRICS_HOST` are hostnames).
3. **All other consumers:** None in `env-6/grafana-unifi` compose, **but inspect the field value in 1Password** — it likely authenticates an upstream UniFi controller account or another service outside this repo.
4. **How to rotate at the vendor:** Identify what account/service the exposed `password` belongs to (likely UniFi) and **rotate that password at the source first** if the account is still active.
5. **Where the new value goes:** Open a small PR removing `"password"` from `env_vars` at `terraform/portainer/stacks.tf:68` (expect 1 in-place stack update / redeploy), merge and apply, then delete the `password` field from `Portainer-Stack-env6-grafana-unifi` in 1Password.
6. **Proof it works:** Clean post-apply drift check in `terraform-portainer.yml`, healthy `grafana-unifi` container on `env-6`, and confirmation that the old password no longer works at the upstream service.
7. **Order and blast radius:** Wave 1. Low–Medium blast radius (single stack redeploy + upstream account password change if active).
8. **Done = revoke the old one:** Upstream password rotated (or account confirmed deleted), and field deleted from both `stacks.tf` `env_vars` and the 1Password item.

### 25. Shared LXC Root Password (`lxc_access`)
1. **What & ticket:** Shared root password injected into Proxmox LXC containers at creation time (`CODE-140`).
2. **Where it is read:** The item read at `terraform/proxmox/rabbit/data.tf:29-32` (10 LXCs across `lxc.tf`, `netbird-lxc.tf:65`, `seaweedfs-lxc.tf:34`), `terraform/proxmox/gozzi-hpelvisor/data.tf:38-41` (7 LXCs across `hpelvisor-generated.tf`, `monitoring-lxc.tf:35`, `pbs-gen8-lxc.tf:59`, `pbs-gen9-lxc.tf:46`, `seaweedfs-lxc.tf:36`, `teleport-lxc.tf:42`), and formerly `terraform/proxmox/ec200/data.tf:25-28` (removed in #2712, cited at `c82f240b`; 0 active LXCs). Field `password`.
3. **All other consumers:** Zero Proxmox VMs and zero Ansible playbooks read `lxc_access`. Live impact is on the **17 declared LXCs** (8 declared `started = true`: `rabbit` VMIDs `800, 804, 807, 808, 809` and `gozzi-hpelvisor` VMIDs `700, 704, 705`; 9 declared `started = false`: `rabbit` `801, 802, 803, 805, 806` and `gozzi-hpelvisor` `400, 401, 701, 801`) — definitely set on the 4 Terraform-created LXCs (`808, 809, 704, 801`) and potentially on any of the 13 adopted LXCs.
4. **How to rotate at the vendor (CRITICAL Terraform behavior):** `terraform-proxmox-lxc` hardcodes `lifecycle { ignore_changes = [initialization[0].user_account] }` (because `user_account` is ForceNew), so **updating 1Password produces ZERO Terraform diffs and NEVER updates existing LXCs.** Also, `pct set` has no `--password` flag on existing containers. Rotate out-of-band:
   - First confirm SSH key access (`ssh_public_key`/`ssh_public_key_new`) and Proxmox host `pct` access.
   - **Running LXCs (8):** On each Proxmox host run `pct exec <vmid> -- chpasswd` (feeding `root:<new-or-unique>` via non-logged stdin per *Handling a Credential Safely*) OR `pct exec <vmid> -- passwd -l root` (locks password auth while keeping SSH keys and `pct enter` working — preferred where root password login is unneeded), or an ad-hoc Ansible `ansible.builtin.user` task with `no_log: true`.
   - **Stopped LXCs (9):** Either decommission permanently unused containers, or rotate without booting via `pct mount <vmid>` → `chroot /var/lib/lxc/<vmid>/rootfs chpasswd` (or `passwd -l root`) → `pct unmount <vmid>`.
5. **Where the new value goes:** Update field `password` on the `lxc_access` 1Password item (for future newly created LXCs only) and restart 1Password Connect.
6. **Proof it works:** Verify SSH key login still works on every running LXC, verify root password login with the old password fails (or is locked), and run PR plans on `terraform-psp.yml` and `terraform-bio.yml` confirming **`No changes`** (0 replaces).
7. **Order and blast radius:** Wave 3 (rotate per LXC; never alters `authorized_keys` or `sshd_config`). Medium blast radius if done carelessly without verifying SSH key access first.
8. **Done = revoke the old one:** `chpasswd` / `passwd -l root` immediately invalidates the old hash in each LXC's `/etc/shadow`.

### 26. Slack Incoming Webhooks (All 10 Consumers)
1. **What & ticket:** Slack incoming webhook URL(s) exposed via `terraform/grafana` (`grafana_apps_notifications_receiver_v1beta1.infra_slack`, migrated from deprecated `grafana_contact_point.infra_slack` in `CODE-189`) and `terraform/portainer` (`Portainer-Stack-env{6,8}-bareos`) HCP state (`CODE-140`).
2. **Where it is read (in Terraform):**
   - `terraform/grafana/alerting.tf:44-80`: item read at `alerting.tf:44` (title `slack-url`, field `hostname` / `address`) → `grafana_apps_notifications_receiver_v1beta1.infra_slack` (7 rule groups, 16 alert rules). Caveat (`terraform/CLAUDE.md:112`): `.hostname` is not schema-marked sensitive by the 1P provider and `spec.slack_v1` has no `*_wo` attributes in `grafana/grafana` v5.3.0; keep wired directly into sensitive `spec.slack_v1.url`.
   - `terraform/portainer/stacks.tf:34,50`: `Portainer-Stack-env8-bareos` and `Portainer-Stack-env6-bareos` (`SLACK_WEBHOOK_URL`).
3. **All other consumers (complete repo-wide sweep — 10 total consumers across 4 groups):**
   - **Group A — Dedicated per-consumer items (split from shared `slack-url` in CODE-165; 5 consumers):**
     1. Grafana Cloud (`terraform/grafana/alerting.tf:44-80`, keeps item `slack-url`, field `hostname` / `address`).
     2. Graylog mail alerting (`ansible/graylog-alerting/group_vars/graylog_alerting.yml:13-18`, `playbook.yml:51-57`, `tasks/main.yml:112-187`, dedicated item `slack-url-graylog`, field `address`, notification `MailAlertsSlack`). **Gotcha (`tasks/main.yml:142-157`):** Graylog masks `webhook_url` on GET, so normal playbook runs skip updating it — **must run with `-e graylog_alerting_update_webhook=true`**.
     3. FluxCD on `kubenuc` (`clusters/kubenuc/apps/fluxcd/secrets/slack-secret.yml:4-7`, item `slack-url-flux-kubenuc` → K8s Secret `slack-url` → `notifications.yaml`).
     4. FluxCD on `k8s-vms-daniele` (`clusters/k8s-vms-daniele/apps/fluxcd/secrets/slack-secret.yml:4-7`, item `slack-url-flux-k8s-vms-daniele` → K8s Secret `slack-url` → `notifications.yaml`).
     5. FluxCD on `k3s-rabbit` (`clusters/k3s-rabbit/apps/fluxcd/secrets/slack-secret.yml:4-7`, item `slack-url-flux-k3s-rabbit` → K8s Secret `slack-url` → `notifications.yaml`).
   - **Group B — Falcosidekick (2 per-cluster items, field `slack-webhook-url`; verified distinct 2026-12-18):**
     6. `kubenuc` (`clusters/kubenuc/apps/falco/secrets/falcosidekick-credentials.yml:4-7`, item `Falcosidekick_kubenuc` → `manifests/release.yml:33-37,176-177`).
     7. `k8s-vms-daniele` (`clusters/k8s-vms-daniele/apps/falco/secrets/falcosidekick-credentials.yml:4-7`, item `Falcosidekick_k8s-vms-daniele` → `manifests/release.yml:33-37,106-107`).
     - **Gotcha:** Injected via Flux `HelmRelease` `valuesFrom` (no Reloader on `falco`); after 1P Operator syncs the Secret, you **must** run `flux reconcile hr falco -n falco --force` and verify `falco-falcosidekick` pod restart.
   - **Group C — Portainer Bareos (2 items; verified distinct 2026-12-18):**
     8. `env-6/bareos` (`Portainer-Stack-env6-bareos` `SLACK_WEBHOOK_URL`).
     9. `env-8/bareos` (`Portainer-Stack-env8-bareos` `SLACK_WEBHOOK_URL`).
   - **Group D — Out-of-band AWX UI:**
     10. AWX notification template `Slack-Notifications` (referenced at `ansible/awx-zabbix-bootstrap/playbook.yml:32,86`, `tasks/main.yml:363,425,479,540`; managed in AWX UI, not provisioned by git).
   - *(Ruled out: Alertmanager is not deployed; BetterStack bridge uses BetterStack API v2; GitHub Actions workflows have 0 Slack webhooks.)*
4. **How to rotate at the vendor:** In the **Slack App management console** → **Incoming Webhooks → Add New Webhook to Workspace** targeting the same channel (verified against Slack docs — modern Slack Apps allow **multiple concurrent webhook URLs** to the same channel for full overlap; each consumer now has its own dedicated URL and 1Password item). If using a legacy custom integration (no dual URL), create a modern Slack App Incoming Webhook for the channel first, migrate the consumer, then delete the legacy integration.
5. **Where the new value goes (rotate per consumer independently before deleting its old URL):**
   1. Update that consumer's dedicated 1Password item (`slack-url` for Grafana, `slack-url-graylog` for Graylog, `slack-url-flux-{kubenuc,k8s-vms-daniele,k3s-rabbit}` for FluxCD, `Falcosidekick_{kubenuc,k8s-vms-daniele}`, or `Portainer-Stack-env{6,8}-bareos` `SLACK_WEBHOOK_URL`).
   2. Restart 1Password Connect (required for Terraform `terraform/grafana` and `terraform/portainer`).
   3. **Grafana:** `terraform apply` in `terraform/grafana/` (daily `terraform-grafana-drift.yml` reports drift until applied).
   4. **Graylog:** `ansible-playbook -i inventory.yml playbook.yml -e graylog_alerting_update_webhook=true` in `ansible/graylog-alerting/`.
   5. **FluxCD (per cluster):** wait for 1P Operator sync (~10m) and verify `Secret/slack-url` `resourceVersion` bumps in `flux-system` (`notification-controller` reads dynamically, no restart needed).
   6. **Falco (per cluster):** after Secret sync, run `flux reconcile hr falco -n falco --force` and confirm `deploy/falco-falcosidekick` rolled.
   7. **Portainer Bareos:** `terraform apply` in `terraform/portainer/`.
   8. **AWX UI:** Administration → Notifications → `Slack-Notifications` → update webhook URL.
6. **Proof it works:** Trigger a test notification from the rotated consumer (Grafana UI → Contact points → `infra-slack` → Test; Graylog UI → `MailAlertsSlack` → Execute Test Notification; FluxCD event; Falcosidekick startup log + benign test warning; Bareos test notification; AWX UI → Test) and verify the message arrives in Slack.
7. **Order and blast radius:** Wave 3 / CODE-165 Wave 1A. Low blast radius per consumer now that webhooks are split; zero downtime with modern Slack App overlap.
8. **Done = revoke the old one:** In the **Slack App management console** → **Incoming Webhooks**, click the Trash icon on the old webhook URL (revocation is immediate) and confirm it no longer appears under *Webhook URLs for Your Workspace* (if also verifying `404`/`410` via CLI, read the URL from stdin per *Handling a Credential Safely* rather than inline on the command line).

---

## Reference — Already Done / Out-of-HCP Related Credentials

### Already Done / Tracked Elsewhere
- **`OP_TOKEN` (Terraform CI 1Password Connect token — CODE-136):** Replaced in `terraform-prod` behind required reviewer and old token revoked on 2026-12-13 (see section 3 of `docs/code139-owner-checklist.md`); stripped from `validate-{kubenuc,k8s-vms}.yml`. Full Connect server replacements on production clusters are tracked under **CODE-136** and `docs/sops-rekey-clusters-runbook.md`.
- **`TF_API_TOKEN` (HCP Terraform token):** Delete when the HCP Terraform organization and retired workspaces are decommissioned under **CODE-145**.
- **SOPS age keys (CODE-139):** All 12 active Terraform SOPS keys are rotated and retired in `.sops-retired-recipients`, and `proxmox-ec200` was removed and retired in #2712/#2713.

### Related Non-HCP Credentials Found During Repo Sweep (Not in HCP State, Audit Separately)
These credentials were **not** stored in HCP Terraform state, but surfaced during the repo-wide audit and should be checked if old runners or Connect tokens could have reached them:
- **Cloudflare R2 backend keys (`CF_R2_ACCESS_KEY_ID`, `CF_R2_SECRET_ACCESS_KEY`, `CF_R2_URL`):** GitHub secrets used by `.github/workflows/terraform-netbox.yml:46-48` — verify they live strictly in `terraform-prod` and rotate if old runners had access.
- **K8s Cloudflare tokens (`Cloudflare_kubenuc`, `Cloudflare_k8s-vms-daniele`, `cloudflare-tunnel-kubenuc`, `cloudflare-tunnel-prod-k3s`, out-of-band `cert-manager` `cloudflare-api-token-secret`):** Rotate under CODE-136/137 if Connect exposure requires it (note `external-dns` / `cloudflared` pod restart / Reloader requirements).
- **Non-Terraform Proxmox tokens:** `monitoring@pve!exporter` (`ansible/pve-monitoring`, dedicated 1Password items `PVE_Monitoring_API_Token` (LUG cluster) and `PVE_Monitoring_API_Token_BGY` (BGY node, `mon-bgy`), field `password`; rotation requires running AWX template `pve-monitoring-check` followed by `pve-monitoring-apply --check-job <id> --confirm-apply`), `netbox-discover` (`scripts/netbox-proxmox-ip-discover.py`), Proxmox MCP tokens (`$PROXMOX_MCP_CONFIG_DIR`), and the Auth0 "Proxmox" OIDC realm secret.
- **Non-Terraform Grafana tokens:** `.mcp.json` `GRAFANA_API_KEY`, `Grafana_Cloud_{kubenuc,k8s-vms-daniele}` Alloy tokens, `Grafana_Cloud_pve_netmon` (`ansible/pve-host-netmon`, metrics-write-only; rotation requires running AWX template `pve-host-netmon-apply`), and `Grafana_Cloud_pve_monitoring` (`ansible/pve-monitoring`, metrics-write-only; rotation requires running AWX template `pve-monitoring-check` followed by `pve-monitoring-apply --check-job <id> --confirm-apply`).

---

## Rotation Readiness & Operations (CODE-166)

### Jira Cutover Ledger Template

Record one row per rotated credential in the Jira ticket (no secret values, FQDNs, or UUIDs). Splitting `approval_requested` → `approved` from `approved` → `proof_complete` separates reviewer/queue wait time from actual execution time:

| Field | Value |
|---|---|
| Credential / Ticket | `<name> (CODE-XXX)` |
| `ready` | `<YYYY-MM-DDTHH:MMZ>` (new credential staged & pre-checks passed) |
| `approval_requested` | `<YYYY-MM-DDTHH:MMZ>` (PR opened or `terraform-prod` approval waiting) |
| `approved` | `<YYYY-MM-DDTHH:MMZ>` (reviewer approval clicked) |
| `proof_complete` | `<YYYY-MM-DDTHH:MMZ>` (all consumers verified on new credential) |
| `revoked` | `<YYYY-MM-DDTHH:MMZ>` (old credential deactivated/deleted) |
| Evidence links | `<PR URL(s)>, <CI run URL(s)>, <console audit log ref>` |

### Agent Handoff Standard

When delegating or coordinating a rotation step across agents:

- Every handoff message includes: **revision SHA**, **expected result**, **next owner action**, and **report path**.
- Use event-driven wakeup or bounded polls — never unbounded polling loops.
- Run a quick message-delivery test between coordinating agents **before** starting a live cutover window.

### Annual Tabletop Drill

Once per year (**not** quarterly), run a **30-minute** tabletop drill walking one low-impact credential rotation end-to-end from this checklist (including break-glass assumptions from [`docs/break-glass-runbook.md`](break-glass-runbook.md)). Capture any stale steps or missing proofs in a small PR updating the checklist/runbooks.

### CI Capacity Note

Only the `PSP` runner pool (`[self-hosted, PSP, terraform]`) supports x86-64-v3 provider builds, so nearly all Terraform stacks queue on that single pool (only `terraform-bio.yml` uses `LGU`). Batching plan-only proofs via `workflow_dispatch` helps more than adding a second runner; revisit adding capacity only if queues stay persistently long.

### Explicit Non-Goals (CODE-166)

- **No universal rotation service**
- **No auto-revocation on a green job**
- **No blanket restarts**
- **No rewriting git history**
- **No second permanent state backend**

---

## Verified vs Not Verified

### Verified (Repo Inspection & Vendor Documentation)
- Every `data "onepassword_item"`, `data "external"`, `provider`, `variable`, `secrets.*`, and state-storing resource across all 19 root Terraform stacks (including `terraform/state-bootstrap` and `terraform/proxmox/runners`, plus `terraform/proxmox/ec200` at pre-removal commit `c82f240b`) and all 15 `.github/workflows/terraform*.yml` files on `origin/main` (`9fda76c8`).
- Zero `random_*`, `tls_*`, `aws_iam_access_key`, `cloudflare_zero_trust_tunnel_cloudflared`, `authentik_token`, or `auth0_client_credentials` resources exist in any **root** Terraform module in this repo; `authentik_certificate_key_pair.self_signed` sets `fetch_key = false`.
- `authentik_provider_oauth2.{harbor,pangolin}` imported computed `client_secret`s into pre-breach HCP state; `netbird` is `public`.
- `terraform/proxmox/{rabbit,gozzi-hpelvisor,runners}` previously used `setup-*.sh` `data "external"` scripts (emitting `api_token` into pre-breach state); `CODE-182` removed those scripts and switched to ephemeral reads from each item's named `Terraform` section.
- `terraform-proxmox-lxc` hardcodes `ignore_changes = [initialization[0].user_account]` (updating `lxc_access` causes zero Terraform diffs and leaves existing LXCs untouched); `pct set` has no `--password` option on existing containers.
- `ansible/awx-zabbix-bootstrap` defaults `zabbix_awx_update_secrets` to `false`; `ansible/graylog-alerting` requires `-e graylog_alerting_update_webhook=true`; Falco injects `falcosidekick-credentials` via `HelmRelease` `valuesFrom` (needs `flux reconcile hr falco`).
- `PUB_KEY` is actively used by 3 active workflows (`terraform.yml`, `terraform-psp.yml`, `terraform-bio.yml`) and is a public key only.
- Vendor overlap capabilities verified from current official documentation: Hetzner (multiple tokens), OCI (max 3 keys/user, fingerprint-bound), Backblaze B2 (multiple standard keys), Cloudflare API tokens (new token = overlap; Roll = immediate revoke), Cloudflare Access Service Token (native 1h–30d grace period), Auth0 M2M (rotate = immediate revoke, 24h issued JWT tail), Authentik (multiple tokens, non-expiring), Portainer (multiple tokens per user), Harbor (Refresh secret = immediate; new robot = overlap), Docker Hub & GitHub fine-grained PATs (multiple tokens), NetBox (multiple tokens), Grafana Cloud SA (multiple tokens), Slack modern App Incoming Webhooks (multiple URLs per channel).

### Not Verified (Requires Owner Check in Consoles / 1Password / External Repos)
- **External Terraform modules:** `dark-vex/terraform-cloudflare-tunnel`, `dark-vex/terraform-cloudflare-dns`, and `dark-vex/terraform-hetzner-server` were not inspected for generated-secret resources (`cloudflare-tunnel` accepts an existing `tunnel_id`, so a tunnel secret is unlikely, but confirm in the module repos if needed).
- **Extra fields on exposed 1Password items (Rule 6):** Because `data "onepassword_item"` dumps every field/note/attachment into state, any unreferenced fields on the exposed items must be inspected in 1Password and rotated if they hold credentials.
- **Live value sharing across separate 1Password items:**
  - Whether `velero-cloud-credentials` holds the same Backblaze B2 `keyID` as `"Backblaze Nextcloud-Fastnetserv bucket"`, and what exact capabilities each B2 key has.
  - Whether `Portainer-Stack-env{6,8}-bareos` `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY` target `env-7/minio`, `env-7/seaweedfs`, AWS S3, or Backblaze B2 (requires checking private repo `infra-cd-docker`).
  - Whether `Portainer-Stack-env{6,8}-bareos` `SLACK_WEBHOOK_URL`, `Falcosidekick_*`, and AWX `Slack-Notifications` hold the same webhook URL as `slack-url` (and whether the Slack webhook is a modern App or legacy integration).
  - Whether `Portainer-Stack-env7-acme-nas-certificate` `CF_Token` or the out-of-band `cert-manager` `cloudflare-api-token-secret` share a token with `CLOUDFLARE_API_TOKEN` or `Cloudflare_*`.
  - Whether the operator's shell `NETBOX_TOKEN` (`.mcp.json`, `docker/agents`, Ansible) is the same token as `"NetBox API token"`.
  - Whether `"Portainer-Registry-DockerHub"` currently holds a PAT or the Docker Hub account password.
- **Hostbrr reseller UI:** Whether Hostbrr's customer portal exposes self-service VirtFusion API token management or requires a support ticket.
- **NetBox v2 token compatibility:** Whether `e-breuninger/netbox ~> 6.0` sends `Authorization: Bearer` for v2 `nbt_` tokens without error (verify with a local `terraform plan` before deleting the old token).
- **Private repo `infra-cd-docker` & live containers:** Whether Bareos/SeaweedFS/MinIO persist credentials into volume config files after initial boot, and which external clients connect to Bareos FD/SD or `env-7` MinIO/SeaweedFS.
- **External consumers outside this repo:** Local laptop scripts, `~/.oci/config`, `hcloud` CLI contexts, `$PROXMOX_MCP_CONFIG_DIR`, `ec200` physical host power state, and any out-of-band IAM users/keys.
- **SSH private key exposure:** Whether the private halves corresponding to `ssh_public_key`, `ssh_public_key_new`, or `PUB_KEY` were ever stored where exposed Connect tokens or SOPS keys could read them.
