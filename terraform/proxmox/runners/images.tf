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

# What the VMs boot from, composed from inputs that do not change when the image is bumped
# (datastore, content type, file name) instead of proxmox_download_file.<x>.id. A url or
# checksum change replaces the download, which makes its .id "known after apply"; the VM
# module does not ignore disk.file_id (ForceNew), so passing .id would plan to replace every
# VM and prevent_destroy would fail the plan. This id is the same string the provider
# assigns (<datastore>:<content_type>/<file_name>), and the references keep the VM created
# after its image. Consequence: an image bump replaces only the download; existing VMs keep
# their cloned disks and only VMs created afterwards get the new image. Keep file_name
# fixed: changing it changes this id and replaces the VMs. See README, "Image bumps".
locals {
  psp_image_file_id  = "${proxmox_download_file.psp_ubuntu_24_04_cloud.datastore_id}:${proxmox_download_file.psp_ubuntu_24_04_cloud.content_type}/${proxmox_download_file.psp_ubuntu_24_04_cloud.file_name}"
  gen8_image_file_id = "${proxmox_download_file.gen8_ubuntu_24_04_cloud.datastore_id}:${proxmox_download_file.gen8_ubuntu_24_04_cloud.content_type}/${proxmox_download_file.gen8_ubuntu_24_04_cloud.file_name}"
}
