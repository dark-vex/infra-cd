terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/portainer/terraform.tfstate"
    workspace_key_prefix = "stacks/portainer/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_providers {
    portainer = {
      source = "portainer/portainer"
      # The provider is young (v2.0.0 added many BE resources untested against
      # a live BE server), and the lockfile is gitignored in this repo, so the
      # major bounds are explicit. v3.0.0 was checked against the import plan on
      # Portainer BE 2.45.4. Renovate owns bumps within the range; review each
      # against the import plan before merging.
      version = ">= 3.0.0, < 4.0.0"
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
