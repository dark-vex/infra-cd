# Authentik Terraform Stack (`terraform/authentik`)

Manages the live Authentik SSO configuration for this repository's four custom application/provider pairs (`Harbor`, `Netbird`, `Pangolin`, and `Wiz`) on `kubenuc`.

See [`terraform/CLAUDE.md`](../CLAUDE.md) for stack-wide operational gotchas (Connect caching, count-only CI output, `distinct()` on `allowed_redirect_uris`, and blueprint ownership) and [`docs/credential-rotation-checklist.md`](../../docs/credential-rotation-checklist.md) entry #9 for API token rotation.

---

## Why Bootstrap Identity Stays Unmanaged

Terraform authenticates to Authentik using the dedicated 1Password item `"Authentik Terraform"` read via `ephemeral "onepassword_item" "authentik"` (`data.tf`).

The following bootstrap objects are **deliberately NOT managed by Terraform**:

- The dedicated Terraform service account user
- Its custom RBAC role (`terraform-ci`) and/or group membership
- Its API token

Keeping these outside state guarantees that a misconfigured RBAC or provider apply can never revoke Terraform's own access, and prevents the token from entering Terraform state.

Default blueprint-owned objects (flows, brand, stages, policies, default RBAC roles, and built-in property/scope mappings) are also unmanaged because Authentik blueprints re-apply on a schedule; only the flows, built-in property/scope mappings, and self-signed certificate pair listed below are referenced read-only via `data` blocks in `lookups.tf` (brand, stages, policies, and default RBAC roles are not referenced).

---

## Managed Resources & Data Sources

Verified against every `.tf` file in `terraform/authentik/`:

| File | Terraform Block | Count | Access Needed |
|---|---|---|---|
| `providers.tf` | `resource "authentik_provider_oauth2"` (`harbor`, `netbird`, `pangolin`) | 3 | Read/write |
| `providers.tf` | `resource "authentik_provider_saml"` (`wiz`) | 1 | Read/write |
| `applications.tf` | `resource "authentik_application"` (`harbor`, `netbird`, `pangolin`, `wiz`) | 4 | Read/write |
| `lookups.tf` | `data "authentik_flow"` (`default_authentication`, `default_provider_authorization_explicit_consent`, `default_provider_invalidation`) | 3 | Read-only |
| `lookups.tf` | `data "authentik_property_mapping_provider_scope" "oauth2"` (`for_each` keys: `authentik_api`, `email`, `offline_access`, `openid`, `profile`) | 5 | Read-only |
| `lookups.tf` | `data "authentik_property_mapping_provider_saml" "saml"` (`for_each` keys: `email`, `groups`, `ms-windowsaccountname`, `name`, `uid`, `upn`, `username`) | 7 | Read-only |
| `lookups.tf` | `data "authentik_certificate_key_pair" "self_signed"` (`fetch_key = false`, `fetch_certificate = false`) | 1 | Read-only (metadata only) |
| `data.tf` | `ephemeral "onepassword_item" "authentik"` | 1 | 1Password only (not Authentik RBAC) |
| `data.tf` | `data "sops_file" "authentik"` | 1 | Local age decryption only (not Authentik RBAC) |

---

## Least-Privilege RBAC Role Matrix (`terraform-ci`) — CODE-156

Replace `authentik Admins` on the Terraform service account with a dedicated role named `terraform-ci` holding only the global model permissions below.

### Initial Cutover Permissions

| Authentik App Label | Model | Permission Codenames | Scope | Justification |
|---|---|---|---|---|
| `authentik_providers_oauth2` | `oauth2provider` | `view_oauth2provider`, `add_oauth2provider`, `change_oauth2provider` | Read/create/update | Manages `authentik_provider_oauth2.{harbor,netbird,pangolin}` |
| `authentik_providers_saml` | `samlprovider` | `view_samlprovider`, `add_samlprovider`, `change_samlprovider` | Read/create/update | Manages `authentik_provider_saml.wiz` |
| `authentik_core` | `application` | `view_application`, `add_application`, `change_application` | Read/create/update | Manages `authentik_application.{harbor,netbird,pangolin,wiz}` |
| `authentik_flows` | `flow` | `view_flow` | Read-only | Looks up blueprint-owned flows in `lookups.tf` |
| `authentik_providers_oauth2` | `scopemapping` | `view_scopemapping` | Read-only | Looks up OAuth2 scope mappings in `lookups.tf` |
| `authentik_providers_saml` | `samlpropertymapping` | `view_samlpropertymapping` | Read-only | Looks up SAML property mappings in `lookups.tf` |
| `authentik_crypto` | `certificatekeypair` | `view_certificatekeypair` | Read-only (metadata only) | Looks up `self_signed` pair ID in `lookups.tf` (`fetch_key = false`, `fetch_certificate = false`) |

> **Scope & secret-visibility note:** Global model permissions apply to **every existing and future object** of the granted model types — not only the 8 Terraform-managed objects above. In addition, `change_oauth2provider` permits reading OAuth2 `client_secret` values on confidential providers. Removing `authentik Admins` still meaningfully narrows access (no admin, RBAC, user/group, token, blueprint, stage, policy, or certificate private-key access), but it is **model-scoped**, not strictly limited to the 8 managed objects. If tighter isolation is needed later, consider object-level permissions for existing objects (keeping `add_*` model-level only where creation via Terraform is needed).

**Proven by a live apply:** `change_oauth2provider` (2026-12-31). The other `change_*` and `add_*` pairs are still unproven.

### Optional `delete_*` Permissions (Omit at Initial Cutover)

All 8 managed resources currently declare `lifecycle { prevent_destroy = true }`. Because Terraform's `prevent_destroy` does **not** prevent direct deletion through the Authentik API, omit these three codenames during initial cutover and grant them temporarily only during a planned resource removal:

| Authentik App Label | Model | Permission Codenames |
|---|---|---|
| `authentik_providers_oauth2` | `oauth2provider` | `delete_oauth2provider` |
| `authentik_providers_saml` | `samlprovider` | `delete_samlprovider` |
| `authentik_core` | `application` | `delete_application` |

### Unproven Base-Model `view` Permissions (Do Not Grant Speculatively)

The Authentik HelmRelease (`clusters/kubenuc/apps/sso/manifests/release.yml`) tracks `2026.11.x`, while `.terraform.lock.hcl` pins provider `goauthentik/authentik` at `2026.8.3` (constraint `< 2026.12.0`). The provider calls concrete model endpoints, so the base-model codenames below are **unproven** and should not be granted up front:

- `authentik_core` / `provider`: `view_provider`
- `authentik_core` / `propertymapping`: `view_propertymapping`

Add one only if a live proof run demonstrates it is required (note that missing read permissions can produce filtered/empty results rather than an explicit HTTP `403`, so check for unexpected "to create" / lookup-not-found errors as well as `403`).

### Explicitly Excluded Permissions & Pitfalls

- **`authentik_crypto.view_certificatekeypair_key` (and `view_certificatekeypair_certificate`):** Must **NOT** be granted. `data.authentik_certificate_key_pair.self_signed` sets `fetch_key = false` and `fetch_certificate = false`, so the CI token has no need to read certificate or private key material.
- **Admin, RBAC, identity, blueprint, stage, and policy permissions** (`authentik_rbac.*`, `authentik_core.{user,group,token}`, `authentik_blueprints.*`, `authentik_stages_*`, `authentik_policies_*`): Not used by this stack. Excluding them ensures the token cannot escalate privileges, mutate bootstrap credentials, or alter blueprint-owned flows.
- **Duplicate permission codenames (`terraform/CLAUDE.md` gotcha #6):** Certain codenames exist twice in Authentik's database (`view_authenticatewebauthnstage`, and the SCIM user/group codenames) and cause the RBAC assign endpoint to return HTTP `500`. None of those codenames are needed by this stack — do **not** assign them.
- **Application list filtering (`terraform/CLAUDE.md` gotcha #7):** Authentik filters the application list endpoint per user by access policy, so the service account may see fewer applications than the total count. Terraform fetches applications by slug.

---

## Owner UI Cutover & Rollback Runbook

All steps below are owner-executed in the Authentik Admin UI (plus one `workflow_dispatch` CI proof). Do not paste tokens, URLs, or UUIDs into git or PRs.

### Cutover Steps

1. **Confirm break-glass admin access.**
   Verify a separate human/break-glass superuser account (not the Terraform service account) can sign into the Authentik Admin UI before changing any role or group membership.

2. **Create role `terraform-ci` and assign it.**
   - Go to **Directory → Roles → Create** and name it `terraform-ci`.
   - Open the role's **Permissions → Assigned global permissions** tab and assign **only** the initial cutover permissions from the table above (explicitly omitting `delete_*`, `view_certificatekeypair_key`, `view_certificatekeypair_certificate`, the unproven base-model `view_*` codenames, and any duplicate codenames).
   - Assign `terraform-ci` to the Terraform service account (either directly via a role assignment or via a dedicated non-admin group containing only that service account).

3. **Remove `authentik Admins` (and check all superuser groups).**
   - Authentik derives superuser status from group membership (`is_superuser = true` on groups) — there is no independent user-level superuser flag to clear.
   - Remove the Terraform service account from `authentik Admins` **and** inspect all remaining direct and inherited group memberships to confirm none grant superuser status. It should be a Service account whose only privileged assignment is `terraform-ci`.

4. **Run the plan-only proof (validates read permissions).**
   Dispatch the workflow and approve the `terraform-prod` environment gate:
   ```sh
   gh workflow run terraform-authentik.yml --repo dark-vex/infra-cd
   ```
   Confirm the `Terraform Plan (plan-only proof)` step prints:
   ```text
   No changes. Your infrastructure matches the configuration.
   ```
   If the run fails with HTTP `403` **or** reports unexpected lookup-not-found / "to add" changes (missing read permissions can filter list results instead of returning `403`), check which codename is missing. Remember CI hides full plan logs by design (`terraform/CLAUDE.md` gotcha #3); reproduce locally with the CI `OP_TOKEN` to inspect the raw diagnostic.

5. **Prove write permissions with real nonzero applies.**
   A `workflow_dispatch` run is plan-only and only exercises `GET` (`view_*`) calls; an empty `main` push also skips `PUT`/`POST` writes.
   - Each successful nonzero apply proves only the specific model and action exercised (for example, updating one `authentik_provider_oauth2` attribute proves `change_oauth2provider`, **not** `change_samlprovider`, `change_application`, or any `add_*` permission).
   - Record which model/action pairs have been proven live (`oauth2provider`, `samlprovider`, `application` × `change_*` / `add_*`) across safe changes; `add_*` remains unproven until a new object is created via Terraform (or tested against a disposable object if desired).
   - **CI diagnostic note:** On a failed apply, `.github/workflows/terraform-authentik.yml` uses `#2740` (names-only plan output) and `#2741` (an `awk` filter printing up to 20 truncated `Error:` context lines, 200 chars each). That filter does **not** sanitize arbitrary text inside error lines and does **not** guarantee the resource address, HTTP status, or missing codename is shown — Terraform only redacts `sensitive`-marked values. Check CI logs carefully and run locally with the CI `OP_TOKEN` when full diagnostics are needed.

6. **Review token expiry policy (see below) and record completion.**
   Update entry #9 in [`docs/credential-rotation-checklist.md`](../../docs/credential-rotation-checklist.md) and close `CODE-156` once the plan-only proof succeeds without `authentik Admins` and the write-path coverage status is recorded (including any `add_*`/`change_*` actions still awaiting first real apply).

### Rollback

If cutover blocks a CI run or urgent change:

1. Re-add the Terraform service account to `authentik Admins` in the Authentik Admin UI.
2. Re-run `gh workflow run terraform-authentik.yml --repo dark-vex/infra-cd` (or the blocked PR/apply) to confirm access is restored.
3. Capture the exact failing endpoint / HTTP `403` permission codename from a local `terraform plan`/`apply` (never commit secret values or FQDNs).
4. Add only the missing codename to `terraform-ci`, document the update in this README, remove `authentik Admins` again, and repeat steps 4–5 above.

---

## Token Expiry Policy

`CODE-156` asks to review expiry on the Terraform service account API token.

- **Current repo rule (`terraform/CLAUDE.md` gotcha #1):** Keep **`Expiring = OFF`** on the unattended CI API token. An expired token fails silently with `403 Token invalid/expired`, breaking both plans and applies until manually replaced (and editing an existing token in the UI can silently regenerate its key).
- **Compensating controls with `Expiring = OFF`:**
  1. Least-privilege `terraform-ci` role removes admin, RBAC, user/group, token, blueprint, stage, policy, and certificate private-key access (while noting the model-level scope and `change_oauth2provider` secret-read caveat above).
  2. Track an explicit calendar / monitoring reminder for periodic manual rotation in [`docs/credential-rotation-checklist.md`](../../docs/credential-rotation-checklist.md) entry #9 (recommended cadence: annually, or immediately on suspected exposure / incident).
  3. Always rotate by creating a **new overlapping token** (never editing the existing token in place), updating `"Authentik Terraform"` in 1Password, restarting 1Password Connect (`terraform/CLAUDE.md` gotcha #2), proving with `gh workflow run terraform-authentik.yml --repo dark-vex/infra-cd`, and then deleting the old token.
- **If opting into `Expiring = ON` later:** Only enable expiry together with an automated expiry alert or calendar reminder set well before the deadline, following the same overlap + Connect-restart + plan-proof rotation sequence above.
