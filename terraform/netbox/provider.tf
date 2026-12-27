provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

provider "netbox" {
  server_url = ephemeral.onepassword_item.netbox.url
  api_token  = ephemeral.onepassword_item.netbox.password
}

provider "sops" {}
