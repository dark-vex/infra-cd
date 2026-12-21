# Temporary Debian 12 staging VM for CODE-172 (unattended ISPConfig 3 + ansible/sogo rehearsal).
# Remove this file in a teardown PR once production web1 cutover is verified.
module "rabbit_sogo_staging_vm" {
  source = "github.com/dark-vex/terraform-proxmox-vm?ref=ea5d8f8c164aded71538a45ab978f574bbbbe5b4" # v1.3.0
  providers = {
    proxmox = proxmox.rabbit
  }

  name        = "sogo-staging"
  vmid        = 5099
  node_name   = "rabbit-01-psp"
  description = "Temporary Debian 12 staging VM for CODE-172 SOGo + ISPConfig 3 rehearsal"

  # Fresh cloud image has no qemu-guest-agent yet; disabling prevents create timeout.
  agent_enabled = false
  protection    = false

  cpu_cores = 2
  cpu_type  = "host"
  memory    = 4096

  disks = {
    boot = {
      datastore_id = "data-ssd"
      interface    = "scsi0"
      size         = 30
      file_id      = "local:iso/debian-12-genericcloud-amd64.img"
      file_format  = "raw"
      ssd          = false
      discard      = "ignore"
    }
  }

  boot_order = ["scsi0"]

  network_devices = {
    net0 = { bridge = "vmbr2", mac_address = "BC:24:11:50:99:01" }
  }

  ip_config = {
    ipv4_address = "10.10.40.99/24"
    ipv4_gateway = "10.10.40.1"
  }

  cloud_init_datastore_id = "data-ssd"
  cloud_init_dns = {
    servers = ["10.10.40.1"]
  }
  cloud_init_user = "daniele"

  ssh_keys = [
    local.ssh_public_key,
    local.ssh_public_key_new
  ]

  started       = true
  start_on_boot = false

  tags = ["automation", "debian", "staging", "code-172"]
}
