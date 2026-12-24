# Cloud images and LXC templates for rabbit-01-psp

# ============================================================================
# rabbit-01-psp images
# ============================================================================

# Ubuntu 24.04 LXC template
resource "proxmox_download_file" "rabbit_ubuntu_24_04_lxc" {
  provider           = proxmox.rabbit
  content_type       = "vztmpl"
  datastore_id       = "local"
  node_name          = "rabbit-01-psp"
  url                = "https://download.proxmox.com/images/system/ubuntu-24.04-standard_24.04-2_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "45c2978e6b97fe292ada95fe06834276015e5739a594db4de2fdfd830fa0c37942e8ae118fc1e32ffd9154b3f9378b592738b668ea3957db41f2907b86f219de"
}

# Ubuntu 22.04 LXC template
resource "proxmox_download_file" "rabbit_ubuntu_22_04_lxc" {
  provider           = proxmox.rabbit
  content_type       = "vztmpl"
  datastore_id       = "local"
  node_name          = "rabbit-01-psp"
  url                = "https://download.proxmox.com/images/system/ubuntu-22.04-standard_22.04-1_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "cf617c11232c3fbce1ba9f7146ac194561411c292c445b2a5c9affe5f09729f5c38315619de4d649ff63e31dd5b536ea081fdde1b7792e6e521d1694ac7c9cb8"
}

# All LXC templates use HTTPS and official .aplinfo SHA-512 checksums (CODE-124).
# terraform-proxmox-lxc v2.0.0 ignores operating_system[0].template_file_id, so
# replacing a template download resource does not replace existing containers.
# Debian 12 LXC template (the NetBird routing peer). A hand-downloaded 12.7 template
# already sits on the host; this one is the current point release, under its own
# file name, so the two do not clash.
resource "proxmox_download_file" "rabbit_debian_12_lxc" {
  provider           = proxmox.rabbit
  content_type       = "vztmpl"
  datastore_id       = "local"
  node_name          = "rabbit-01-psp"
  url                = "https://download.proxmox.com/images/system/debian-12-standard_12.12-1_amd64.tar.zst"
  checksum_algorithm = "sha512"
  checksum           = "50c85eaaece677a3ebe01cc909b83872e9da2a22c29ae652838afce71e83222fdf40f6accecd7d52b180e912fc1f85ecdf7b3fc4d3027da4d865e509a9e76597"
}

moved {
  from = proxmox_virtual_environment_download_file.rabbit_ubuntu_24_04_lxc
  to   = proxmox_download_file.rabbit_ubuntu_24_04_lxc
}

moved {
  from = proxmox_virtual_environment_download_file.rabbit_ubuntu_22_04_lxc
  to   = proxmox_download_file.rabbit_ubuntu_22_04_lxc
}

# Ubuntu 22.04 cloud image for VMs
resource "proxmox_virtual_environment_file" "rabbit_ubuntu_22_04_cloud" {
  provider     = proxmox.rabbit
  content_type = "iso"
  datastore_id = "local"
  node_name    = "rabbit-01-psp"

  source_file {
    path      = "http://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img"
    file_name = "jammy-server-cloudimg-amd64.img"
  }
}

# Debian 11 cloud image
resource "proxmox_virtual_environment_file" "rabbit_debian_11_cloud" {
  provider     = proxmox.rabbit
  content_type = "iso"
  datastore_id = "local"
  node_name    = "rabbit-01-psp"

  source_file {
    path      = "https://cloud.debian.org/images/cloud/bullseye/latest/debian-11-genericcloud-amd64.qcow2"
    file_name = "debian-11-genericcloud-amd64.img"
  }
}
