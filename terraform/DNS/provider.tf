terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/dns/terraform.tfstate"
    workspace_key_prefix = "stacks/dns/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_version = ">= 1.11"

  required_providers {
    cloudflare = {
      source = "cloudflare/cloudflare"
      # 5.26.0 is a confirmed-broken release: cloudflare/terraform-provider-cloudflare#7396
      # (new include_shadow_metadata attribute forces a PUT on every dns_record,
      # fails with code 1046 on any record now owned by Cloudflare Email Routing)
      # and #7387 (modified_on inconsistent-result regression). No .terraform.lock.hcl
      # is committed for this stack (gitignored), so every CI run re-resolves fresh
      # within this constraint - excluding the bad version, not an exact pin, so
      # Renovate/future runs still pick up the real fix once #7403 (v5.27.0) ships.
      version = ">= 5.0.0, != 5.26.0"
    }
    sops = {
      source  = "carlpett/sops"
      version = "~> 1.1"
    }
  }
}

provider "cloudflare" {
  # Reads CLOUDFLARE_API_TOKEN from environment; no config needed here
}

provider "sops" {}

# canary
