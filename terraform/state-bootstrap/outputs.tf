# All sensitive on purpose: this repository is public, and the bucket name and
# the account ID inside every ARN are kept out of logs and git by convention.
# Read one explicitly: terraform output -raw state_bucket
output "state_bucket" {
  description = "Bucket for each stack's backend config (-backend-config=bucket=...)"
  value       = aws_s3_bucket.state.id
  sensitive   = true
}

output "kms_key_arn" {
  description = "Key for each stack's backend config (-backend-config=kms_key_id=...). Must be the ARN: the bucket policy denies any other value."
  value       = aws_kms_key.state.arn
  sensitive   = true
}

output "role_arns" {
  description = "Role per stack for aws-actions/configure-aws-credentials; store as GitHub secrets"
  value       = { for k, r in aws_iam_role.stack : k => r.arn }
  sensitive   = true
}

output "aws_manage_role_arn" {
  description = "IAM role ARN for terraform/aws provider OIDC auth; store as terraform-prod GitHub secret TF_AWS_MANAGE_ROLE"
  value       = aws_iam_role.aws_manage.arn
  sensitive   = true
}
