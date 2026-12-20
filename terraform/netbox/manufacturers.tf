import {
  to = netbox_manufacturer.aruba-hpe
  id = "1"
}

import {
  to = netbox_manufacturer.unifi
  id = "2"
}

import {
  to = netbox_manufacturer.hpe
  id = "3"
}

import {
  to = netbox_manufacturer.minisforum
  id = "4"
}

import {
  to = netbox_manufacturer.intel
  id = "5"
}

resource "netbox_manufacturer" "hpe" {
  name        = "HPE"
  slug        = "hpe"
  description = "HPE"
}

resource "netbox_manufacturer" "intel" {
  name        = "Intel"
  slug        = "intel"
  description = "Intel"
}

resource "netbox_manufacturer" "unifi" {
  name        = "Unifi"
  slug        = "unifi"
  description = "UniFi"
}

resource "netbox_manufacturer" "aruba-hpe" {
  name        = "Aruba HPE"
  slug        = "aruba-hpe"
  description = "Aruba HPE"
}

resource "netbox_manufacturer" "minisforum" {
  name        = "Minisforum"
  slug        = "minisforum"
  description = "MinisForum"
}

resource "netbox_device_type" "dl360_gen9" {
  manufacturer_id = netbox_manufacturer.hpe.id
  model           = "ProLiant DL360 Gen9"
  slug            = "proliant-dl360-gen9"
  u_height        = 1
  is_full_depth   = true
}

resource "netbox_device_type" "dl380e_gen8" {
  manufacturer_id = netbox_manufacturer.hpe.id
  model           = "ProLiant DL380e Gen8"
  slug            = "proliant-dl380e-gen8"
  u_height        = 2
  is_full_depth   = true
}

resource "netbox_device_type" "ms01" {
  manufacturer_id = netbox_manufacturer.minisforum.id
  model           = "MS-01"
  slug            = "ms-01"
  u_height        = 0
  is_full_depth   = false
}

resource "netbox_platform" "proxmox" {
  name = "Proxmox VE"
  slug = "proxmox-ve"
}

resource "netbox_platform" "debian" {
  name = "Debian"
  slug = "debian"
}

resource "netbox_platform" "ubuntu" {
  name = "Ubuntu"
  slug = "ubuntu"
}

resource "netbox_manufacturer" "sophos" {
  name = "Sophos"
  slug = "sophos"
}

resource "netbox_device_type" "sophos_xg" {
  manufacturer_id = netbox_manufacturer.sophos.id
  model           = "XG"
  slug            = "sophos-xg"
  u_height        = 1
  is_full_depth   = false
}

# dcknuc (MXP) — an Intel NUC7CJYH running Debian 13 + Docker, per repo owner.
resource "netbox_device_type" "nuc7cjyh" {
  manufacturer_id = netbox_manufacturer.intel.id
  model           = "NUC7CJYH"
  slug            = "nuc7cjyh"
  u_height        = 0
  is_full_depth   = false
}

# Aruba Instant On 1930 switch (CN15KPF2KW at Balerna) — imported from NetBox (ID 1)
import {
  to = netbox_device_type.aruba_1930_24p_poe
  id = "1"
}

resource "netbox_device_type" "aruba_1930_24p_poe" {
  manufacturer_id = netbox_manufacturer.aruba-hpe.id
  model           = "1930-24p-PoE"
  slug            = "1930-24p-gigabit-cl4-poe-4p-sfp-195w"
  u_height        = 1
  is_full_depth   = true
  description     = "1930 24p Gigabit CL4 PoE 4p SFP+ 195W"
}
