# netbox_primary_ip — wires each VM/LXC's already-registered netbox_ip_address
# as its NetBox-displayed primary IPv4, so the netbox.netbox Ansible dynamic
# inventory plugin can populate ansible_host from NetBox.
#
# Provider note (e-breuninger/netbox 5.3.0): netbox_virtual_machine has no
# writable primary_ip4 attribute (primary_ipv4/primary_ipv6 are read-only,
# computed values) — netbox_primary_ip is the correct, separate resource for
# this, referencing an existing netbox_ip_address + netbox_virtual_machine by
# id. No circular dependency: this resource only ever points at two
# already-created resources, it isn't itself referenced back by either.
#
# SCOPE GAP: this only covers the VMs/LXCs below, which have a
# netbox_ip_address resource in ipam.tf. Guests with no primary IP on purpose
# or for lack of a known address: the stopped guests with no stored value
# (rtmp1 VM, openstack x2, the two desktops, docker, pbs-gen8/gen9, the two
# sensor VMs, hpelvisor-teleport), the multi-NIC SophosXG VM (the firewall
# device holds its ports and addresses), and the cloud/public VPS
# records (except Hetzner mail2 below, whose NetBird wt0 overlay IP is set as
# primary so ansible/zabbix-hosts and ansible/zabbix-agent monitor it). Tracked
# in CODE-91 / CODE-120.
#
# The LUG web1, dckbio-1, mail2_bioadventures, prod_k3s_master and
# prod_k3s_worker1 were closed out below with static values (the discovery
# script no longer targets mail2_bioadventures and the two prod_k3s nodes, so
# it cannot overwrite them).
#
# CODE-91 closed out the running guests: satisfactory, satisfactory-shared,
# 3cx (BGY), 3cx (LUG), k3s, okd-singlenode, pve-backup and gen8-runner.
# They are no longer targeted by the discovery script. The stopped guests
# (web1 BGY, rtmp1, mon-lug, dolibarr-test) and test-mail followed, and squid
# now has its address on the running VM (the LXC takes over later, see ipam.tf).

resource "netbox_primary_ip" "rabbit_runner_vm" {
  ip_address_id      = netbox_ip_address.rabbit_runner_vm.id
  virtual_machine_id = netbox_virtual_machine.rabbit_runner_vm.id
}

resource "netbox_primary_ip" "rabbit_kubenuc_m3" {
  ip_address_id      = netbox_ip_address.rabbit_kubenuc_m3.id
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_m3.id
}

resource "netbox_primary_ip" "rabbit_kubenuc_w3" {
  ip_address_id      = netbox_ip_address.rabbit_kubenuc_w3.id
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_w3.id
}

resource "netbox_primary_ip" "rabbit_kubenuc_w4" {
  ip_address_id      = netbox_ip_address.rabbit_kubenuc_w4.id
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_w4.id
}

resource "netbox_primary_ip" "rabbit_kubenuc_m4" {
  ip_address_id      = netbox_ip_address.rabbit_kubenuc_m4.id
  virtual_machine_id = netbox_virtual_machine.rabbit_kubenuc_m4.id
}

resource "netbox_primary_ip" "rabbit_k3s_mitm" {
  ip_address_id      = netbox_ip_address.rabbit_k3s_mitm.id
  virtual_machine_id = netbox_virtual_machine.rabbit_k3s_mitm.id
}

resource "netbox_primary_ip" "rabbit_haproxy1_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_haproxy1.id
  virtual_machine_id = netbox_virtual_machine.rabbit_haproxy1_lxc.id
}

resource "netbox_primary_ip" "rabbit_graylog_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_graylog.id
  virtual_machine_id = netbox_virtual_machine.rabbit_graylog_lxc.id
}

resource "netbox_primary_ip" "rabbit_pbs_01_psp_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_pbs_01_psp.id
  virtual_machine_id = netbox_virtual_machine.rabbit_pbs_01_psp_lxc.id
}

# squid: the running VM (104) is canonical for now; the LXC (801) takes over
# later (see the note on netbox_ip_address.rabbit_squid_lxc in ipam.tf).
resource "netbox_primary_ip" "rabbit_squid_vm" {
  ip_address_id      = netbox_ip_address.rabbit_squid_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_squid_vm.id
}

resource "netbox_primary_ip" "gozzi_kubenuc_m2" {
  ip_address_id      = netbox_ip_address.gozzi_kubenuc_m2.id
  virtual_machine_id = netbox_virtual_machine.gozzi_kubenuc_m2.id
}

resource "netbox_primary_ip" "gozzi_kubenuc_w2" {
  ip_address_id      = netbox_ip_address.gozzi_kubenuc_w2.id
  virtual_machine_id = netbox_virtual_machine.gozzi_kubenuc_w2.id
}

resource "netbox_primary_ip" "gozzi_dolibarr" {
  ip_address_id      = netbox_ip_address.gozzi_dolibarr.id
  virtual_machine_id = netbox_virtual_machine.gozzi_dolibarr.id
}

resource "netbox_primary_ip" "gozzi_mail1" {
  ip_address_id      = netbox_ip_address.gozzi_mail1.id
  virtual_machine_id = netbox_virtual_machine.gozzi_mail1.id
}

resource "netbox_primary_ip" "hpelvisor_gitlab_lxc" {
  ip_address_id      = netbox_ip_address.hpelvisor_gitlab.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gitlab_lxc.id
}

resource "netbox_primary_ip" "gozzi_web1" {
  ip_address_id      = netbox_ip_address.gozzi_web1.id
  virtual_machine_id = netbox_virtual_machine.gozzi_web1.id
}

resource "netbox_primary_ip" "gozzi_dckbio_1" {
  ip_address_id      = netbox_ip_address.gozzi_dckbio_1.id
  virtual_machine_id = netbox_virtual_machine.gozzi_dckbio_1.id
}

resource "netbox_primary_ip" "rabbit_mail2_bioadventures" {
  ip_address_id      = netbox_ip_address.rabbit_mail2_bioadventures.id
  virtual_machine_id = netbox_virtual_machine.rabbit_mail2_bioadventures.id
}

resource "netbox_primary_ip" "hpelvisor_prod_k3s_master" {
  ip_address_id      = netbox_ip_address.hpelvisor_prod_k3s_master.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_prod_k3s_master.id
}

resource "netbox_primary_ip" "hpelvisor_prod_k3s_worker1" {
  ip_address_id      = netbox_ip_address.hpelvisor_prod_k3s_worker1.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_prod_k3s_worker1.id
}

resource "netbox_primary_ip" "rabbit_satisfactory_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_satisfactory_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_satisfactory_lxc.id
}

resource "netbox_primary_ip" "rabbit_satisfactory_shared_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_satisfactory_shared_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_satisfactory_shared_lxc.id
}

resource "netbox_primary_ip" "rabbit_3cx" {
  ip_address_id      = netbox_ip_address.rabbit_3cx.id
  virtual_machine_id = netbox_virtual_machine.rabbit_3cx.id
}

resource "netbox_primary_ip" "rabbit_k3s_vm" {
  ip_address_id      = netbox_ip_address.rabbit_k3s_vm.id
  virtual_machine_id = netbox_virtual_machine.rabbit_k3s_vm.id
}

resource "netbox_primary_ip" "gozzi_okd_singlenode" {
  ip_address_id      = netbox_ip_address.gozzi_okd_singlenode.id
  virtual_machine_id = netbox_virtual_machine.gozzi_okd_singlenode.id
}

resource "netbox_primary_ip" "gozzi_3cx_bioadventures" {
  ip_address_id      = netbox_ip_address.gozzi_3cx_bioadventures.id
  virtual_machine_id = netbox_virtual_machine.gozzi_3cx_bioadventures.id
}

resource "netbox_primary_ip" "gozzi_pve_backup" {
  ip_address_id      = netbox_ip_address.gozzi_pve_backup.id
  virtual_machine_id = netbox_virtual_machine.gozzi_pve_backup.id
}

resource "netbox_primary_ip" "hpelvisor_gen8_runner" {
  ip_address_id      = netbox_ip_address.hpelvisor_gen8_runner.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gen8_runner.id
}

resource "netbox_primary_ip" "rabbit_web1" {
  ip_address_id      = netbox_ip_address.rabbit_web1.id
  virtual_machine_id = netbox_virtual_machine.rabbit_web1.id
}

resource "netbox_primary_ip" "rabbit_rtmp1_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_rtmp1_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_rtmp1_lxc.id
}

resource "netbox_primary_ip" "gozzi_mon_lug_lxc" {
  ip_address_id      = netbox_ip_address.gozzi_mon_lug_lxc.id
  virtual_machine_id = netbox_virtual_machine.gozzi_mon_lug_lxc.id
}

resource "netbox_primary_ip" "gozzi_zabbix_proxy_lgu" {
  ip_address_id      = netbox_ip_address.gozzi_zabbix_proxy_lgu_eth0.id
  virtual_machine_id = netbox_virtual_machine.gozzi_zabbix_proxy_lgu.id
}

resource "netbox_primary_ip" "hpelvisor_netbird_lgu_2_lxc" {
  ip_address_id      = netbox_ip_address.hpelvisor_netbird_lgu_2_lxc_eth0.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_netbird_lgu_2_lxc.id
}

resource "netbox_primary_ip" "hpelvisor_dolibarr_test_lxc" {
  ip_address_id      = netbox_ip_address.hpelvisor_dolibarr_test_lxc.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_dolibarr_test_lxc.id
}

resource "netbox_primary_ip" "rabbit_test_mail_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_test_mail_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_test_mail_lxc.id
}

resource "netbox_primary_ip" "rabbit_netbird_bgy_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_netbird_bgy_lxc_eth0.id
  virtual_machine_id = netbox_virtual_machine.rabbit_netbird_bgy_lxc.id
}

resource "netbox_primary_ip" "rabbit_psp_e2e_runner_vm" {
  ip_address_id      = netbox_ip_address.rabbit_psp_e2e_runner_vm.id
  virtual_machine_id = netbox_virtual_machine.rabbit_psp_e2e_runner_vm.id
}

resource "netbox_primary_ip" "hpelvisor_gen8_e2e_runner" {
  ip_address_id      = netbox_ip_address.hpelvisor_gen8_e2e_runner.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_gen8_e2e_runner.id
}

resource "netbox_primary_ip" "hpelvisor_sensor_ubuntu24" {
  ip_address_id      = netbox_ip_address.hpelvisor_sensor_ubuntu24.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_sensor_ubuntu24.id
}

resource "netbox_primary_ip" "hpelvisor_openstack" {
  ip_address_id      = netbox_ip_address.hpelvisor_openstack.id
  virtual_machine_id = netbox_virtual_machine.hpelvisor_openstack.id
}

resource "netbox_primary_ip" "rabbit_pve_monitoring_lxc" {
  ip_address_id      = netbox_ip_address.rabbit_pve_monitoring_lxc.id
  virtual_machine_id = netbox_virtual_machine.rabbit_pve_monitoring_lxc.id
}

# Hetzner mail2: cloud VPS with no private LAN NIC; its NetBird wt0 address is
# set as primary so ansible/zabbix-hosts and ansible/zabbix-agent can monitor it
# over the overlay (CODE-120).
resource "netbox_primary_ip" "mail2" {
  ip_address_id      = netbox_ip_address.mail2_hetzner_netbird.id
  virtual_machine_id = netbox_virtual_machine.mail2.id
}

# dcknuc is a dcim.device, not a VM —
# netbox_primary_ip takes device_id for devices (6.0 merged the old
# netbox_device_primary_ip into it) and virtual_machine_id for VMs.
resource "netbox_primary_ip" "dcknuc" {
  ip_address_id = netbox_ip_address.dcknuc_eth0.id
  device_id     = netbox_device.dcknuc.id
}

# On-prem physical devices whose management/primary IPs already live in ipam.tf.
# All Ansible nb_inventory configs exclude devices (device_query_filters: id=0),
# so setting primary_ip4 here has no side effects on Zabbix/Ansible automation.

resource "netbox_primary_ip" "gozzi_01_lug" {
  ip_address_id = netbox_ip_address.gozzi_01_lug_vmbr3.id
  device_id     = netbox_device.gozzi_01_lug.id
}

resource "netbox_primary_ip" "hpelvisor" {
  ip_address_id = netbox_ip_address.hpelvisor_vmbr3.id
  device_id     = netbox_device.hpelvisor.id
}

resource "netbox_primary_ip" "rabbit_01_psp" {
  ip_address_id = netbox_ip_address.rabbit_01_psp_eno2.id
  device_id     = netbox_device.rabbit_01_psp.id
}

resource "netbox_primary_ip" "sophos_xg_lug" {
  ip_address_id = netbox_ip_address.sophos_xg_lug_port_1.id
  device_id     = netbox_device.sophos_xg_lug.id
}

resource "netbox_primary_ip" "sophos_xg_bgy" {
  ip_address_id = netbox_ip_address.sophos_xg_bgy_port_d.id
  device_id     = netbox_device.sophos_xg_bgy.id
}

resource "netbox_primary_ip" "cn15kpf2kw" {
  ip_address_id = netbox_ip_address.cn15kpf2kw_mgmt.id
  device_id     = netbox_device.cn15kpf2kw.id
}

resource "netbox_primary_ip" "ms01_mxp" {
  ip_address_id = netbox_ip_address.ms01_mxp_vmbr0.id
  device_id     = netbox_device.ms01_mxp.id
}

resource "netbox_primary_ip" "sophos_xg_mxp" {
  ip_address_id = netbox_ip_address.sophos_xg_mxp_port_1.id
  device_id     = netbox_device.sophos_xg_mxp.id
}
