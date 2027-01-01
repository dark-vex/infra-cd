---
name: terraform-operations
description: Terraform operations for infra-cd — create new stacks, reference modules, set up CI workflows, update Renovate config. Hands long plan/validate/checkov runs to terraform-agent.
paths: terraform/**
---

# Terraform Operations Skill

Use this skill when creating new Terraform environments, writing modules, or setting up CI pipelines for Terraform.

## When to use

- Creating a new Terraform environment directory
- Adding or bumping a reference to a `dark-vex/terraform-*` module
- Setting up a GitHub Actions CI workflow for a new environment
- Importing existing infrastructure into Terraform state
- Updating `.renovate/terraform.json5` for new provider/environment coverage
- Running `terraform fmt`, `validate`, `plan` via the agent

## Directory convention

Each environment follows this layout:

```
terraform/{environment}/
  terraform.tf      # S3 backend + required_providers (always split from provider.tf)
  provider.tf       # Provider configs (credentials from ephemeral 1Password reads)
  variables.tf      # onepassword_token, onepassword_endpoint, plus env-specific vars
  data.tf           # ephemeral "onepassword_item" blocks for credentials
  main.tf           # Resources and module calls
  outputs.tf        # Exported values
```

### terraform.tf template

```hcl
terraform {
  backend "s3" {
    key                  = "stacks/{stack}/terraform.tfstate"
    workspace_key_prefix = "stacks/{stack}/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }
  required_providers {
    {provider} = {
      source  = "{source}"
      version = "~> {major}.{minor}"
    }
    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3.0"
    }
  }
  required_version = ">= 1.11"
}
```

### 1Password secret pattern

```hcl
# data.tf — ephemeral, so the credential never enters state (CODE-160/182;
# scripts/check-tf-state-keys.py fails on an unallowlisted data.onepassword_item)
ephemeral "onepassword_item" "credentials" {
  vault = "<vault id, copied from an existing stack>"
  title = "My Service API Credentials"
}

# provider.tf
provider "myservice" {
  api_token = ephemeral.onepassword_item.credentials.credential
}

provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

# variables.tf
variable "onepassword_token" {
  type      = string
  sensitive = true
}
variable "onepassword_endpoint" {
  type      = string
  sensitive = true
}
```

### Module convention

Reusable modules are standalone `dark-vex/terraform-*` repositories, referenced by commit SHA with a trailing `# vX.Y.Z` comment (format in `terraform/CLAUDE.md`); only `terraform/modules/oci-instance/` remains in this repo. A new module follows the same layout:
- `main.tf` — resource with `lifecycle { prevent_destroy = true }`
- `variables.tf` — typed, documented variables
- `outputs.tf` — id, IPs, key identifiers
- `versions.tf` — `required_providers` with minimum version constraint

### Import blocks (Terraform 1.5+)

Prefer declarative import blocks over `terraform import` CLI:

```hcl
import {
  id = "provider-specific-resource-id"
  to = resource_type.resource_name
}
```

## CI workflow pattern

Copy from `.github/workflows/terraform.yml`. Adjust:
- `on.push.paths` and `on.pull_request.paths` to match the new directory
- `env.TF_WORKING_DIR` to the new directory
- `runs-on` to the full label set, never a bare `self-hosted`:
  - `[self-hosted, PSP, terraform]` — every stack except BIO
  - `[self-hosted, LGU, terraform]` — Gozzi-01 / hpelvisor (BIO)

Workflow stages: `fmt -check` → `init` → `validate` → `plan` (PR comment) → `apply` (main only).

## Renovate update

Terraform rules live in `.renovate/terraform.json5` (extended from `renovate.json`). When adding a new Terraform directory, add a matching `packageRules` entry there if the directory needs separate grouping or a different commit scope from the defaults:

```json
{
  "description": "Terraform providers - {environment}",
  "matchManagers": ["terraform"],
  "matchFileNames": ["terraform/{environment}/**"],
  "groupName": "terraform-{environment}-providers",
  "semanticCommitType": "chore",
  "semanticCommitScope": "terraform-{environment}"
}
```

## Always run terraform fmt

CI enforces `terraform fmt -check`. Always format before committing:

```bash
terraform fmt "terraform/{env}"   # on the host: the agent container mounts terraform/ read-only
```

## Agent delegation

`terraform-agent` (Agent tool, `subagent_type: terraform-agent`) runs these commands in its container. Hand it a run when the output is long and you only need the result (a full `plan`, a `checkov` scan); run a single `fmt` or `validate` yourself. Brief it once, tell it to report and stop if credentials are missing rather than look for others, and don't redo its work.

```bash
cd docker/agents && docker compose up -d terraform-agent

# Validate a new environment
docker compose exec terraform-agent sh -c \
  "cd /workspace/terraform/{env} && terraform init && terraform validate"

# Security scan
docker compose exec terraform-agent checkov -d /workspace/terraform/{env} --quiet

# Generate HCL via Ollama (for boilerplate)
# Provide environment variables: AWS credentials (for S3 backend), TF_VAR_onepassword_token, TF_VAR_onepassword_endpoint
```

## Verification checklist

- [ ] `terraform fmt -check` passes
- [ ] `terraform init && terraform validate` succeeds
- [ ] S3 backend block in `terraform.tf`, stack OIDC role in `terraform/state-bootstrap/` with `TF_STATE_ROLE_<STACK>` in `terraform-prod`, and `scripts/sops-rekey-stacks.sh` row set to `s3` (if the stack uses SOPS)
- [ ] No raw secrets in `.tf` files — all sourced from 1Password
- [ ] `.renovate/terraform.json5` updated if directory needs separate tracking
- [ ] CI workflow file created and triggers on the correct path
- [ ] `CLAUDE.md` directory structure section updated
- [ ] PR created and CI plan output looks correct
