# 1Password item for Terraform's own Auth0 M2M application (ephemeral auth
# only - never written to state; see CODE-182). The tenant domain lives in
# secrets.sops.yaml alongside every other FQDN-bearing resource attribute.
#
# Expected item shape (vault 66qfxcmgwlhutunx6slav6fyve, same vault every
# other Terraform-consumed 1Password item lives in):
#   - username = M2M application's Client ID
#   - password = M2M application's Client Secret
ephemeral "onepassword_item" "auth0" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  title = "Auth0 Terraform M2M"
}

data "sops_file" "auth0" {
  source_file = "secrets.sops.yaml"
}

locals {
  # Bare host: the auth0 provider's `domain` argument rejects a scheme.
  auth0_domain = trimprefix(trimsuffix(local.auth0_urls.auth0_domain, "/"), "https://")
  auth0_urls   = yamldecode(data.sops_file.auth0.raw)
}
