# New self-hosted runner VMs (CODE-135). The old runners are stopped and snapshotted in
# Proxmox, outside Terraform, and retired by the CODE-144 wave-0 import PRs for the stacks
# that still declare them (rabbit: module.rabbit_runner_vm,
# gozzi-hpelvisor: module.hpelvisor_gen8_runner_vm).
#
# Terraform only creates the VM. The runner software, its sudo-less user and its
# registration are handled afterwards (README.md); a registration token must never be put
# into cloud-init, state or the repo.
module "psp_runner_vm" {
  source = "github.com/dark-vex/terraform-proxmox-vm?ref=ea5d8f8c164aded71538a45ab978f574bbbbe5b4" # v1.3.0
  providers = {
    proxmox = proxmox.rabbit
  }

  name        = var.psp_runner.name
  vmid        = var.psp_runner.vmid
  node_name   = var.psp_runner.node_name
  description = "Self-hosted GitHub Actions runner (CODE-135 rebuild)"

  cpu_cores   = var.psp_runner.cpu_cores
  cpu_sockets = var.psp_runner.cpu_sockets
  cpu_type    = "host"
  memory      = var.psp_runner.memory

  disks = {
    boot = {
      datastore_id = var.psp_runner.datastore_id
      interface    = "scsi0"
      size         = var.psp_runner.disk_size
      file_id      = proxmox_download_file.psp_ubuntu_24_04_cloud.id
      file_format  = "raw"
      ssd          = false
      discard      = "ignore"
    }
  }

  network_devices = {
    net0 = { bridge = var.psp_runner.bridge, mac_address = var.psp_runner.mac_address }
  }

  ip_config = {
    ipv4_address = var.psp_runner.ipv4_address
    ipv4_gateway = var.psp_runner.ipv4_gateway
  }

  cloud_init_dns = {
    servers = var.psp_runner.dns_servers
  }

  cloud_init_datastore_id = coalesce(var.psp_runner.cloud_init_datastore_id, var.psp_runner.datastore_id)
  cloud_init_user         = var.cloud_init_user
  ssh_keys                = [local.ssh_public_key, local.ssh_public_key_new]

  started       = true
  start_on_boot = true

  tags = ["runner"]
}

module "gen8_runner_vm" {
  source = "github.com/dark-vex/terraform-proxmox-vm?ref=ea5d8f8c164aded71538a45ab978f574bbbbe5b4" # v1.3.0
  providers = {
    proxmox = proxmox.hpelvisor
  }

  name        = var.gen8_runner.name
  vmid        = var.gen8_runner.vmid
  node_name   = var.gen8_runner.node_name
  description = "Self-hosted GitHub Actions runner (CODE-135 rebuild)"

  cpu_cores   = var.gen8_runner.cpu_cores
  cpu_sockets = var.gen8_runner.cpu_sockets
  cpu_type    = "host"
  memory      = var.gen8_runner.memory

  disks = {
    boot = {
      datastore_id = var.gen8_runner.datastore_id
      interface    = "scsi0"
      size         = var.gen8_runner.disk_size
      file_id      = proxmox_download_file.gen8_ubuntu_24_04_cloud.id
      file_format  = "raw"
      ssd          = false
      discard      = "ignore"
    }
  }

  network_devices = {
    net0 = { bridge = var.gen8_runner.bridge, mac_address = var.gen8_runner.mac_address }
  }

  ip_config = {
    ipv4_address = var.gen8_runner.ipv4_address
    ipv4_gateway = var.gen8_runner.ipv4_gateway
  }

  cloud_init_dns = {
    servers = var.gen8_runner.dns_servers
  }

  cloud_init_datastore_id = coalesce(var.gen8_runner.cloud_init_datastore_id, var.gen8_runner.datastore_id)
  cloud_init_user         = var.cloud_init_user
  ssh_keys                = [local.ssh_public_key, local.ssh_public_key_new]

  started       = true
  start_on_boot = true

  tags = ["runner"]
}
