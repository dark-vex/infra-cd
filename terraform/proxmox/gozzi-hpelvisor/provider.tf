# 1Password provider
provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

provider "sops" {}

# Proxmox provider for gozzi-01-bio (LUG, Switzerland)
# Uses username/password authentication
provider "proxmox" {
  alias    = "gozzi_pve"
  endpoint = ephemeral.onepassword_item.gozzi_01_bio.hostname
  #endpoint = "https://100.69.111.69:8006"
  #username = data.onepassword_item.gozzi_01_bio.username
  #password = data.onepassword_item.gozzi_01_bio.password
  api_token = local.gozzi_01_bio_api_token
  insecure  = true

  ssh {
    agent       = true
    username    = "root"
    private_key = local.proxmox_ci_ssh_key_bio
  }
}

# Proxmox provider for hpelvisor (LUG, Switzerland)
# Uses API token authentication; SSH uses local ssh-agent on workstations and
# the ephemeral 1Password CI key (CODE-150) on headless runners.
provider "proxmox" {
  alias    = "hpelvisor"
  endpoint = ephemeral.onepassword_item.hpelvisor_bio.hostname
  #endpoint = "https://100.101.188.115:8006"
  #username = data.onepassword_item.hpelvisor_bio.username
  #password = data.onepassword_item.hpelvisor_bio.password
  api_token = local.hpelvisor_bio_api_token
  insecure  = true

  ssh {
    agent       = true
    username    = "root"
    private_key = local.proxmox_ci_ssh_key_bio
  }
}
