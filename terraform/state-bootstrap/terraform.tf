terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Needs the S3-native lockfile (use_lockfile) for the stacks that will use
  # the bucket this stack creates, introduced in 1.10; matches the CI pin.
  required_version = ">= 1.11"

  # The bucket and KMS key are passed at init time (they are sensitive and the
  # repository is public), see README.md ("Bootstrap order"):
  #   terraform init \
  #     -backend-config="bucket=<state bucket>" \
  #     -backend-config="kms_key_id=<KMS key ARN>"
  # kms_key_id must be the key ARN: the bucket policy denies any other value.
  backend "s3" {
    key          = "state-bootstrap/terraform.tfstate"
    region       = "eu-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
