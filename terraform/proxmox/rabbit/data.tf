locals {
  onepassword_vault = "66qfxcmgwlhutunx6slav6fyve"
}

ephemeral "onepassword_item" "rabbit_01_psp" {
  vault = local.onepassword_vault
  uuid  = "h7fhsftvpum7r4b3rnqznz4lym"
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
# ephemeral.onepassword_item.rabbit_01_psp.section cannot read it (CODE-182).
# Keep setup-rabbit.sh until the owner moves api_token into a named section.
data "external" "rabbit_01_psp_token" {
  program = ["${path.module}/setup-rabbit.sh"]
}

data "sops_file" "rabbit_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  rabbit_secrets = yamldecode(data.sops_file.rabbit_secrets.raw)
}
