# CODE-135: replacement self-hosted runner VMs, in their own stack with their own state.
#
# No backend block on purpose: this stack is hand-applied from an operator workstation
# (the old runners, and HCP Terraform, are unavailable or untrusted). It starts on a local
# state file and moves to the S3 backend from terraform/state-bootstrap once that exists -
# see README.md "Move the state to S3".
terraform {
  required_version = ">= 1.11"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.127"
    }

    # Legacy pin from the x86-64-v3 issue in 3.4.0 (1Password/terraform-provider-onepassword#412);
    # gen8-runner now runs 3.5.0 cleanly (CODE-151), so this can be relaxed on the next lockfile bump.
    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3.5.0"
    }

    external = {
      source  = "hashicorp/external"
      version = "~> 2.3"
    }
  }
}
