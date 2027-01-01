# ── Bergamo VMs — rabbit-01-psp cluster ──────────────────────────────────────
# All 15 QEMU VMs managed in terraform/proxmox/rabbit/vm.tf

resource "netbox_virtual_machine" "rabbit_web1" {
  name         = local.ips.vm_names.web1_vm
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 4096
  disk_size_mb = 112640
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_web1_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_web1.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_rtmp1_vm" {
  name         = local.ips.vm_names.rtmp1_vm
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 8
  memory_mb    = 8192
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_rtmp1_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_rtmp1_vm.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_kubenuc_w4" {
  name         = local.ips.vm_names.kubenuc_w4
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 16384
  disk_size_mb = 542720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_kubenuc_w4_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_w4.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_debian_desktop" {
  name         = local.ips.vm_names.debiandesktop
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 32768
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_debian_desktop_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_debian_desktop.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_3cx" {
  name         = local.ips.vm_names["3cx"]
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 40960
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_3cx_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_3cx.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_squid_vm" {
  name         = local.ips.vm_names.squid_vm
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 32768
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_squid_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_squid_vm.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_kubenuc_m4" {
  name         = local.ips.vm_names.kubenuc_m4
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 6144
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_kubenuc_m4_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_m4.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_mail2_bioadventures" {
  name         = local.ips.vm_names.mail2_bioadventures
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 6140
  disk_size_mb = 143360
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_mail2_bioadventures_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_mail2_bioadventures.id
  name               = "eth0"
}

# SophosXG VM — 6 NICs across all bridges
resource "netbox_virtual_machine" "rabbit_sophosxg_vm" {
  name         = local.ips.vm_names.sophosxg
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 6144
  disk_size_mb = 98304
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net0"
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net1" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net1"
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net2" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net2"
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net3" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net3"
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net4" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net4"
}

resource "netbox_virtual_machine_interface" "rabbit_sophosxg_net5" {
  virtual_machine_id = netbox_virtual_machine.rabbit_sophosxg_vm.id
  name               = "net5"
}

resource "netbox_virtual_machine" "rabbit_docker_vm" {
  name         = local.ips.vm_names.docker
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 8192
  disk_size_mb = 43008
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_docker_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_docker_vm.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_runner_vm" {
  name         = local.ips.vm_names.runner
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 12
  memory_mb    = 12288
  disk_size_mb = 204800
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_runner_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_runner_vm.id
  name               = "eth0"
}

# Dedicated e2e runner (CODE-146, terraform/proxmox/runners/, VMID 5002)
resource "netbox_virtual_machine" "rabbit_psp_e2e_runner_vm" {
  name         = local.ips.vm_names.psp_e2e_runner
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 12
  memory_mb    = 12288
  disk_size_mb = 256000
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_psp_e2e_runner_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_psp_e2e_runner_vm.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_k3s_vm" {
  name         = local.ips.vm_names.k3s_vm
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 16192
  disk_size_mb = 32768
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_k3s_vm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_k3s_vm.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_kubenuc_m3" {
  name         = local.ips.vm_names.kubenuc_m3
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 6144
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_kubenuc_m3_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_m3.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_kubenuc_w3" {
  name         = local.ips.vm_names.kubenuc_w3
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 16384
  disk_size_mb = 542720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_kubenuc_w3_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_w3.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_k3s_mitm" {
  name         = local.ips.vm_names.k3s_mitm_vm
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 8192
  disk_size_mb = 40960
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_k3s_mitm_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_k3s_mitm.id
  name               = "eth0"
}

# ── Bergamo LXCs — rabbit-01-psp cluster ─────────────────────────────────────
# 10 LXCs managed in terraform/proxmox/rabbit/{lxc,netbird-lxc}.tf

resource "netbox_virtual_machine" "rabbit_satisfactory_shared_lxc" {
  name         = local.ips.vm_names.satisfactory_shared_lxc
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 12288
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_satisfactory_shared_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_satisfactory_shared_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_haproxy1_lxc" {
  name         = local.ips.vm_names.haproxy1
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 2048
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_haproxy1_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_haproxy1_lxc.id
  name               = "eth0"
}

# test-mail: its address (local.ips.vms.test_mail, assigned in ipam.tf) is its own.
# The LXC used to be configured with graylog's address; CODE-98 moved it to a free
# one, and the value in secrets.sops.yaml was updated to match.
resource "netbox_virtual_machine" "rabbit_test_mail_lxc" {
  name         = local.ips.vm_names.test_mail
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_test_mail_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_test_mail_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_satisfactory_lxc" {
  name         = local.ips.vm_names.satisfactory_lxc
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 12288
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_satisfactory_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_satisfactory_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_graylog_lxc" {
  name         = local.ips.vm_names.graylog
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 16384
  disk_size_mb = 81920
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_graylog_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_graylog_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_pbs_01_psp_lxc" {
  name         = local.ips.vm_names.pbs_01_psp
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 4096
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_pbs_01_psp_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_pbs_01_psp_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_squid_lxc" {
  name         = local.ips.vm_names.squid_lxc
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_squid_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_squid_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "rabbit_rtmp1_lxc" {
  name         = local.ips.vm_names.rtmp1_lxc
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 8
  memory_mb    = 8192
  disk_size_mb = 30720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_rtmp1_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_rtmp1_lxc.id
  name               = "eth0"
}

# NetBird routing peer for BGY LAN + DMZ (CODE-123, terraform/proxmox/rabbit/netbird-lxc.tf, VMID 808)
resource "netbox_virtual_machine" "rabbit_netbird_bgy_lxc" {
  name         = local.ips.vm_names.netbird_bgy_lxc
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 512
  disk_size_mb = 8192
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_netbird_bgy_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_netbird_bgy_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine_interface" "rabbit_netbird_bgy_lxc_eth1" {
  virtual_machine_id = netbox_virtual_machine.rabbit_netbird_bgy_lxc.id
  name               = "eth1"
}

# Proxmox monitoring LXC for BGY (CODE-174, terraform/proxmox/rabbit/pve-monitoring-lxc.tf, VMID 810)
resource "netbox_virtual_machine" "rabbit_pve_monitoring_lxc" {
  name         = local.ips.vm_names.pve_monitoring
  cluster_id   = netbox_cluster.rabbit_01_psp.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 1
  memory_mb    = 512
  disk_size_mb = 4096
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.bgy.id
}

resource "netbox_virtual_machine_interface" "rabbit_pve_monitoring_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.rabbit_pve_monitoring_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine_interface" "rabbit_pve_monitoring_lxc_eth1" {
  virtual_machine_id = netbox_virtual_machine.rabbit_pve_monitoring_lxc.id
  name               = "eth1"
}

# ── Bio Rack VMs — gozzi-pve cluster ─────────────────────────────────────────
# 8 VMs managed in terraform/proxmox/gozzi-hpelvisor/gozzi_pve-generated.tf

resource "netbox_virtual_machine" "gozzi_okd_singlenode" {
  name         = local.ips.vm_names.okd_singlenode
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 32768
  disk_size_mb = 153600
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_okd_singlenode_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_okd_singlenode.id
  name               = "eth0"
}

# 3cx VM — dual-homed (vmbr1 + vmbr0)
resource "netbox_virtual_machine" "gozzi_3cx_bioadventures" {
  name         = local.ips.vm_names["3cx_bioadventures"]
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_3cx_bioadventures_net0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_3cx_bioadventures.id
  name               = "net0"
}

resource "netbox_virtual_machine_interface" "gozzi_3cx_bioadventures_net1" {
  virtual_machine_id = netbox_virtual_machine.gozzi_3cx_bioadventures.id
  name               = "net1"
}

resource "netbox_virtual_machine" "gozzi_dckbio_1" {
  name         = local.ips.vm_names.dckbio_1
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 8192
  disk_size_mb = 2170880 # 20+100+2000 GB
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_dckbio_1_net0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_dckbio_1.id
  name               = "net0"
}

resource "netbox_virtual_machine_interface" "gozzi_dckbio_1_wt0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_dckbio_1.id
  name               = "wt0"
  description        = "NetBird overlay"
}

resource "netbox_virtual_machine_interface" "gozzi_dckbio_1_tailscale0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_dckbio_1.id
  name               = "tailscale0"
  description        = "Tailscale overlay"
}

resource "netbox_virtual_machine" "gozzi_kubenuc_m2" {
  name         = local.ips.vm_names.kubenuc_m2
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 6144
  disk_size_mb = 20480
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_kubenuc_m2_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_kubenuc_m2.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "gozzi_kubenuc_w2" {
  name         = local.ips.vm_names.kubenuc_w2
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 16384
  disk_size_mb = 542720
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_kubenuc_w2_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_kubenuc_w2.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "gozzi_dolibarr" {
  name         = local.ips.vm_names.dolibarr
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 32768
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_dolibarr_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_dolibarr.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "gozzi_mail1" {
  name         = local.ips.vm_names.mail1
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 8192
  disk_size_mb = 92160 # 20+70 GB
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.zabbix_active_checks.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_mail1_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_mail1.id
  name               = "eth0"
}

# web1 — this host almost certainly has a static IP (no cloud-init drive,
# same guest-managed-static pattern as mail1/dolibarr), but it couldn't be
# confirmed: qemu-guest-agent isn't reachable (no `agent` key in its live
# Proxmox config, unlike mail1/dolibarr). Tagged ip_discovery_pending, not
# dhcp — dhcp means "this host actually uses DHCP", which isn't known here.
resource "netbox_virtual_machine" "gozzi_web1" {
  name         = local.ips.vm_names.web1
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 8192
  disk_size_mb = 348160 # 40+300 GB
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_web1_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_web1.id
  name               = "eth0"
}

# pve-backup — dual-homed (vmbr1 + vmbr3)
resource "netbox_virtual_machine" "gozzi_pve_backup" {
  name         = local.ips.vm_names.pve_backup
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 4096
  disk_size_mb = 1056768
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_pve_backup_net0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_pve_backup.id
  name               = "net0"
}

resource "netbox_virtual_machine_interface" "gozzi_pve_backup_net1" {
  virtual_machine_id = netbox_virtual_machine.gozzi_pve_backup.id
  name               = "net1"
}

resource "netbox_virtual_machine_interface" "gozzi_pve_backup_wt0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_pve_backup.id
  name               = "wt0"
  description        = "NetBird overlay"
}

# ── Bio Rack LXCs — gozzi-pve cluster ────────────────────────────────────────
# 3 LXCs managed in terraform/proxmox/gozzi-hpelvisor/{monitoring-lxc,pbs-gen9-lxc,zabbix-proxy-lxc}.tf

resource "netbox_virtual_machine" "gozzi_mon_lug_lxc" {
  name         = local.ips.vm_names.mon_lug_lxc
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 1
  memory_mb    = 512
  disk_size_mb = 4096
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_mon_lug_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_mon_lug_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine_interface" "gozzi_mon_lug_lxc_eth1" {
  virtual_machine_id = netbox_virtual_machine.gozzi_mon_lug_lxc.id
  name               = "eth1"
}

# CODE-14: adopted, previously untracked. Never started (task log shows
# exactly one vzcreate, 2026-05-14) - no `ip=` configured live, tagged
# ip_discovery_pending rather than dhcp.
resource "netbox_virtual_machine" "gozzi_pbs_gen9_lxc" {
  name         = local.ips.vm_names.pbs_gen9
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 2048
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_pbs_gen9_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_pbs_gen9_lxc.id
  name               = "eth0"
}

# Zabbix 7.0 active proxy (SQLite3) at LGU (CODE-167, terraform/proxmox/gozzi-hpelvisor/zabbix-proxy-lxc.tf, VMID 802)
resource "netbox_virtual_machine" "gozzi_zabbix_proxy_lgu" {
  name         = local.ips.vm_names.zabbix_proxy_lgu
  cluster_id   = netbox_cluster.gozzi_pve.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 1024
  disk_size_mb = 8192
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "gozzi_zabbix_proxy_lgu_eth0" {
  virtual_machine_id = netbox_virtual_machine.gozzi_zabbix_proxy_lgu.id
  name               = "eth0"
}

# ── Bio Rack VMs — hpelvisor cluster ─────────────────────────────────────────
# 9 VMs managed in terraform/proxmox/gozzi-hpelvisor/hpelvisor-generated.tf

resource "netbox_virtual_machine" "hpelvisor_gen8_runner" {
  name         = local.ips.vm_names.gen8_runner
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 16
  memory_mb    = 16400
  disk_size_mb = 250880
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_gen8_runner_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gen8_runner.id
  name               = "eth0"
}

# Dedicated e2e runner (CODE-146, terraform/proxmox/runners/, VMID 3002)
resource "netbox_virtual_machine" "hpelvisor_gen8_e2e_runner" {
  name         = local.ips.vm_names.gen8_e2e_runner
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 16
  memory_mb    = 16400
  disk_size_mb = 256000
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_gen8_e2e_runner_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gen8_e2e_runner.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_sensor_debian12" {
  name         = local.ips.vm_names.sensor_debian12
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 4096
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_sensor_debian12_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_sensor_debian12.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_prod_k3s_worker1" {
  name         = local.ips.vm_names.prod_k3s_worker1
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 12288
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_prod_k3s_worker1_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_prod_k3s_worker1.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_openstack" {
  name         = local.ips.vm_names.openstack
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 16454
  disk_size_mb = 318464
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_openstack_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_openstack.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_openstack_snap" {
  name         = local.ips.vm_names.openstack_snap
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 16454
  disk_size_mb = 11264
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_openstack_snap_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_openstack_snap.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_sensor_ubuntu24" {
  name         = local.ips.vm_names.sensor_ubuntu24
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 4
  memory_mb    = 8192
  disk_size_mb = 44032
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_sensor_ubuntu24_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_sensor_ubuntu24.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_prod_k3s_master" {
  name         = local.ips.vm_names.prod_k3s_master
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 4
  memory_mb    = 6144
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug, netbox_tag.kubernetes_node.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_prod_k3s_master_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_prod_k3s_master.id
  name               = "eth0"
}

# CODE-14: adopted, previously untracked. One interactive desktop session
# 2026-05-13, dormant since. No cloud-init/IP config live at all.
resource "netbox_virtual_machine" "hpelvisor_ubuntu_desktop" {
  name         = local.ips.vm_names.ubuntudesktop
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 8192
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_ubuntu_desktop_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_ubuntu_desktop.id
  name               = "eth0"
}

# ── Bio Rack LXCs — hpelvisor cluster ────────────────────────────────────────
# 2 LXCs: gitlab, dolibarr (hpelvisor-generated.tf)

resource "netbox_virtual_machine" "hpelvisor_gitlab_lxc" {
  name         = local.ips.vm_names.gitlab
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "active"
  vcpus        = 8
  memory_mb    = 12288
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_gitlab_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gitlab_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine" "hpelvisor_dolibarr_test_lxc" {
  name         = local.ips.vm_names.dolibarr_test
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 2048
  disk_size_mb = 51200
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug, netbox_tag.dhcp_reserved.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_dolibarr_test_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_dolibarr_test_lxc.id
  name               = "eth0"
}

# Secondary NetBird routing peer for LGU active/standby HA (CODE-176, terraform/proxmox/gozzi-hpelvisor/netbird-lxc.tf, VMID 706)
resource "netbox_virtual_machine" "hpelvisor_netbird_lgu_2_lxc" {
  name         = local.ips.vm_names.netbird_lgu_2_lxc
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 512
  disk_size_mb = 8192
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_netbird_lgu_2_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_netbird_lgu_2_lxc.id
  name               = "eth0"
}

# CODE-14: adopted, previously untracked. Ran continuously for ~26 days,
# stopped by a clean vzshutdown that lines up with hpelvisor's own last
# node reboot - "forgot to restart after maintenance", not abandoned.
# Originally imported stopped; later enabled at boot (commit 65b7022d).
resource "netbox_virtual_machine" "hpelvisor_teleport_lxc" {
  name         = local.ips.vm_names.teleport
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "active"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 10240
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.dhcp.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_teleport_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_teleport_lxc.id
  name               = "eth0"
}

# CODE-14: adopt LXC 400 (pbs-gen8-lxc). Live Proxmox hostname is
# identical to VM 1001's (pbs-gen8.bioadventures.eu) - NetBox enforces
# unique (cluster, tenant, name), so this NetBox-only display name
# diverges with a -lxc suffix even though the two objects' real Proxmox
# hostnames do not. First multi-NIC LXC in this repo's NetBox - no
# existing _eth1 precedent to copy; the pattern below just repeats the
# single-NIC shape per interface.
resource "netbox_virtual_machine" "hpelvisor_pbs_gen8_lxc" {
  name         = local.ips.vm_names.pbs_gen8_lxc
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.container.id
  platform_id  = netbox_platform.debian.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 2048
  tags         = [netbox_tag.tf_managed.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_pbs_gen8_lxc_eth0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_pbs_gen8_lxc.id
  name               = "eth0"
}

resource "netbox_virtual_machine_interface" "hpelvisor_pbs_gen8_lxc_eth1" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_pbs_gen8_lxc.id
  name               = "eth1"
}

# CODE-14: adopt VM 1001 (pbs-gen8). disk_size_mb sums both disks
# (10G boot + 1536G passthrough) * 1024, matching VM 950's precedent
# (its 200G+200G disks sum to 409600, i.e. GiB->MiB, not decimal GB).
# platform_id = ubuntu matches VM 950/951's precedent for live
# ostype=l26 on hpelvisor, not a debian guess.
resource "netbox_virtual_machine" "hpelvisor_pbs_gen8_vm" {
  name         = local.ips.vm_names.pbs_gen8_vm
  cluster_id   = netbox_cluster.hpelvisor.id
  role_id      = netbox_device_role.vps.id
  platform_id  = netbox_platform.ubuntu.id
  status       = "offline"
  vcpus        = 2
  memory_mb    = 4096
  disk_size_mb = 1583104
  tags         = [netbox_tag.tf_managed.slug, netbox_tag.ip_discovery_pending.slug]
  site_id      = netbox_site.lgu.id
}

resource "netbox_virtual_machine_interface" "hpelvisor_pbs_gen8_vm_net0" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_pbs_gen8_vm.id
  name               = "net0"
}

resource "netbox_virtual_machine_interface" "hpelvisor_pbs_gen8_vm_net1" {
  virtual_machine_id = netbox_virtual_machine.hpelvisor_pbs_gen8_vm.id
  name               = "net1"
}

# ── MAC address objects — one per interface with an inline mac_address ─────────

resource "netbox_mac_address" "rabbit_web1_eth0" {
  mac_address                  = "DA:23:0C:C5:9E:B5"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_web1_eth0.id
}

resource "netbox_mac_address" "rabbit_rtmp1_vm_eth0" {
  mac_address                  = "62:F1:59:86:4E:CC"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_rtmp1_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_kubenuc_w4_eth0" {
  mac_address                  = "BC:24:11:48:EC:DA"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_kubenuc_w4_eth0.id
}

resource "netbox_mac_address" "rabbit_debian_desktop_eth0" {
  mac_address                  = "52:52:89:53:D8:82"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_debian_desktop_eth0.id

}

resource "netbox_mac_address" "rabbit_3cx_eth0" {
  mac_address                  = "12:13:D7:17:29:47"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_3cx_eth0.id
}

resource "netbox_mac_address" "rabbit_squid_vm_eth0" {
  mac_address                  = "02:F9:1D:B5:04:81"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_squid_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_kubenuc_m4_eth0" {
  mac_address                  = "BC:24:11:68:17:AE"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_kubenuc_m4_eth0.id
}

resource "netbox_mac_address" "rabbit_mail2_bioadventures_eth0" {
  mac_address                  = "52:54:00:A9:D5:FE"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_mail2_bioadventures_eth0.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net0" {
  mac_address                  = "96:12:B3:18:B2:5F"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net0.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net1" {
  mac_address                  = "2E:EF:18:82:EE:E7"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net1.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net2" {
  mac_address                  = "7A:C6:CE:5B:72:A9"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net2.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net3" {
  mac_address                  = "7E:17:FD:9A:6B:6B"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net3.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net4" {
  mac_address                  = "3A:92:BC:01:6B:FB"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net4.id
}

resource "netbox_mac_address" "rabbit_sophosxg_net5" {
  mac_address                  = "76:04:05:C4:F0:C7"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_sophosxg_net5.id
}

resource "netbox_mac_address" "rabbit_docker_vm_eth0" {
  mac_address                  = "9A:B3:A9:E3:51:66"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_docker_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_runner_vm_eth0" {
  mac_address                  = "BC:24:11:E7:C2:47"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_runner_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_psp_e2e_runner_vm_eth0" {
  mac_address                  = "02:78:AE:25:E5:F7"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_psp_e2e_runner_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_k3s_vm_eth0" {
  mac_address                  = "4A:9C:4A:6C:50:93"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_k3s_vm_eth0.id
}

resource "netbox_mac_address" "rabbit_kubenuc_m3_eth0" {
  mac_address                  = "BC:24:11:6B:E5:76"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_kubenuc_m3_eth0.id
}

resource "netbox_mac_address" "rabbit_kubenuc_w3_eth0" {
  mac_address                  = "BC:24:11:25:10:EA"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_kubenuc_w3_eth0.id
}

resource "netbox_mac_address" "rabbit_k3s_mitm_eth0" {
  mac_address                  = "BC:24:11:21:A0:A1"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_k3s_mitm_eth0.id
}

resource "netbox_mac_address" "rabbit_satisfactory_shared_lxc_eth0" {
  mac_address                  = "BC:24:11:91:18:13"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_satisfactory_shared_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_haproxy1_lxc_eth0" {
  mac_address                  = "BC:24:11:D1:06:0F"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_haproxy1_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_test_mail_lxc_eth0" {
  mac_address                  = "BC:24:11:F4:F9:86"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_test_mail_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_satisfactory_lxc_eth0" {
  mac_address                  = "BC:24:11:56:15:A6"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_satisfactory_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_graylog_lxc_eth0" {
  mac_address                  = "BC:24:11:41:A8:4A"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_graylog_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_pbs_01_psp_lxc_eth0" {
  mac_address                  = "BC:24:11:D1:13:50"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_pbs_01_psp_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_squid_lxc_eth0" {
  mac_address                  = "BC:24:11:E3:04:A9"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_squid_lxc_eth0.id
}

resource "netbox_mac_address" "gozzi_okd_singlenode_eth0" {
  mac_address                  = "BC:24:11:89:55:B1"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_okd_singlenode_eth0.id
}

resource "netbox_mac_address" "gozzi_3cx_bioadventures_net0" {
  mac_address                  = "52:54:00:7D:02:28"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_3cx_bioadventures_net0.id
}

resource "netbox_mac_address" "gozzi_3cx_bioadventures_net1" {
  mac_address                  = "52:54:00:6A:DB:10"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_3cx_bioadventures_net1.id
}

resource "netbox_mac_address" "gozzi_dckbio_1_net0" {
  mac_address                  = "BC:24:11:AF:DE:D1"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_dckbio_1_net0.id
}

resource "netbox_mac_address" "gozzi_kubenuc_m2_eth0" {
  mac_address                  = "BC:24:11:63:66:14"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_kubenuc_m2_eth0.id
}

resource "netbox_mac_address" "gozzi_kubenuc_w2_eth0" {
  mac_address                  = "BC:24:11:F9:FF:F6"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_kubenuc_w2_eth0.id
}

resource "netbox_mac_address" "gozzi_dolibarr_eth0" {
  mac_address                  = "52:54:00:32:1E:F9"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_dolibarr_eth0.id
}

resource "netbox_mac_address" "gozzi_mail1_eth0" {
  mac_address                  = "52:54:00:61:90:56"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_mail1_eth0.id
}

resource "netbox_mac_address" "gozzi_web1_eth0" {
  mac_address                  = "52:54:00:00:54:E9"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_web1_eth0.id
}

resource "netbox_mac_address" "gozzi_pve_backup_net0" {
  mac_address                  = "BC:24:11:E5:E0:94"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_pve_backup_net0.id
}

resource "netbox_mac_address" "gozzi_pve_backup_net1" {
  mac_address                  = "BC:24:11:F8:F5:CF"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_pve_backup_net1.id
}

resource "netbox_mac_address" "hpelvisor_gen8_runner_eth0" {
  mac_address                  = "BC:24:11:11:99:ED"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_gen8_runner_eth0.id
}

resource "netbox_mac_address" "hpelvisor_gen8_e2e_runner_eth0" {
  mac_address                  = "02:25:EB:EF:25:90"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_gen8_e2e_runner_eth0.id
}

resource "netbox_mac_address" "hpelvisor_sensor_debian12_eth0" {
  mac_address                  = "BC:24:11:9F:83:9D"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_sensor_debian12_eth0.id
}

resource "netbox_mac_address" "hpelvisor_prod_k3s_worker1_eth0" {
  mac_address                  = "52:54:00:5B:BF:E3"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_prod_k3s_worker1_eth0.id
}

resource "netbox_mac_address" "hpelvisor_openstack_eth0" {
  mac_address                  = "BC:24:11:00:09:6D"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_openstack_eth0.id
}

resource "netbox_mac_address" "hpelvisor_openstack_snap_eth0" {
  mac_address                  = "BC:24:11:3F:AC:17"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_openstack_snap_eth0.id
}

resource "netbox_mac_address" "hpelvisor_sensor_ubuntu24_eth0" {
  mac_address                  = "BC:24:11:6A:1D:97"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_sensor_ubuntu24_eth0.id
}

resource "netbox_mac_address" "hpelvisor_prod_k3s_master_eth0" {
  mac_address                  = "52:54:00:50:9E:8B"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_prod_k3s_master_eth0.id
}

resource "netbox_mac_address" "hpelvisor_gitlab_lxc_eth0" {
  mac_address                  = "BC:24:11:CB:4F:4F"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_gitlab_lxc_eth0.id
}

resource "netbox_mac_address" "hpelvisor_dolibarr_test_lxc_eth0" {
  mac_address                  = "BC:24:11:BE:28:FA"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_dolibarr_test_lxc_eth0.id
}

resource "netbox_mac_address" "gozzi_pbs_gen9_lxc_eth0" {
  mac_address                  = "BC:24:11:60:3A:2E"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_pbs_gen9_lxc_eth0.id
}

resource "netbox_mac_address" "hpelvisor_ubuntu_desktop_eth0" {
  mac_address                  = "BC:24:11:FB:81:2F"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_ubuntu_desktop_eth0.id
}

resource "netbox_mac_address" "hpelvisor_teleport_lxc_eth0" {
  mac_address                  = "BC:24:11:A6:9B:D5"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_teleport_lxc_eth0.id
}

resource "netbox_mac_address" "hpelvisor_pbs_gen8_lxc_eth0" {
  mac_address                  = "BC:24:11:1F:F7:4B"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_pbs_gen8_lxc_eth0.id
}

resource "netbox_mac_address" "hpelvisor_pbs_gen8_lxc_eth1" {
  mac_address                  = "BC:24:11:B2:24:66"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_pbs_gen8_lxc_eth1.id
}

resource "netbox_mac_address" "hpelvisor_pbs_gen8_vm_net0" {
  mac_address                  = "BC:24:11:AC:7B:CC"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_pbs_gen8_vm_net0.id
}

resource "netbox_mac_address" "gozzi_mon_lug_lxc_eth0" {
  mac_address                  = "BC:24:11:93:E9:D2"
  virtual_machine_interface_id = netbox_virtual_machine_interface.gozzi_mon_lug_lxc_eth0.id
}

resource "netbox_mac_address" "hpelvisor_netbird_lgu_2_lxc_eth0" {
  mac_address                  = "BC:24:11:50:2F:36"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_netbird_lgu_2_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_netbird_bgy_lxc_eth0" {
  mac_address                  = "BC:24:11:F5:D5:BC"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_netbird_bgy_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_netbird_bgy_lxc_eth1" {
  mac_address                  = "BC:24:11:8C:32:57"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_netbird_bgy_lxc_eth1.id
}

resource "netbox_mac_address" "rabbit_pve_monitoring_lxc_eth0" {
  mac_address                  = "BC:24:11:70:64:12"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_pve_monitoring_lxc_eth0.id
}

resource "netbox_mac_address" "rabbit_pve_monitoring_lxc_eth1" {
  mac_address                  = "BC:24:11:EE:26:D5"
  virtual_machine_interface_id = netbox_virtual_machine_interface.rabbit_pve_monitoring_lxc_eth1.id
}

resource "netbox_mac_address" "hpelvisor_pbs_gen8_vm_net1" {
  mac_address                  = "BC:24:11:50:C1:A8"
  virtual_machine_interface_id = netbox_virtual_machine_interface.hpelvisor_pbs_gen8_vm_net1.id
}
