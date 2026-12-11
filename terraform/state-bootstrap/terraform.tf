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

  # No backend block on purpose, see README.md ("Bootstrap order"). The first
  # apply uses the local backend; the state is then moved into the bucket
  # this stack creates by adding a partial `backend "s3" {}` block in a
  # follow-up commit and running `terraform init -migrate-state`.
}
