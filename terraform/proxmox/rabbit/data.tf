locals {
  onepassword_vault = "66qfxcmgwlhutunx6slav6fyve"
}

ephemeral "onepassword_item" "rabbit_01_psp" {
  vault = local.onepassword_vault
  uuid  = "h7fhsftvpum7r4b3rnqznz4lym"
}

# Dedicated CI SSH key for bpg/proxmox SSH operations (CODE-150).
# Read ephemerally from 1Password (SSH Key item) so the private key never enters state.
ephemeral "onepassword_item" "proxmox_ci_ssh_key_psp" {
  vault = local.onepassword_vault
  title = "Proxmox CI SSH Key - PSP"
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
  proxmox_ci_ssh_key_psp = coalesce(trimspace(ephemeral.onepassword_item.proxmox_ci_ssh_key_psp.private_key_openssh))
}

# Read api_token ephemerally from the item's named "Terraform" section (CODE-182).
# coalesce(one(...)) fails closed on missing, blank, or duplicate api_token entries.
locals {
  _rabbit_01_psp_api_tokens = flatten([
    for s in ephemeral.onepassword_item.rabbit_01_psp.section : [
      for f in tolist(s.field) : f.value if f.label == "api_token" && trimspace(f.value) != ""
    ] if s.label == "Terraform"
  ])
  rabbit_01_psp_api_token = coalesce(one(local._rabbit_01_psp_api_tokens))
}

data "sops_file" "rabbit_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  rabbit_secrets = yamldecode(data.sops_file.rabbit_secrets.raw)
}
