# data "external" "login_in_one_password" {
#   program = ["${path.cwd}/setup.sh"]
#   program = ["./setup.sh"]
# }

ephemeral "onepassword_item" "hcloud_token" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  uuid  = "fog2zbfwo4r7ag5mgu5jftz7j4"
}

data "onepassword_item" "hcloud_hostname" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  uuid  = "m4dsdf2ndph7m67czape24qscy"
}

module "mail" {
  source = "github.com/dark-vex/terraform-hetzner-server?ref=6969586f42fe72d118d1299b9f62883b7ac8e86c" # v1.0.0

  name        = data.onepassword_item.hcloud_hostname.username
  server_type = "cx23"
  image       = "debian-10"
  location    = "nbg1"
  backups     = true

  delete_protection  = true
  rebuild_protection = true
}

moved {
  from = hcloud_server.mail
  to   = module.mail.hcloud_server.this
}

# Create a new SSH key
resource "hcloud_ssh_key" "default" {
  name       = "daniele"
  public_key = file("~/.ssh/id_rsa.pub")
}
