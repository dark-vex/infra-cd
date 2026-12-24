# Cloud images and LXC templates for gozzi-01-bio and hpelvisor

# ============================================================================
# gozzi-01-bio images
# ============================================================================

# Ubuntu 24.04 LXC template
resource "proxmox_download_file" "gozzi_ubuntu_24_04_lxc" {
  provider     = proxmox.gozzi_pve
  content_type = "vztmpl"
  datastore_id = "local"
  #node_name    = "gozzi-01-bio"
  node_name          = "gozzi-pve"
  url                = "https://download.proxmox.com/images/system/ubuntu-24.04-standard_24.04-2_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "45c2978e6b97fe292ada95fe06834276015e5739a594db4de2fdfd830fa0c37942e8ae118fc1e32ffd9154b3f9378b592738b668ea3957db41f2907b86f219de"
}

## Ubuntu 22.04 LXC template
resource "proxmox_download_file" "gozzi_ubuntu_22_04_lxc" {
  provider     = proxmox.gozzi_pve
  content_type = "vztmpl"
  datastore_id = "local"
  #node_name    = "gozzi-01-bio"
  node_name          = "gozzi-pve"
  url                = "https://download.proxmox.com/images/system/ubuntu-22.04-standard_22.04-1_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "cf617c11232c3fbce1ba9f7146ac194561411c292c445b2a5c9affe5f09729f5c38315619de4d649ff63e31dd5b536ea081fdde1b7792e6e521d1694ac7c9cb8"
}

moved {
  from = proxmox_virtual_environment_download_file.gozzi_ubuntu_24_04_lxc
  to   = proxmox_download_file.gozzi_ubuntu_24_04_lxc
}

moved {
  from = proxmox_virtual_environment_download_file.gozzi_ubuntu_22_04_lxc
  to   = proxmox_download_file.gozzi_ubuntu_22_04_lxc
}

## Ubuntu 22.04 cloud image for VMs
resource "proxmox_virtual_environment_file" "gozzi_ubuntu_22_04_cloud" {
  provider     = proxmox.gozzi_pve
  content_type = "iso"
  datastore_id = "local"
  #node_name    = "gozzi-01-bio"
  node_name = "gozzi-pve"

  source_file {
    path      = "http://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img"
    file_name = "jammy-server-cloudimg-amd64.img"
  }
}

## Debian 13 Trixie cloud image for VMs
resource "proxmox_virtual_environment_file" "gozzi_debian_13_cloud" {
  provider     = proxmox.gozzi_pve
  content_type = "iso"
  datastore_id = "local"
  node_name    = "gozzi-pve"

  source_file {
    path      = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-amd64.raw"
    file_name = "debian-13-generic-amd64.img"
  }
}

# ============================================================================
# hpelvisor images
# ============================================================================

# Ubuntu 24.04 LXC template
resource "proxmox_download_file" "hpelvisor_ubuntu_24_04_lxc" {
  provider           = proxmox.hpelvisor
  content_type       = "vztmpl"
  datastore_id       = "local"
  node_name          = "hpelvisor"
  url                = "https://download.proxmox.com/images/system/ubuntu-24.04-standard_24.04-2_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "45c2978e6b97fe292ada95fe06834276015e5739a594db4de2fdfd830fa0c37942e8ae118fc1e32ffd9154b3f9378b592738b668ea3957db41f2907b86f219de"
}

## Ubuntu 22.04 LXC template
resource "proxmox_download_file" "hpelvisor_ubuntu_22_04_lxc" {
  provider           = proxmox.hpelvisor
  content_type       = "vztmpl"
  datastore_id       = "local"
  node_name          = "hpelvisor"
  url                = "https://download.proxmox.com/images/system/ubuntu-22.04-standard_22.04-1_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "cf617c11232c3fbce1ba9f7146ac194561411c292c445b2a5c9affe5f09729f5c38315619de4d649ff63e31dd5b536ea081fdde1b7792e6e521d1694ac7c9cb8"
}

moved {
  from = proxmox_virtual_environment_download_file.hpelvisor_ubuntu_24_04_lxc
  to   = proxmox_download_file.hpelvisor_ubuntu_24_04_lxc
}

moved {
  from = proxmox_virtual_environment_download_file.hpelvisor_ubuntu_22_04_lxc
  to   = proxmox_download_file.hpelvisor_ubuntu_22_04_lxc
}

## Ubuntu 22.04 cloud image for VMs
resource "proxmox_virtual_environment_file" "hpelvisor_ubuntu_22_04_cloud" {
  provider     = proxmox.hpelvisor
  content_type = "iso"
  datastore_id = "local"
  node_name    = "hpelvisor"

  source_file {
    path      = "http://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img"
    file_name = "jammy-server-cloudimg-amd64.img"
  }
}

## Debian 13 Trixie cloud image for VMs
resource "proxmox_virtual_environment_file" "hpelvisor_debian_13_cloud" {
  provider     = proxmox.hpelvisor
  content_type = "iso"
  datastore_id = "local"
  node_name    = "hpelvisor"

  source_file {
    path      = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-amd64.raw"
    file_name = "debian-13-generic-amd64.img"
  }
}
