data "aws_caller_identity" "current" {}

# Explicit, but deliberately identical in effect to the AWS default key policy:
# the account root keeps full control and delegates access to IAM, so there is
# no lockout risk and the per-stack roles get their kms:Decrypt /
# kms:GenerateDataKey from their own IAM policies (roles.tf). Tightening it to
# named principals is a follow-up that needs a tested break-glass path first,
# because a wrong key policy can make every stack's state unreadable.
data "aws_iam_policy_document" "kms" {
  #checkov:skip=CKV_AWS_356:In a KMS key policy resources = ["*"] means this key itself, it cannot name another resource.
  #checkov:skip=CKV_AWS_109:Standard AWS default key policy: the account root delegates to IAM, which is what keeps the key administrable.
  #checkov:skip=CKV_AWS_111:Same as CKV_AWS_109, the root statement is the default key policy.

  statement {
    sid       = "EnableIAMPolicies"
    actions   = ["kms:*"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }
}

# Customer-managed key: reading state needs kms:Decrypt on top of s3:GetObject,
# which gives a second, separately logged control (CloudTrail KMS events).
resource "aws_kms_key" "state" {
  description             = "Terraform state encryption"
  enable_key_rotation     = true
  deletion_window_in_days = var.kms_deletion_window_days
  policy                  = data.aws_iam_policy_document.kms.json

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_kms_alias" "state" {
  name          = "alias/terraform-state"
  target_key_id = aws_kms_key.state.key_id
}
