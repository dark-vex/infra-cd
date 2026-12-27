provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

# Proxmox provider for the PSP host. API token from 1Password via setup-rabbit.sh.
# The ssh block is needed because a disk created from an image (disk.file_id) is imported
# over SSH by the provider. Without it the VM is created EMPTY (no boot disk) and cloud-init
# has nothing to run on. The provider works out the node's SSH address itself; when that
# address is not reachable from where Terraform runs, set psp_ssh_address / gen8_ssh_address
# (and the *_api_endpoint override if the API address differs too) in the gitignored tfvars.
provider "proxmox" {
  alias     = "rabbit"
  endpoint  = coalesce(var.psp_api_endpoint, ephemeral.onepassword_item.rabbit_01_psp.hostname)
  api_token = data.external.rabbit_01_psp_token.result.api_token
  insecure  = true

  ssh {
    agent    = true
    username = "root"
    password = ephemeral.onepassword_item.rabbit_01_psp.password

    dynamic "node" {
      for_each = var.psp_ssh_address == null ? [] : [var.psp_ssh_address]
      content {
        name    = var.psp_runner.node_name
        address = node.value
      }
    }
  }
}

# Proxmox provider for the gen8 host.
provider "proxmox" {
  alias     = "hpelvisor"
  endpoint  = coalesce(var.gen8_api_endpoint, ephemeral.onepassword_item.hpelvisor_bio.hostname)
  api_token = data.external.hpelvisor_bio_token.result.api_token
  insecure  = true

  ssh {
    agent    = true
    username = "root"
    password = ephemeral.onepassword_item.hpelvisor_bio.password

    dynamic "node" {
      for_each = var.gen8_ssh_address == null ? [] : [var.gen8_ssh_address]
      content {
        name    = var.gen8_runner.node_name
        address = node.value
      }
    }
  }
}
