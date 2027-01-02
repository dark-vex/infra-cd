terraform {
  # State backend (CODE-143/144, HCP Terraform incident). The bucket and the KMS key ARN are
  # secrets (public repository) and are passed at init time: terraform init
  # -backend-config="bucket=..." -backend-config="kms_key_id=<key ARN>". kms_key_id must be
  # the ARN: the bucket policy denies any other value.
  backend "s3" {
    key                  = "stacks/grafana/terraform.tfstate"
    workspace_key_prefix = "stacks/grafana/workspaces"
    region               = "eu-south-1"
    encrypt              = true
    use_lockfile         = true
  }

  required_version = ">= 1.11"

  required_providers {
    grafana = {
      source  = "grafana/grafana"
      version = "~> 5.0"
    }

    onepassword = {
      source  = "1Password/onepassword"
      version = "~> 3"
    }
  }
}

# ---------------------------------------------------------------------------
# 1Password: Grafana Cloud service account
#
# Create a 1Password item with:
#   - Website URL  = https://<your-stack>.grafana.net   (used as provider URL)
#   - Password     = glsa_<service-account-token>        (Editor role required)
#   - Section "Grafana Cloud", field "stack_id" = <numeric stack ID>
#     (required for grafana_apps_* App Platform resources on Grafana Cloud)
#
# Then replace the vault/uuid placeholders below with the actual UUIDs from
# your 1Password vault (visible in the item's URL or via `op item get`).
# ---------------------------------------------------------------------------
ephemeral "onepassword_item" "grafana" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  uuid  = "fnpmabehc3obdrdwbdosw63z6m"
}

# Read numeric stack_id ephemerally from the item's "Grafana Cloud" section (CODE-189).
# coalesce(one(...)) and regex() fail closed on missing, blank, duplicate, zero,
# negative, or non-numeric stack_id entries.
locals {
  _grafana_stack_ids = flatten([
    for s in ephemeral.onepassword_item.grafana.section : [
      for f in tolist(s.field) : f.value if f.label == "stack_id" && trimspace(f.value) != ""
    ] if s.label == "Grafana Cloud"
  ])
  grafana_stack_id = regex("^[1-9][0-9]*$", trimspace(coalesce(one(local._grafana_stack_ids))))
}

provider "grafana" {
  url      = ephemeral.onepassword_item.grafana.url
  auth     = ephemeral.onepassword_item.grafana.password
  stack_id = tonumber(local.grafana_stack_id)
}

provider "onepassword" {
  connect_url   = var.onepassword_endpoint
  connect_token = var.onepassword_token
}

variable "onepassword_token" {
  sensitive = true
}

variable "onepassword_endpoint" {
  sensitive = true
}

# proof
