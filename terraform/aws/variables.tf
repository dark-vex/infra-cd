variable "aws_access_key_id" {
  description = "AWS access key ID for the bucket-management role (passed by CI via TF_VAR_*; null locally to use ambient credentials)"
  type        = string
  sensitive   = true
  default     = null
}

variable "aws_secret_access_key" {
  description = "AWS secret access key for the bucket-management role (passed by CI via TF_VAR_*; null locally to use ambient credentials)"
  type        = string
  sensitive   = true
  default     = null
}

variable "aws_session_token" {
  description = "AWS STS session token for the bucket-management role (passed by CI via TF_VAR_*; null locally to use ambient credentials)"
  type        = string
  sensitive   = true
  default     = null
}

variable "region" {
  description = "AWS region these buckets live in (confirmed live via aws s3api get-bucket-location on 2026-09-13)"
  type        = string
  default     = "eu-south-1"
}
