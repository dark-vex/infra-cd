# state-bootstrap

Creates the AWS side of the Terraform state backend that replaces HCP Terraform
(CODE-134, HCP Terraform incident): one versioned, KMS-encrypted S3 bucket, a
customer-managed KMS key, the GitHub OIDC provider, and one IAM role per stack
that can reach **only** `stacks/<stack>/` in the bucket. No long-lived keys are
stored in GitHub.

This stack has **no CI workflow and no HCP workspace**, on purpose: a pipeline
that can change its own trust policy defeats the point. It is applied by hand
with Terraform **1.17.3** (the repo's CI pin; check `terraform version`).

This repository is public: the bucket name, KMS key ARN and role ARNs (which
contain the account ID) are all `sensitive` outputs and go into GitHub
**secrets**, never into workflow YAML or variables.

## Before you apply

- **The exposed AWS key must be dead before any stack writes state here.** The
  key in the 1Password `aws_credentials` item is in HCP state. The KMS key uses
  the default key policy (account root delegates to IAM), so any IAM principal
  with broad rights can read every stack's state. Rotate or delete that key
  (CODE-137) and check what the IAM user can do. Use SSO or a fresh key for the
  bootstrap itself, exported in your shell, never in a file.
- `eu-south-1` is an opt-in region (the existing `terraform/aws` stack already
  lives there, so it is enabled). CI must use regional STS, which
  `aws-actions/configure-aws-credentials` does when `aws-region` is set.
- If the account already has a GitHub OIDC provider, import it before applying
  (see `oidc.tf`) and review the plan, because it is an account-wide singleton.
- Break-glass: keep root with hardware MFA, and a named admin role that is not
  one of the 18 stack roles.

## Bootstrap order

1. `cd terraform/state-bootstrap && export TF_VAR_state_bucket_name=<unique-name>`
   (kept out of git; `*.tfvars` in this directory is gitignored too).
2. `terraform init`, then `terraform plan` and read it (46 resources; if the
   OIDC provider exists, import it first and re-plan), then `terraform apply`.
   Local backend.
3. **Capture the values while the local backend is still active**, because
   `terraform output` stops working as soon as a backend block is added:
   ```sh
   export STATE_BUCKET=$(terraform output -raw state_bucket)
   export KMS_ARN=$(terraform output -raw kms_key_arn)
   cp terraform.tfstate "$HOME/safe-place/state-bootstrap.backup"   # outside the repo
   ```
4. Add this to the `terraform {}` block in `terraform.tf` (non-sensitive values
   are committed so a later `init` cannot forget `use_lockfile`/`encrypt`):
   ```hcl
   backend "s3" {
     key          = "state-bootstrap/terraform.tfstate"
     region       = "eu-south-1"
     encrypt      = true
     use_lockfile = true
   }
   ```
   then:
   ```sh
   terraform init -migrate-state \
     -backend-config="bucket=$STATE_BUCKET" \
     -backend-config="kms_key_id=$KMS_ARN"
   ```
   `kms_key_id` **must** be the key ARN and must never be left out: without it
   Terraform sends an explicit SSE-S3 header, and the bucket policy denies that
   (and any other key) on purpose.
5. Verify (`terraform state list`, `terraform plan` = no changes), then delete
   the local `terraform.tfstate*`. Commit the `backend "s3" {}` block.
   Admin access only: no stack role can read `state-bootstrap/`.

## Migrating a stack

In the stack's `terraform.tf`, replace the `cloud {}` block and raise
`required_version` to `">= 1.11"` (`use_lockfile` needs 1.10+):
```hcl
backend "s3" {
  key                  = "stacks/<stack>/terraform.tfstate"
  workspace_key_prefix = "stacks/<stack>/workspaces"
  region               = "eu-south-1"
  encrypt              = true
  use_lockfile         = true
}
```
Object layout: the default workspace is `stacks/<stack>/terraform.tfstate`
(lock: `...tfstate.tflock`); a named workspace `w` is
`stacks/<stack>/workspaces/w/stacks/<stack>/terraform.tfstate` (the repeated
segment is how the S3 backend composes prefix + workspace + key). Keeping the
prefix inside `stacks/<stack>/` is what keeps workspace keys inside the role's
object permissions.

In the stack's workflow:
- `permissions: id-token: write` (plus what it already has).
- `aws-actions/configure-aws-credentials` pinned by full SHA, with
  `role-to-assume: ${{ secrets.TF_STATE_ROLE_<STACK> }}`, `aws-region: eu-south-1`
  and `role-duration-seconds: 7200` (the role allows up to
  `role_session_duration_seconds`; a long apply must still be able to write
  state and release the lock).
- `terraform init -backend-config="bucket=${{ secrets.TF_STATE_BUCKET }}" -backend-config="kms_key_id=${{ secrets.TF_STATE_KMS_KEY_ARN }}"`
  (`secrets.*`, so the values are masked in public logs), `-lock-timeout=5m`
  on plan and apply, and a `concurrency:` group so two runs of the same stack
  do not collide.
- Remove `TF_API_TOKEN` / `cli_config_credentials_token` /
  `TF_TOKEN_app_terraform_io`, add the workflow file to its own `paths:`.
- Keep the apply job gated until the PR plan shows `N to import, 0 to add, 0 to
  change, 0 to destroy` (CODE-144).
- Runners: outbound 443 to GitHub's OIDC issuer, regional STS, S3 and KMS; sane
  clock (NTP), or STS rejects the token.
- **`terraform/aws` special case:** its provider uses a static IAM user key from
  1Password. `configure-aws-credentials` also exports `AWS_SESSION_TOKEN`, which
  the provider would pair with that static key and fail. Authenticate that
  stack's provider via OIDC too (or isolate the two credential sets) and make
  sure the IAM user behind the old key has no access to this bucket, key or IAM.

## Per-stack trust (do this before real use)

By default all 18 roles trust the same subject
(`repo:<repo>:environment:terraform-prod`), so any job that runs in that
environment can assume any stack's role. Narrow it to workflow files:
1. Set the repo's OIDC subject template to include the workflow:
   `PUT /repos/<owner>/<repo>/actions/oidc/customization/sub` with
   `{"use_default": false, "include_claim_keys": ["repo", "context", "job_workflow_ref"]}`.
   No other workflow uses OIDC today.
2. Run one debug job that prints the **decoded** token claims (never the token)
   and confirm the exact `sub` before relying on the format.
3. Set `stack_workflow_files`, e.g. `{ aws = ["terraform-aws.yml"], grafana = ["terraform-grafana.yml", "terraform-grafana-drift.yml"] }`
   and apply. A stack listed there stops trusting the generic subject, so only
   do it after step 2. The four OCI stacks share `terraform-oci.yml` and stay
   mutually reachable until that file is split.

Status (2026-12-16): the repo's OIDC subject template includes `job_workflow_ref`
(steps 1 and 2 done and confirmed with `oidc-state-debug.yml`), and
`stack_workflow_files` defaults to the workflow files of all 18 stacks, so a
role trusts only its own workflow files (`environment:terraform-prod` plus
`job_workflow_ref`). The trust does not pin the ref (`@*`): a job from any
branch of this repository that runs in `terraform-prod` still needs the
environment's reviewer approval. A new stack or a renamed workflow must be
added to the map before its first run, or its job cannot assume the role.

## Operations

- **Stuck lock** (runner crashed mid-apply): confirm no job is running, then
  `terraform force-unlock <LOCK_ID>`. The role may delete `*.tflock`.
- **Roll back a bad state:** stop the stack's workflow, list versions
  (`aws s3api list-object-versions --prefix stacks/<stack>/`), inspect the
  candidate outside the repo, then copy it forward so the bad version stays for
  forensics: `aws s3api copy-object ... --server-side-encryption aws:kms
  --ssekms-key-id "$KMS_ARN"` (the bucket policy rejects any other encryption).
  Verify with a clean `terraform plan`.
- **Rename a stack:** add the new name, copy the state object, switch the
  stack's `key` and role, then remove the old name (removing it destroys the
  old role).
- Versions: 10 newest superseded versions are always kept, older ones expire
  after 180 days; orphaned `.tflock` delete markers expire.

## Known limits (follow-ups)

- **Plan and apply share a role.** Every Terraform workflow uses
  `environment: terraform-prod` for PR plans too. A read-only plan role needs
  separate `terraform-plan` / `terraform-apply` environments (apply restricted
  to `main`, ideally with a required reviewer) and plans run with `-lock=false`.
- **No CloudTrail S3 data events and no alarms.** With bucket keys, KMS events do
  not name the object, so per-stack read auditing needs data events on this
  bucket. Alarm on `kms:ScheduleKeyDeletion`, `kms:DisableKey`,
  `kms:PutKeyPolicy`, `s3:PutBucketPolicy`, `iam:UpdateAssumeRolePolicy` and
  `iam:DeleteOpenIDConnectProvider`.
- **No object lock, MFA delete or cross-region copy.** Recovery is versioning
  plus rebuilding by `import {}`.
- **Checkov skips.** Six findings are skipped inline (`#checkov:skip=...` with a
  reason) in `bucket.tf` and `kms.tf`: access logging, cross-region replication
  and event notifications on the bucket, and three false positives on the root
  statement of the key policy. `main` requires every review thread resolved, and
  Checkov posts one per finding, so an unresolved alert blocks the merge. Review
  a skip when the matching follow-up above (CloudTrail data events, replication)
  is built.
- The bucket, KMS key and OIDC provider have `prevent_destroy`. Never remove
  them with `removed { lifecycle { destroy = true } }`, which bypasses it.
