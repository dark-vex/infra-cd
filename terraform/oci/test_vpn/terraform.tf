terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/oci-test-vpn/terraform.tfstate"
    workspace_key_prefix = "stacks/oci-test-vpn/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_providers {
    oci = {
      source  = "hashicorp/oci"
      version = "~> 9.0"
    }

    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3.0"
    }

    sops = {
      source  = "carlpett/sops"
      version = "~> 1.1"
    }
  }

  required_version = ">= 1.11"
}
