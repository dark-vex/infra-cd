terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/hetzner/terraform.tfstate"
    workspace_key_prefix = "stacks/hetzner/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_version = ">= 1.11"
}

terraform {
  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "1.71.0"
    }

    onepassword = {
      source  = "1Password/onepassword"
      version = "3.5.0"
    }
  }
}

provider "hcloud" {
  token = data.onepassword_item.hcloud_token.password
}

provider "onepassword" {
  # Speciry url or token
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token

  # The following env variable can be used as alternative of url and token
  # OP_CONNECT_TOKEN
  # OP_CONNECT_HOST
  #token = data.external.login_in_one_password.result.token

}

variable "onepassword_token" {
  sensitive = true
}

variable "onepassword_endpoint" {
  sensitive = true
}

# proof
