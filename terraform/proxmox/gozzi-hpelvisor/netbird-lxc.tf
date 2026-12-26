# Secondary NetBird routing peer for the LGU site (active/standby HA, CODE-176).
#
# Provides a standby routing peer on a separate Proxmox node from the primary router
# (lower-priority metric configured in infra-vpn).
#
# Prerequisite before `terraform apply`: create bridge `vmbr1` on hpelvisor matching
# gozzi-pve's LGU LAN bridge.
#
# Hostname, static IP, and gateway live in secrets.sops.yaml (hpelvisor.lxc.netbird_lgu_2,
# hpelvisor.lxc_net.netbird_lgu_2 / netbird_lgu_2_gw).
#
# Proxmox-host manual step, once (why /dev/net/tun is NOT in Terraform): Proxmox VE
# restricts dev[n] passthrough on unprivileged LXCs to root@pam, and the proxmox.hpelvisor
# provider deliberately authenticates with a scoped API token instead of root@pam. Add
# these raw lxc.* keys to /etc/pve/lxc/706.conf on hpelvisor and restart CT 706:
#   lxc.cgroup2.devices.allow: c 10:200 rwm
#   lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
# These raw lxc.* keys are not read back by the provider, so they cause no plan drift.
#
# RECREATING this container loses those two lines AND the NetBird peer identity until all
# three steps below are completed (requires the companion CODE-176 ansible/netbird-peer
# multi-host support; always pass `--limit` for the target peer):
#   1. Re-add the two raw lxc.* lines to /etc/pve/lxc/706.conf on hpelvisor and restart CT 706.
#   2. Run ansible/netbird-peer/bootstrap.yml --limit <peer> once as root via the SSH keys
#      provisioned below to create the dedicated ansible sudo user and lock root's password.
#   3. Stop netbird if running, restore /var/lib/netbird/default.json (preserving ownership
#      and permissions; credential-bearing material) from PBS backup if preserving identity,
#      then run ansible/netbird-peer/playbook.yml --limit <peer>. Without a backup, provide
#      a NEW one-off setup key (the previous key is consumed and removed after initial join).
module "hpelvisor_netbird_lgu_2_lxc" {
  source = "github.com/dark-vex/terraform-proxmox-lxc?ref=49277d5e2d4eb8a5f3173e02965170aecde6711a" # v2.0.0
  providers = {
    proxmox = proxmox.hpelvisor
  }

  hostname    = local.gozzi_hpelvisor_secrets.hpelvisor.lxc.netbird_lgu_2
  vmid        = 706
  node_name   = "hpelvisor"
  description = "Secondary NetBird routing peer for LGU (active/standby HA, CODE-176)"

  cpu_cores      = 2
  cpu_limit      = 2
  memory         = 512
  swap           = 0
  disk_size      = 8
  disk_datastore = "data-hdd"

  template_file_id = proxmox_download_file.hpelvisor_ubuntu_24_04_lxc.id
  os_type          = "ubuntu"

  network_interfaces = {
    eth0 = {
      bridge       = "vmbr1"
      ipv4_address = local.gozzi_hpelvisor_secrets.hpelvisor.lxc_net.netbird_lgu_2
      ipv4_gateway = local.gozzi_hpelvisor_secrets.hpelvisor.lxc_net.netbird_lgu_2_gw
    }
  }

  console = {}

  ssh_keys = [
    local.ssh_public_key,
    local.ssh_public_key_new
  ]
  # No root password set (CODE-175 hardening): bootstrap.yml runs once via SSH key to create
  # the dedicated ansible sudo user and lock root's password.
  unprivileged = true

  started       = true
  start_on_boot = true

  manage_user_account = true

  tags = ["automation", "lxc", "netbird", "vpn"]
}
