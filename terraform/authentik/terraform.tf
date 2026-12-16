terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/authentik/terraform.tfstate"
    workspace_key_prefix = "stacks/authentik/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_providers {
    authentik = {
      source = "goauthentik/authentik"
      # Pinned to the live instance's minor (chart authentik 2026.8.x); the
      # provider versions track Authentik releases and a mismatched minor can
      # misread the API schema. Renovate owns bumps.
      version = ">= 2026.8.0, < 2026.9.0"
    }

    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3"
    }

    sops = {
      source  = "carlpett/sops"
      version = "~> 1.1"
    }
  }

  required_version = ">= 1.11"
}
