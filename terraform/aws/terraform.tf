terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/aws/terraform.tfstate"
    workspace_key_prefix = "stacks/aws/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }

    sops = {
      source  = "carlpett/sops"
      version = "~> 1.0"
    }
  }

  required_version = ">= 1.11"
}
