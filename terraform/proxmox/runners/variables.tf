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
    disk_size               = optional(number, 15)
    cpu_cores               = optional(number, 6)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 12288)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
  })

  validation {
    condition     = var.psp_runner.disk_size >= 10 && var.psp_runner.disk_size <= 400
    error_message = "psp_runner: disk_size must be between 10 and 400 (GB)."
  }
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
    disk_size               = optional(number, 15)
    cpu_cores               = optional(number, 8)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 16400)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
  })

  validation {
    condition     = var.gen8_runner.disk_size >= 10 && var.gen8_runner.disk_size <= 400
    error_message = "gen8_runner: disk_size must be between 10 and 400 (GB)."
  }
}

# Dedicated e2e runners (CODE-146): one VM per Proxmox host, on the same node as the
# Terraform runner of that host (so the image download and the SSH override apply). They run
# the k3s e2e workflows, which need root on the host; the Terraform runners are sudo-less on
# purpose. A flag (not the sensitive object) decides whether the VM exists, because
# count/for_each cannot take sensitive values.
variable "create_psp_e2e_runner" {
  description = "Create the e2e runner VM on the PSP Proxmox host. Needs psp_e2e_runner."
  type        = bool
  default     = false
}

variable "create_gen8_e2e_runner" {
  description = "Create the e2e runner VM on the gen8 Proxmox host. Needs gen8_e2e_runner."
  type        = bool
  default     = false
}

variable "psp_e2e_runner" {
  description = "e2e runner VM on the PSP Proxmox host (node: psp_runner.node_name)."
  sensitive   = true
  default     = null
  type = object({
    name                    = string
    vmid                    = number
    bridge                  = string
    mac_address             = string
    datastore_id            = string
    cloud_init_datastore_id = optional(string)
    disk_size               = optional(number, 250)
    cpu_cores               = optional(number, 6)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 12288)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
    vlan_id                 = optional(number)
    firewall                = optional(bool, false)
  })

  validation {
    condition     = !var.create_psp_e2e_runner || var.psp_e2e_runner != null
    error_message = "create_psp_e2e_runner is true but psp_e2e_runner is not set."
  }

  validation {
    condition     = var.psp_e2e_runner == null ? true : can(regex("^[0-9A-Fa-f][02468AaCcEe](:[0-9A-Fa-f]{2}){5}$", var.psp_e2e_runner.mac_address))
    error_message = "psp_e2e_runner: mac_address must be a unicast MAC like 02:BB:CC:DD:EE:FF."
  }

  validation {
    condition     = var.psp_e2e_runner == null ? true : (var.psp_e2e_runner.ipv4_address == "dhcp" || (can(cidrnetmask(var.psp_e2e_runner.ipv4_address)) && var.psp_e2e_runner.ipv4_gateway != null))
    error_message = "psp_e2e_runner: ipv4_address must be dhcp, or a CIDR (address/prefix) with ipv4_gateway set."
  }

  validation {
    condition     = var.psp_e2e_runner == null ? true : (var.psp_e2e_runner.disk_size >= 100 && var.psp_e2e_runner.disk_size <= 400)
    error_message = "psp_e2e_runner: disk_size must be between 100 and 400 (GB)."
  }

  validation {
    condition     = var.psp_e2e_runner == null ? true : (var.psp_e2e_runner.vlan_id == null ? true : (var.psp_e2e_runner.vlan_id >= 1 && var.psp_e2e_runner.vlan_id <= 4094))
    error_message = "psp_e2e_runner: vlan_id must be between 1 and 4094."
  }

  validation {
    condition = var.psp_e2e_runner == null ? true : (
      lower(var.psp_e2e_runner.name) != lower(var.psp_runner.name) &&
      lower(var.psp_e2e_runner.name) != lower(var.gen8_runner.name) &&
      lower(var.psp_e2e_runner.mac_address) != lower(coalesce(var.psp_runner.mac_address, "-")) &&
      lower(var.psp_e2e_runner.mac_address) != lower(coalesce(var.gen8_runner.mac_address, "-")) &&
      var.psp_e2e_runner.vmid != var.psp_runner.vmid
    )
    error_message = "psp_e2e_runner: name, MAC address and VM ID must differ from the Terraform runner VMs."
  }
}

variable "gen8_e2e_runner" {
  description = "e2e runner VM on the gen8 Proxmox host (node: gen8_runner.node_name)."
  sensitive   = true
  default     = null
  type = object({
    name                    = string
    vmid                    = number
    bridge                  = string
    mac_address             = string
    datastore_id            = string
    cloud_init_datastore_id = optional(string)
    disk_size               = optional(number, 250)
    cpu_cores               = optional(number, 8)
    cpu_sockets             = optional(number, 2)
    memory                  = optional(number, 16400)
    ipv4_address            = optional(string, "dhcp")
    ipv4_gateway            = optional(string)
    dns_servers             = optional(list(string), [])
    vlan_id                 = optional(number)
    firewall                = optional(bool, false)
  })

  validation {
    condition     = !var.create_gen8_e2e_runner || var.gen8_e2e_runner != null
    error_message = "create_gen8_e2e_runner is true but gen8_e2e_runner is not set."
  }

  validation {
    condition     = var.gen8_e2e_runner == null ? true : can(regex("^[0-9A-Fa-f][02468AaCcEe](:[0-9A-Fa-f]{2}){5}$", var.gen8_e2e_runner.mac_address))
    error_message = "gen8_e2e_runner: mac_address must be a unicast MAC like 02:BB:CC:DD:EE:FF."
  }

  validation {
    condition     = var.gen8_e2e_runner == null ? true : (var.gen8_e2e_runner.ipv4_address == "dhcp" || (can(cidrnetmask(var.gen8_e2e_runner.ipv4_address)) && var.gen8_e2e_runner.ipv4_gateway != null))
    error_message = "gen8_e2e_runner: ipv4_address must be dhcp, or a CIDR (address/prefix) with ipv4_gateway set."
  }

  validation {
    condition     = var.gen8_e2e_runner == null ? true : (var.gen8_e2e_runner.disk_size >= 100 && var.gen8_e2e_runner.disk_size <= 400)
    error_message = "gen8_e2e_runner: disk_size must be between 100 and 400 (GB)."
  }

  validation {
    condition     = var.gen8_e2e_runner == null ? true : (var.gen8_e2e_runner.vlan_id == null ? true : (var.gen8_e2e_runner.vlan_id >= 1 && var.gen8_e2e_runner.vlan_id <= 4094))
    error_message = "gen8_e2e_runner: vlan_id must be between 1 and 4094."
  }

  validation {
    condition = var.gen8_e2e_runner == null ? true : (
      lower(var.gen8_e2e_runner.name) != lower(var.gen8_runner.name) &&
      lower(var.gen8_e2e_runner.name) != lower(var.psp_runner.name) &&
      lower(var.gen8_e2e_runner.mac_address) != lower(coalesce(var.gen8_runner.mac_address, "-")) &&
      lower(var.gen8_e2e_runner.mac_address) != lower(coalesce(var.psp_runner.mac_address, "-")) &&
      var.gen8_e2e_runner.vmid != var.gen8_runner.vmid
    )
    error_message = "gen8_e2e_runner: name, MAC address and VM ID must differ from the Terraform runner VMs."
  }

  validation {
    condition = var.gen8_e2e_runner == null ? true : var.psp_e2e_runner == null ? true : (
      lower(var.gen8_e2e_runner.name) != lower(var.psp_e2e_runner.name) &&
      lower(var.gen8_e2e_runner.mac_address) != lower(var.psp_e2e_runner.mac_address)
    )
    error_message = "gen8_e2e_runner: name and MAC address must differ from the other e2e runner VM."
  }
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
