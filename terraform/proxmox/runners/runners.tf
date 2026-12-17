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
      file_id      = local.psp_image_file_id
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
      file_id      = local.gen8_image_file_id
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

# Dedicated e2e runners (CODE-146): root-enabled by the ansible role's e2e profile, one per
# Proxmox host, on the same node as that host's Terraform runner. Created only when the
# matching create_* flag is true (see README.md, "e2e runners").

module "psp_e2e_runner_vm" {
  count  = var.create_psp_e2e_runner ? 1 : 0
  source = "github.com/dark-vex/terraform-proxmox-vm?ref=ea5d8f8c164aded71538a45ab978f574bbbbe5b4" # v1.3.0
  providers = {
    proxmox = proxmox.rabbit
  }

  name        = var.psp_e2e_runner.name
  vmid        = var.psp_e2e_runner.vmid
  node_name   = var.psp_runner.node_name
  description = "Self-hosted GitHub Actions e2e runner (CODE-146)"

  cpu_cores   = var.psp_e2e_runner.cpu_cores
  cpu_sockets = var.psp_e2e_runner.cpu_sockets
  cpu_type    = "host"
  memory      = var.psp_e2e_runner.memory

  disks = {
    boot = {
      datastore_id = var.psp_e2e_runner.datastore_id
      interface    = "scsi0"
      size         = var.psp_e2e_runner.disk_size
      file_id      = local.psp_image_file_id
      file_format  = "raw"
      ssd          = false
      discard      = "ignore"
    }
  }

  network_devices = {
    net0 = {
      bridge      = var.psp_e2e_runner.bridge
      mac_address = var.psp_e2e_runner.mac_address
      vlan_id     = var.psp_e2e_runner.vlan_id
      firewall    = var.psp_e2e_runner.firewall
    }
  }

  ip_config = {
    ipv4_address = var.psp_e2e_runner.ipv4_address
    ipv4_gateway = var.psp_e2e_runner.ipv4_gateway
  }

  cloud_init_dns = {
    servers = var.psp_e2e_runner.dns_servers
  }

  cloud_init_datastore_id = coalesce(var.psp_e2e_runner.cloud_init_datastore_id, var.psp_e2e_runner.datastore_id)
  cloud_init_user         = var.cloud_init_user
  ssh_keys                = [local.ssh_public_key, local.ssh_public_key_new]

  started       = true
  start_on_boot = true

  # Guest agent is installed on the e2e VMs and enabled in Proxmox (CODE-147).
  # Caution: a new VM created from the cloud image has no qemu-guest-agent, so the provider
  # waits for it on create — create with agent_enabled = false first, install qemu-guest-agent,
  # then flip to true (or accept the create timeout).
  agent_enabled = true

  tags = ["runner", "e2e"]
}

module "gen8_e2e_runner_vm" {
  count  = var.create_gen8_e2e_runner ? 1 : 0
  source = "github.com/dark-vex/terraform-proxmox-vm?ref=ea5d8f8c164aded71538a45ab978f574bbbbe5b4" # v1.3.0
  providers = {
    proxmox = proxmox.hpelvisor
  }

  name        = var.gen8_e2e_runner.name
  vmid        = var.gen8_e2e_runner.vmid
  node_name   = var.gen8_runner.node_name
  description = "Self-hosted GitHub Actions e2e runner (CODE-146)"

  cpu_cores   = var.gen8_e2e_runner.cpu_cores
  cpu_sockets = var.gen8_e2e_runner.cpu_sockets
  cpu_type    = "host"
  memory      = var.gen8_e2e_runner.memory

  disks = {
    boot = {
      datastore_id = var.gen8_e2e_runner.datastore_id
      interface    = "scsi0"
      size         = var.gen8_e2e_runner.disk_size
      file_id      = local.gen8_image_file_id
      file_format  = "raw"
      ssd          = false
      discard      = "ignore"
    }
  }

  network_devices = {
    net0 = {
      bridge      = var.gen8_e2e_runner.bridge
      mac_address = var.gen8_e2e_runner.mac_address
      vlan_id     = var.gen8_e2e_runner.vlan_id
      firewall    = var.gen8_e2e_runner.firewall
    }
  }

  ip_config = {
    ipv4_address = var.gen8_e2e_runner.ipv4_address
    ipv4_gateway = var.gen8_e2e_runner.ipv4_gateway
  }

  cloud_init_dns = {
    servers = var.gen8_e2e_runner.dns_servers
  }

  cloud_init_datastore_id = coalesce(var.gen8_e2e_runner.cloud_init_datastore_id, var.gen8_e2e_runner.datastore_id)
  cloud_init_user         = var.cloud_init_user
  ssh_keys                = [local.ssh_public_key, local.ssh_public_key_new]

  started       = true
  start_on_boot = true

  # Guest agent is installed on the e2e VMs and enabled in Proxmox (CODE-147).
  # Caution: a new VM created from the cloud image has no qemu-guest-agent, so the provider
  # waits for it on create — create with agent_enabled = false first, install qemu-guest-agent,
  # then flip to true (or accept the create timeout).
  agent_enabled = true

  tags = ["runner", "e2e"]
}
