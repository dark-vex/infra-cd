# Credentials come from the operator's own environment (AWS_PROFILE / SSO /
# AWS_ACCESS_KEY_ID...), never from 1Password or a data source: this stack
# bootstraps the state backend, so it must not depend on anything whose old
# value is sitting in HCP Terraform state (CODE-134).
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      managed-by = "terraform"
      stack      = "state-bootstrap"
    }
  }
}
