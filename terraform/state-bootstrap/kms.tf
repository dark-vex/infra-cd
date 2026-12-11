# Customer-managed key: reading state needs kms:Decrypt on top of s3:GetObject,
# which gives a second, separately logged control (CloudTrail KMS events).
resource "aws_kms_key" "state" {
  description             = "Terraform state encryption"
  enable_key_rotation     = true
  deletion_window_in_days = var.kms_deletion_window_days

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_kms_alias" "state" {
  name          = "alias/terraform-state"
  target_key_id = aws_kms_key.state.key_id
}
