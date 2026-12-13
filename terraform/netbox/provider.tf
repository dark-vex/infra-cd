# The Connect token and endpoint come from the terraform-prod environment secrets (OP_TOKEN, OP_ENDPOINT).
provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

provider "netbox" {
  server_url = data.onepassword_item.netbox.url
  api_token  = data.onepassword_item.netbox.password
}

provider "sops" {}
