# Decommission the SeaweedFS test container (VM 704): nothing uses it, and it accepted requests
# without authentication. The module sets prevent_destroy; `removed` destroys it because the
# resource is no longer declared.
removed {
  from = module.hpelvisor_seaweedfs_lxc.proxmox_virtual_environment_container.this

  lifecycle {
    destroy = true
  }
}
