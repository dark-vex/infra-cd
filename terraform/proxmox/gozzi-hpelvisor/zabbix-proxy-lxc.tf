module "gozzi_zabbix_proxy_lgu_lxc" {
  source = "github.com/dark-vex/terraform-proxmox-lxc?ref=49277d5e2d4eb8a5f3173e02965170aecde6711a" # v2.0.0
  providers = {
    proxmox = proxmox.gozzi_pve
  }

  hostname    = local.gozzi_hpelvisor_secrets.gozzi_pve.lxc.zabbix_proxy_lgu
  vmid        = 802
  node_name   = "gozzi-pve"
  description = "Zabbix active proxy - LGU site (CODE-167)"

  cpu_cores      = 2
  cpu_limit      = 2
  memory         = 1024
  swap           = 0
  disk_size      = 8
  disk_datastore = "local-zfs"

  template_file_id = proxmox_download_file.gozzi_ubuntu_24_04_lxc.id
  os_type          = "ubuntu"

  network_interfaces = {
    eth0 = {
      bridge       = "vmbr1"
      ipv4_address = local.gozzi_hpelvisor_secrets.gozzi_pve.lxc_net.zabbix_proxy_lgu
      ipv4_gateway = local.gozzi_hpelvisor_secrets.gozzi_pve.lxc_net.zabbix_proxy_lgu_gw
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

  tags = ["automation", "lxc", "monitoring", "zabbix-proxy"]
}
