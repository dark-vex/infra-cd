ephemeral "onepassword_item" "nextcloud_backup" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  uuid  = "d3ry57jkk47zpmmckeykhwzhry"
}

data "sops_file" "backblaze_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  backblaze_secrets = yamldecode(nonsensitive(data.sops_file.backblaze_secrets.raw))
}
