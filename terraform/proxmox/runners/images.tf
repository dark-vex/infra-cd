# Ubuntu 24.04 cloud image, checksum-verified by Proxmox on download. These are new
# resources, so adding the checksum does not force any replacement (unlike on the older
# download resources in the other proxmox stacks).
resource "proxmox_download_file" "psp_ubuntu_24_04_cloud" {
  provider            = proxmox.rabbit
  content_type        = "iso"
  datastore_id        = var.image_datastore_id
  node_name           = var.psp_runner.node_name
  url                 = var.ubuntu_image_url
  file_name           = "runner-ubuntu-24.04-cloudimg-amd64.img"
  checksum            = var.ubuntu_image_sha256
  checksum_algorithm  = "sha256"
  overwrite           = false
  overwrite_unmanaged = false
}

resource "proxmox_download_file" "gen8_ubuntu_24_04_cloud" {
  provider            = proxmox.hpelvisor
  content_type        = "iso"
  datastore_id        = var.image_datastore_id
  node_name           = var.gen8_runner.node_name
  url                 = var.ubuntu_image_url
  file_name           = "runner-ubuntu-24.04-cloudimg-amd64.img"
  checksum            = var.ubuntu_image_sha256
  checksum_algorithm  = "sha256"
  overwrite           = false
  overwrite_unmanaged = false
}
