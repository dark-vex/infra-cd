provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

# Proxmox provider for the PSP host. API token from 1Password via setup-rabbit.sh.
# The ssh block is needed because a disk created from an image (disk.file_id) is imported
# over SSH by the provider.
provider "proxmox" {
  alias     = "rabbit"
  endpoint  = data.onepassword_item.rabbit_01_psp.hostname
  api_token = data.external.rabbit_01_psp_token.result.api_token
  insecure  = true

  ssh {
    agent    = true
    username = "root"
    password = data.onepassword_item.rabbit_01_psp.password
  }
}

# Proxmox provider for the gen8 host.
provider "proxmox" {
  alias     = "hpelvisor"
  endpoint  = data.onepassword_item.hpelvisor_bio.hostname
  api_token = data.external.hpelvisor_bio_token.result.api_token
  insecure  = true

  ssh {
    agent    = true
    username = "root"
    password = data.onepassword_item.hpelvisor_bio.password
  }
}
