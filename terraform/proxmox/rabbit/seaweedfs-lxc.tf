# Decommission the SeaweedFS test container (VM 809): nothing uses it, and it accepted requests
# without authentication. The module sets prevent_destroy; `removed` destroys it because the
# resource is no longer declared.
removed {
  from = module.rabbit_seaweedfs_lxc.proxmox_virtual_environment_container.this

  lifecycle {
    destroy = true
  }
}
