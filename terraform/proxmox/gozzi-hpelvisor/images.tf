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

# Unused Ubuntu 22.04 LXC template removed (CODE-175); zero modules referenced it.
moved {
  from = proxmox_virtual_environment_download_file.gozzi_ubuntu_24_04_lxc
  to   = proxmox_download_file.gozzi_ubuntu_24_04_lxc
}

# VM cloud images: pinned to dated immutable HTTPS releases with official checksums
# (matching terraform/proxmox/runners/images.tf, CODE-175).
# Dated file_name values are a one-off dodge for the pre-existing unmanaged rolling
# files on local:iso/: when checksum is set and a same-named file already exists,
# Proxmox VE aborts with "TASK ERROR: checksum mismatch" instead of "file already
# exists", so bpg/proxmox v0.127's overwrite_unmanaged = true deletion path never
# triggers. Once managed here, future bumps should keep file_name fixed and update
# only url/checksum so any future VM composing
# "${res.datastore_id}:${res.content_type}/${res.file_name}" (instead of res.id)
# avoids replacement (see runners/images.tf).
## Ubuntu 22.04 cloud image for VMs
resource "proxmox_download_file" "gozzi_ubuntu_22_04_cloud" {
  provider     = proxmox.gozzi_pve
  content_type = "iso"
  datastore_id = "local"
  #node_name    = "gozzi-01-bio"
  node_name           = "gozzi-pve"
  url                 = "https://cloud-images.ubuntu.com/releases/jammy/release-20261213/ubuntu-22.04-server-cloudimg-amd64.img"
  file_name           = "jammy-server-cloudimg-amd64-20261213.img"
  checksum_algorithm  = "sha256"
  checksum            = "3b788f8261b332ecda073aae2d3eed458b54a824479c045a4902bc4861932143"
  overwrite           = false
  overwrite_unmanaged = false
}

## Debian 13 Trixie cloud image for VMs
resource "proxmox_download_file" "gozzi_debian_13_cloud" {
  provider            = proxmox.gozzi_pve
  content_type        = "iso"
  datastore_id        = "local"
  node_name           = "gozzi-pve"
  url                 = "https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-amd64-20261217-2695.raw"
  file_name           = "debian-13-generic-amd64-20261217-2695.img"
  checksum_algorithm  = "sha512"
  checksum            = "c7cb2190d19945ccc8f2d7ac4714298ac30cc34ed09e73b3aa3b8caa51ea96079c05c4ef52aa183855d93cc186bfc28905c0ed2354d895d805ca542bc15fc904"
  overwrite           = false
  overwrite_unmanaged = false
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

# Unused Ubuntu 22.04 LXC template removed (CODE-175); zero modules referenced it.
moved {
  from = proxmox_virtual_environment_download_file.hpelvisor_ubuntu_24_04_lxc
  to   = proxmox_download_file.hpelvisor_ubuntu_24_04_lxc
}

## Ubuntu 22.04 cloud image for VMs
resource "proxmox_download_file" "hpelvisor_ubuntu_22_04_cloud" {
  provider            = proxmox.hpelvisor
  content_type        = "iso"
  datastore_id        = "local"
  node_name           = "hpelvisor"
  url                 = "https://cloud-images.ubuntu.com/releases/jammy/release-20261213/ubuntu-22.04-server-cloudimg-amd64.img"
  file_name           = "jammy-server-cloudimg-amd64-20261213.img"
  checksum_algorithm  = "sha256"
  checksum            = "3b788f8261b332ecda073aae2d3eed458b54a824479c045a4902bc4861932143"
  overwrite           = false
  overwrite_unmanaged = false
}

## Debian 13 Trixie cloud image for VMs
resource "proxmox_download_file" "hpelvisor_debian_13_cloud" {
  provider            = proxmox.hpelvisor
  content_type        = "iso"
  datastore_id        = "local"
  node_name           = "hpelvisor"
  url                 = "https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-amd64-20261217-2695.raw"
  file_name           = "debian-13-generic-amd64-20261217-2695.img"
  checksum_algorithm  = "sha512"
  checksum            = "c7cb2190d19945ccc8f2d7ac4714298ac30cc34ed09e73b3aa3b8caa51ea96079c05c4ef52aa183855d93cc186bfc28905c0ed2354d895d805ca542bc15fc904"
  overwrite           = false
  overwrite_unmanaged = false
}
