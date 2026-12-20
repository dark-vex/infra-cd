terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/proxmox-gozzi-hpelvisor/terraform.tfstate"
    workspace_key_prefix = "stacks/proxmox-gozzi-hpelvisor/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_version = ">= 1.11"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.125"
    }

    # Held below 3.4.0: that release is built for x86-64-v3 and exits with
    # "CPU ISA level is lower than required" on gen8-runner (older Xeon).
    # Upstream: 1Password/terraform-provider-onepassword#412. Relax once a
    # fixed release ships.
    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3.5.0"
    }

    sops = {
      source  = "carlpett/sops"
      version = "~> 1.1"
    }
  }
}
