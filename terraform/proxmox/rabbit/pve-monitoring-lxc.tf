# Proxmox monitoring LXC for the BGY site (CODE-174): prometheus-pve-exporter + Grafana Alloy
# (ansible/pve-monitoring, run from AWX). It replaces the mon-bgy container that CODE-32
# decommissioned (it never ran the exporter). BGY is a standalone single-node cluster, and
# the node's own Proxmox API (tcp/8006) is not reachable from the LAN bridge, so the
# container has two legs, both static (a monitoring target must not drift):
#   eth0  LAN bridge  - SSH from AWX, Grafana Cloud, apt; the only default route
#   eth1  vmbr0       - the host-internal bridge on which the node itself answers; the
#                       exporter scrapes the node API there, with no routing or firewall rule
#
# Hostname and both addresses are in secrets.sops.yaml (lxc.pve_monitoring and
# lxc_net.pve_monitoring_lan / pve_monitoring_int, CIDR form); the gateway is the first
# address of the LAN subnet, as for the NetBird peer. Only eth0 has a gateway.
#
# The Proxmox user, token and ACLs are created once by hand on the node (they are not
# Terraform-managed; see ansible/CLAUDE.md, prerequisite 7). The module's user_account
# (SSH keys, root password) is applied only at creation: this container is created WITH it
# (manage_user_account = true), unlike mon-lug.
#
# Do not reuse the module name rabbit_mon_bgy_lxc: the removed {} block in lxc.tf still
# refers to the old container's address.
module "rabbit_pve_monitoring_lxc" {
  source = "github.com/dark-vex/terraform-proxmox-lxc?ref=49277d5e2d4eb8a5f3173e02965170aecde6711a" # v2.0.0
  providers = {
    proxmox = proxmox.rabbit
  }

  hostname    = local.rabbit_secrets.lxc.pve_monitoring
  vmid        = 810
  node_name   = "rabbit-01-psp"
  description = "Proxmox monitoring - BGY site (pve-exporter + Grafana Alloy)"

  cpu_cores      = 1
  memory         = 512
  swap           = 0
  disk_size      = 4
  disk_datastore = "data-ssd"

  template_file_id = proxmox_download_file.rabbit_ubuntu_24_04_lxc.id
  os_type          = "ubuntu"

  network_interfaces = {
    eth0 = {
      bridge       = "vmbr1"
      ipv4_address = local.rabbit_secrets.lxc_net.pve_monitoring_lan
      ipv4_gateway = cidrhost(local.rabbit_secrets.lxc_net.pve_monitoring_lan, 1)
    }
    eth1 = {
      bridge       = "vmbr0"
      ipv4_address = local.rabbit_secrets.lxc_net.pve_monitoring_int
    }
  }

  console = {}

  ssh_keys = [
    local.ssh_public_key,
    local.ssh_public_key_new
  ]
  password     = data.onepassword_item.lxc_access.password
  unprivileged = true

  started       = true
  start_on_boot = true

  manage_user_account = true

  tags = ["automation", "lxc", "monitoring"]
}
