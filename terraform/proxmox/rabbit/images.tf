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

# All LXC templates use HTTPS and official .aplinfo SHA-512 checksums (CODE-124).
# Unused Ubuntu 22.04 LXC template removed (CODE-175); zero modules referenced it.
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

# VM cloud images: pinned to dated immutable HTTPS releases with official checksums
# (matching the resource attributes in terraform/proxmox/runners/images.tf, CODE-175).
# Migrating from proxmox_virtual_environment_file to proxmox_download_file changes
# resource type (a moved block cannot bridge it), so removed { destroy = false }
# forgets the old state address without racing a destroy against the new create;
# overwrite_unmanaged = true lets the new download replace the existing file cleanly
# with a checksum-verified copy. Remove the removed blocks and flip overwrite_unmanaged
# back to false in a follow-up PR once applied.
# Any future VM referencing these images should compose
# "${res.datastore_id}:${res.content_type}/${res.file_name}" instead of res.id so
# future image bumps do not replace VMs (see runners/images.tf).
removed {
  from = proxmox_virtual_environment_file.rabbit_ubuntu_22_04_cloud
  lifecycle {
    destroy = false
  }
}

removed {
  from = proxmox_virtual_environment_file.rabbit_debian_11_cloud
  lifecycle {
    destroy = false
  }
}

# Ubuntu 22.04 cloud image for VMs
resource "proxmox_download_file" "rabbit_ubuntu_22_04_cloud" {
  provider            = proxmox.rabbit
  content_type        = "iso"
  datastore_id        = "local"
  node_name           = "rabbit-01-psp"
  url                 = "https://cloud-images.ubuntu.com/releases/jammy/release-20261213/ubuntu-22.04-server-cloudimg-amd64.img"
  file_name           = "jammy-server-cloudimg-amd64.img"
  checksum_algorithm  = "sha256"
  checksum            = "3b788f8261b332ecda073aae2d3eed458b54a824479c045a4902bc4861932143"
  overwrite           = false
  overwrite_unmanaged = true
}

# Debian 11 cloud image (bullseye reached LTS EOL in August 2026; pinned to its final
# build until retired in a follow-up if unused).
resource "proxmox_download_file" "rabbit_debian_11_cloud" {
  provider            = proxmox.rabbit
  content_type        = "iso"
  datastore_id        = "local"
  node_name           = "rabbit-01-psp"
  url                 = "https://cloud.debian.org/images/cloud/bullseye/20260821-2577/debian-11-genericcloud-amd64-20260821-2577.qcow2"
  file_name           = "debian-11-genericcloud-amd64.img"
  checksum_algorithm  = "sha512"
  checksum            = "eca21286cadc03444eba75c35c30869707c39867b7cd4a78fa315a021243e21898d2675f5de2c5d8bd1e33753d01a7364cd1f479dbcbd7ea83d72612219ffda5"
  overwrite           = false
  overwrite_unmanaged = true
}
