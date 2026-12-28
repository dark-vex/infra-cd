locals {
  onepassword_vault = "66qfxcmgwlhutunx6slav6fyve"
}

ephemeral "onepassword_item" "gozzi_01_bio" {
  vault = local.onepassword_vault
  uuid  = "mfukjucb7uuljtldpncj3erlz4"
}

ephemeral "onepassword_item" "hpelvisor_bio" {
  vault = local.onepassword_vault
  uuid  = "cmkyqls725jew6l4ianyp5se6u"
}

# Dedicated CI SSH key for bpg/proxmox SSH operations on BIO nodes (CODE-150).
# Read ephemerally from 1Password (SSH Key item) so the private key never enters state.
ephemeral "onepassword_item" "proxmox_ci_ssh_key_bio" {
  vault = local.onepassword_vault
  title = "Proxmox CI SSH Key - BIO"
}

data "onepassword_item" "ssh_public_key" {
  vault = local.onepassword_vault
  uuid  = "mdroj6xsbartnjo6f5atpyxfsy"
}

data "onepassword_item" "ssh_public_key_new" {
  vault = local.onepassword_vault
  uuid  = "ej2xghg37546ix5tclkkwse2l4"
}

locals {
  ssh_public_key         = data.onepassword_item.ssh_public_key.note_value
  ssh_public_key_new     = data.onepassword_item.ssh_public_key_new.note_value
  proxmox_ci_ssh_key_bio = coalesce(trimspace(ephemeral.onepassword_item.proxmox_ci_ssh_key_bio.private_key_openssh))
}

# Read api_token ephemerally from each item's named "Terraform" section (CODE-182).
# coalesce(one(...)) fails closed on missing, blank, or duplicate api_token entries.
locals {
  _gozzi_01_bio_api_tokens = flatten([
    for s in ephemeral.onepassword_item.gozzi_01_bio.section : [
      for f in tolist(s.field) : f.value if f.label == "api_token" && trimspace(f.value) != ""
    ] if s.label == "Terraform"
  ])
  gozzi_01_bio_api_token = coalesce(one(local._gozzi_01_bio_api_tokens))

  _hpelvisor_bio_api_tokens = flatten([
    for s in ephemeral.onepassword_item.hpelvisor_bio.section : [
      for f in tolist(s.field) : f.value if f.label == "api_token" && trimspace(f.value) != ""
    ] if s.label == "Terraform"
  ])
  hpelvisor_bio_api_token = coalesce(one(local._hpelvisor_bio_api_tokens))
}

data "sops_file" "gozzi_hpelvisor_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  gozzi_hpelvisor_secrets = yamldecode(data.sops_file.gozzi_hpelvisor_secrets.raw)
}
