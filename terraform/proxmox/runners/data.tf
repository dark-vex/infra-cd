locals {
  onepassword_vault = "66qfxcmgwlhutunx6slav6fyve"
}

ephemeral "onepassword_item" "rabbit_01_psp" {
  vault = local.onepassword_vault
  uuid  = "h7fhsftvpum7r4b3rnqznz4lym"
}

ephemeral "onepassword_item" "hpelvisor_bio" {
  vault = local.onepassword_vault
  uuid  = "cmkyqls725jew6l4ianyp5se6u"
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
  ssh_public_key     = data.onepassword_item.ssh_public_key.note_value
  ssh_public_key_new = data.onepassword_item.ssh_public_key_new.note_value
}

# Read api_token ephemerally from each item's named "Terraform" section (CODE-182).
# coalesce(one(...)) fails closed on missing, blank, or duplicate api_token entries.
locals {
  _rabbit_01_psp_api_tokens = flatten([
    for s in ephemeral.onepassword_item.rabbit_01_psp.section : [
      for f in tolist(s.field) : f.value if f.label == "api_token" && trimspace(f.value) != ""
    ] if s.label == "Terraform"
  ])
  rabbit_01_psp_api_token = coalesce(one(local._rabbit_01_psp_api_tokens))

  _hpelvisor_bio_api_tokens = flatten([
    for s in ephemeral.onepassword_item.hpelvisor_bio.section : [
      for f in tolist(s.field) : f.value if f.label == "api_token" && trimspace(f.value) != ""
    ] if s.label == "Terraform"
  ])
  hpelvisor_bio_api_token = coalesce(one(local._hpelvisor_bio_api_tokens))
}
