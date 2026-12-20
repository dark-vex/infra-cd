data "sops_file" "aws_secrets" {
  source_file = "secrets.sops.yaml"
}

locals {
  aws_secrets = yamldecode(data.sops_file.aws_secrets.raw)
}
