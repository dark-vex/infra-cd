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

# api_token is currently a top-level custom field (not in a section), so
# ephemeral.onepassword_item.<host>.section cannot read it (CODE-182).
# Keep setup-*.sh until the owner moves api_token into a named section.
data "external" "gozzi_01_bio_token" {
  program = ["${path.module}/setup-gozzi.sh"]
}

data "external" "hpelvisor_bio_token" {
  program = ["${path.module}/setup-hpelvisor.sh"]
}

data "sops_file" "gozzi_hpelvisor_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  gozzi_hpelvisor_secrets = yamldecode(data.sops_file.gozzi_hpelvisor_secrets.raw)
}
