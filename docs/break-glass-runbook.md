# Break-Glass Runbook (CODE-166)

Concise recovery procedures for two failure modes:

1. Running Terraform when GitHub Actions or 1Password Connect is unavailable.
2. Recovering access after a failed SSO or cloud console cutover.

> **Public-repo hygiene:** Keep real bucket names, KMS ARNs, account IDs, FQDNs,
> internal IPs, vault IDs, and item UUIDs out of git, PRs, and Jira. Commands
> below use placeholders only.

---

## 1. Running Terraform without GitHub Actions or 1Password Connect

Use this only when the normal CI pipeline (`terraform-prod` with GitHub OIDC)
or the `kubenuc` 1Password Connect server is down and an urgent fix or recovery
cannot wait.

### Prerequisites

- Terraform **1.17.3** (matches the repository's CI pin; check `terraform version`).
- AWS IAM Identity Center (SSO) or a short-lived break-glass admin profile
  configured locally as `AWS_PROFILE` — **never** use the compromised static
  IAM key from HCP state history, and do not use any of the 17 stack OIDC roles
  for `terraform/state-bootstrap`.
- Private throwaway shell with history disabled:
  ```sh
  env HISTFILE=/dev/null zsh -f    # or: env HISTFILE=/dev/null bash --noprofile --norc
  umask 077
  ```
- Temporary directory **outside** the repository (mode `700`, excluded from
  Time Machine on macOS):
  ```sh
  SAFE_DIR="${HOME}/.tf-break-glass"
  mkdir -p -m 700 "$SAFE_DIR"
  tmutil addexclusion "$SAFE_DIR" 2>/dev/null || true
  ```

### 1a. AWS S3 backend stacks (including `terraform/state-bootstrap`)

All migrated Terraform stacks except `terraform/netbox` use the AWS S3 backend
created by `terraform/state-bootstrap` in **`eu-south-1`** (an **opt-in** AWS
region — regional STS must be enabled and set explicitly).

- **`kms_key_id` is mandatory:** Always pass `-backend-config="kms_key_id=$KMS_ARN"`
  with the customer-managed KMS key **ARN**. Omitting it makes Terraform send an
  explicit SSE-S3 header, which the bucket policy denies on purpose.
- Read the bucket name and KMS key ARN from your 1Password Private vault (or
  local break-glass notes) without printing them to shared screens or logs.

```sh
export AWS_PROFILE="<break-glass-admin-profile>"
export AWS_REGION="eu-south-1"
export STATE_BUCKET="<state-bucket-name>"
export KMS_ARN="<kms-key-arn>"

# Example: state-bootstrap (requires both state_bucket_name and aws_stack_bucket_names)
cd terraform/state-bootstrap
export TF_VAR_state_bucket_name="$STATE_BUCKET"
# For state-bootstrap, also export TF_VAR_aws_stack_bucket_names (JSON array of the 3 managed buckets;
# see terraform/state-bootstrap/README.md for deriving it from terraform/aws/secrets.sops.yaml via sops).
export TF_VAR_aws_stack_bucket_names='["<bucket-1>","<bucket-2>","<bucket-3>"]'
terraform init \
  -backend-config="bucket=$STATE_BUCKET" \
  -backend-config="kms_key_id=$KMS_ARN"

# Capture plan output to a mode-600 file outside the repo when stacks emit sensitive topology:
terraform plan -lock-timeout=5m -out="$SAFE_DIR/tf.plan"
```

Review the plan summary carefully before running `terraform apply -lock-timeout=5m "$SAFE_DIR/tf.plan"`.

### 1b. When 1Password Connect is unavailable

If the `kubenuc` Connect server is unreachable:

- Stacks that declare the `1Password/onepassword` provider require a Connect
  endpoint and token (`connect_url` + `token` / `TF_VAR_onepassword_endpoint` +
  `OP_TOKEN`): desktop `op` CLI retrieval alone does **not** bypass that
  provider block. To run such a stack during a Connect outage, start a
  temporary local Connect server (`1password/connect-api` +
  `1password/connect-sync`) with the credentials JSON from your Private vault
  and point `TF_VAR_onepassword_endpoint` at `http://127.0.0.1:8080` with a
  scoped token.
- For stacks or providers that accept direct `TF_VAR_*` or API environment
  variables without calling Connect, retrieve only the needed values via the
  desktop `op` CLI (biometric / interactive sign-in) inside your
  `HISTFILE=/dev/null` shell.
- **Never** dump plaintext secrets into `.tfvars` files, shell transcripts, or
  git working trees. Never commit `*.tfvars` or `*.tfstate*`.
- Where a stack uses SOPS (`secrets.sops.yaml`), set `SOPS_AGE_KEY_FILE` to the
  owner's age identity file outside the repository.
- Remember that `terraform/proxmox/rabbit` and `terraform/proxmox/gozzi-hpelvisor`
  `setup-*.sh` scripts query Connect REST — do not run those until Connect (or
  a temporary local Connect instance) is reachable.

### 1c. `terraform/netbox` (Cloudflare R2 backend — no versioning)

`terraform/netbox` uses Cloudflare R2 (`<r2-state-bucket>`, `region = "auto"`,
compatibility flags already committed in `terraform/netbox/terraform.tf`).

> **WARNING:** Cloudflare R2 does **not** offer object versioning. There is no
> S3 version history to roll back to if state is corrupted or overwritten.

Before **any** break-glass apply or state surgery on `terraform/netbox`:

```sh
cd terraform/netbox
export AWS_ACCESS_KEY_ID="<cf-r2-access-key-id>"
export AWS_SECRET_ACCESS_KEY="<cf-r2-secret-access-key>"
export AWS_ENDPOINT_URL_S3="<cf-r2-endpoint-url>"
export AWS_REGION="auto"
terraform init
BACKUP_FILE="$SAFE_DIR/netbox-$(date -u +%Y%m%dT%H%M%SZ).tfstate"
terraform state pull > "$BACKUP_FILE"
chmod 600 "$BACKUP_FILE"
test -s "$BACKUP_FILE"
```

Keep that backup strictly outside the repository on encrypted disk, and delete
it once the break-glass change is verified and superseded.

### 1d. Stuck lock and S3 rollback notes

- **Stuck state lock** (interrupted CI runner or crash): confirm **no** CI job or
  other operator is running against that stack, then run
  `terraform force-unlock <LOCK_ID>`.
- **S3 state rollback** (AWS S3 backend stacks only): pause the stack's workflow,
  list versions with `aws s3api list-object-versions --bucket "$STATE_BUCKET" --prefix "stacks/<stack>/"`,
  download and inspect the candidate inside `$SAFE_DIR`, then copy it forward so
  the bad version stays preserved for forensics — always include
  `--server-side-encryption aws:kms --ssekms-key-id "$KMS_ARN"` (the bucket policy
  rejects any other encryption).

### Cleanup

```sh
rm -P "$SAFE_DIR/tf.plan" 2>/dev/null || rm -f "$SAFE_DIR/tf.plan"
unset AWS_PROFILE AWS_REGION STATE_BUCKET KMS_ARN TF_VAR_state_bucket_name TF_VAR_aws_stack_bucket_names
exit   # discards the HISTFILE=/dev/null shell
```

Re-run the stack's normal CI plan (when GitHub Actions returns) to confirm
`No changes` and zero drift.

---

## 2. Recovering access after a failed SSO or cloud console cutover

### Before any SSO, IdP, or console cutover (mandatory)

1. **Keep an independent break-glass admin session open** before changing auth
   settings or revoking old credentials:
   - Separate browser profile or private window already logged in as a
     non-SSO/local admin (Portainer, Authentik, Proxmox `root@pam`, etc.), or
     an active break-glass SSH/console session on hypervisors.
   - Verify the **AWS root user** hardware MFA works periodically; never use
     root for day-to-day operations.
2. **Verification-before-revoke:** open a **second, clean** browser profile (or
   fresh CLI session) and prove end-to-end login with the new SSO config or
   credential *before* closing your break-glass session or revoking the old
   credential/policy.

### Recovery by failure mode

| Failure mode | Recovery path |
|---|---|
| **SSO / IdP lockout** (Authentik, Auth0, OAuth2 client secret cutover on Harbor/Pangolin) | Use the open local non-SSO admin session to roll back the provider/client secret or re-enable the previous secret, then test a fresh login in a clean browser profile before closing the admin session. |
| **Cloudflare Access / Portainer lockout** | Use the independent break-glass admin session or direct local management access (outside the broken Access policy) to restore the previous service token / policy. |
| **AWS IAM / OIDC / KMS lockout** | Sign in with the named break-glass admin role (outside the 17 stack roles). If IAM/SCP/KMS policies locked out all admin roles, escalate to the **AWS root account with hardware MFA** to restore the admin role and KMS key policy only, then immediately sign out of root. |
| **Proxmox / host root or PAM lockout** | Use the kept-open console/SSH session or the host's out-of-band console (IPMI / KVM / serial console) to restore access and verify a second fresh login before closing the recovery session. |
| **GitHub Actions / `terraform-prod` unavailable** | Follow Section 1 above to run the recovery plan/apply locally via `AWS_PROFILE` and SSO. |

After any break-glass recovery, record the timestamp, reason, commands run
(redacted — no secret values, FQDNs, or UUIDs), and follow-up remediation in the
incident/cutover Jira ticket.
