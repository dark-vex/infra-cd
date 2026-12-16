terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/auth0/terraform.tfstate"
    workspace_key_prefix = "stacks/auth0/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_providers {
    auth0 = {
      source = "auth0/auth0"
      # Floor is 1.51.0 (client_secret_wo on auth0_client_credentials;
      # options_client_secret_wo on auth0_connection landed one minor
      # earlier, in 1.50.0) - both are needed before any resource in this
      # stack backfills a secret via a write-only attribute. Unbounded
      # above so Renovate still owns the version per this repo's convention.
      version = ">= 1.51.0, < 2.0.0"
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

  # Higher than this repo's usual >= 1.5.0 floor: write-only managed-resource
  # attributes (auth0_connection.options_client_secret_wo,
  # auth0_client_credentials.client_secret_wo) require Terraform 1.11+.
  required_version = ">= 1.11"
}
