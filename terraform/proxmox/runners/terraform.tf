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
      version = "~> 0.125"
    }

    # Same exception as terraform/proxmox/gozzi-hpelvisor: 3.4.0 is built for x86-64-v3 and
    # fails on the older Xeon the gen8 runner uses. The new gen8 runner VM uses cpu_type = host
    # on the same hardware, so keep the pin until upstream ships a fixed build.
    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3.3.0"
    }

    external = {
      source  = "hashicorp/external"
      version = "~> 2.3"
    }
  }
}
