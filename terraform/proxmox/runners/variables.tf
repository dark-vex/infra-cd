variable "onepassword_token" {
  description = "1Password Connect token"
  type        = string
  sensitive   = true
}

variable "onepassword_endpoint" {
  description = "1Password Connect endpoint URL"
  type        = string
  sensitive   = true
}

# Hostnames, IP addresses and MAC addresses are treated as sensitive (see the repo's
# CLAUDE.md), so the two runner VMs are described by sensitive variables supplied at apply
# time from an untracked runners.auto.tfvars (gitignored), never by committed values.
variable "psp_runner" {
  description = "New runner VM on the PSP Proxmox host."
  sensitive   = true
  type = object({
    name                    = string
    vmid                    = number
    node_name               = string
    bridge                  = string
    mac_address             = optional(string)
    datastore_id            = string
    cloud_init_datastore_id = optional(string)
    disk_size               = optional(number, 200)
    cpu_cores               = optional(number, 6)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 12288)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
  })
}

variable "gen8_runner" {
  description = "New runner VM on the gen8 Proxmox host."
  sensitive   = true
  type = object({
    name                    = string
    vmid                    = number
    node_name               = string
    bridge                  = string
    mac_address             = optional(string)
    datastore_id            = string
    cloud_init_datastore_id = optional(string)
    disk_size               = optional(number, 245)
    cpu_cores               = optional(number, 8)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 16400)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
  })
}

variable "cloud_init_user" {
  description = "Admin user created by cloud-init (ssh key only). The runner itself is installed under a separate, sudo-less user by the follow-up Ansible role."
  type        = string
  default     = "daniele"
}

variable "image_datastore_id" {
  description = "Proxmox datastore that holds ISO/cloud images on both hosts."
  type        = string
  default     = "local"
}

# Pinned to a dated Ubuntu release directory so the checksum below stays valid. To bump:
# pick a newer noble/release-YYYYMMDD directory, copy the amd64 .img line from its SHA256SUMS.
variable "ubuntu_image_url" {
  description = "Ubuntu 24.04 cloud image (dated release)."
  type        = string
  default     = "https://cloud-images.ubuntu.com/releases/noble/release-20261017/ubuntu-24.04-server-cloudimg-amd64.img"
}

variable "ubuntu_image_sha256" {
  description = "SHA-256 of ubuntu_image_url, from the release's SHA256SUMS."
  type        = string
  default     = "04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94"
}

# Optional: where Terraform reaches each Proxmox host from THIS workstation, when that is not
# the address the host reports for itself (a VPN or overlay address, for example). Values go
# in the gitignored runners.auto.tfvars, never in the repo. The SSH address is what the
# provider uses to import the cloud image into the VM's boot disk.
variable "psp_ssh_address" {
  description = "Address (no port) the provider uses to SSH to the PSP Proxmox host. Null = the provider's own lookup."
  type        = string
  default     = null
  sensitive   = true
}

variable "gen8_ssh_address" {
  description = "Address (no port) the provider uses to SSH to the gen8 Proxmox host. Null = the provider's own lookup."
  type        = string
  default     = null
  sensitive   = true
}

variable "psp_api_endpoint" {
  description = "API URL override for the PSP host (https://<address>:8006). Null = the hostname in 1Password."
  type        = string
  default     = null
  sensitive   = true
}

variable "gen8_api_endpoint" {
  description = "API URL override for the gen8 host (https://<address>:8006). Null = the hostname in 1Password."
  type        = string
  default     = null
  sensitive   = true
}
