# NetBird routing peer for the BGY networks (CODE-123 follow-up).
#
# Zabbix reaches its monitored guests over NetBird, and there is no peer at BGY yet, so
# the LAN and DMZ guests are unreachable from it. This container has one leg on each
# network (eth0 on the LAN bridge, eth1 on the DMZ bridge), both static (DHCP guests
# drifted addresses once already), and routes the two subnets into the overlay. The
# NetBird side (group, setup key, network, router, policy) lives in infra-vpn; the client
# itself is installed by ansible/netbird-peer.
#
# Hostname and both addresses are in secrets.sops.yaml (lxc.netbird_bgy and
# lxc_net.netbird_bgy_lan / netbird_bgy_dmz, CIDR form); the gateway is the first address
# of the LAN subnet. Only eth0 has a gateway: a container has one default route.
#
# Proxmox-host manual step, once (why /dev/net/tun is NOT in Terraform): Proxmox VE
# restricts dev[n] passthrough on unprivileged LXCs to root@pam, and the proxmox.rabbit
# provider deliberately authenticates with a scoped API token instead of root@pam. Add
# these raw lxc.* keys to /etc/pve/lxc/808.conf on the Proxmox host and restart CT 808:
#   lxc.cgroup2.devices.allow: c 10:200 rwm
#   lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
# These raw lxc.* keys are not read back by the provider, so they cause no plan drift.
#
# RECREATING this container (a template bump, a new disk datastore, anything that forces
# replacement) loses those two lines AND the NetBird identity, and BGY routing is down
# until all three steps below are completed:
#   1. Re-add the two raw lxc.* lines to /etc/pve/lxc/808.conf on the Proxmox host and
#      restart CT 808.
#   2. Run ansible/netbird-peer/bootstrap.yml (introduced in the companion CODE-175
#      Ansible PR) once as root via the SSH keys provisioned below to create the
#      dedicated ansible sudo user and lock the root password.
#   3. Restore /etc/netbird/config.json from PBS backup (if preserving peer identity)
#      AND run ansible/netbird-peer/playbook.yml (installs the NetBird client, enables
#      IPv4 forwarding, and restores the nftables LAN/DMZ isolation unit). If no backup
#      is restored, provide a NEW setup key (the one-off key was consumed and is no
#      longer kept in infra-vpn).
module "rabbit_netbird_bgy_lxc" {
  source = "github.com/dark-vex/terraform-proxmox-lxc?ref=49277d5e2d4eb8a5f3173e02965170aecde6711a" # v2.0.0
  providers = {
    proxmox = proxmox.rabbit
  }

  hostname    = local.rabbit_secrets.lxc.netbird_bgy
  vmid        = 808
  node_name   = "rabbit-01-psp"
  description = "NetBird routing peer for the BGY LAN and DMZ (Zabbix reachability)"

  cpu_cores      = 2
  memory         = 512
  swap           = 0
  disk_size      = 8
  disk_datastore = "data-ssd2"

  template_file_id = proxmox_download_file.rabbit_debian_12_lxc.id
  os_type          = "debian"

  network_interfaces = {
    eth0 = {
      bridge       = "vmbr1"
      ipv4_address = local.rabbit_secrets.lxc_net.netbird_bgy_lan
      ipv4_gateway = cidrhost(local.rabbit_secrets.lxc_net.netbird_bgy_lan, 1)
    }
    eth1 = {
      bridge       = "vmbr2"
      ipv4_address = local.rabbit_secrets.lxc_net.netbird_bgy_dmz
    }
  }

  console = {}

  ssh_keys = [
    local.ssh_public_key,
    local.ssh_public_key_new
  ]
  # No root password set for new creates (CODE-175): bootstrap.yml (companion Ansible PR)
  # runs once via SSH key to create the dedicated ansible sudo user and lock root's
  # password. Because terraform-proxmox-lxc v2.0.0 ignores initialization[0].user_account
  # after create, this produces zero plan diff on existing CT 808 (its prior password
  # remains in historical state/on the running container until bootstrap.yml locks it;
  # data.onepassword_item.lxc_access is still read by other LXC modules in this stack).
  unprivileged = true

  started       = true
  start_on_boot = true

  manage_user_account = true

  tags = ["automation", "lxc", "netbird", "vpn"]
}
