# Management role for terraform/aws (CODE-144). Separate from terraform-state-aws
# so state-backend permissions and S3 bucket-management permissions stay mutually
# exclusive: any credential miswiring fails closed with AccessDenied.

locals {
  aws_manage_bucket_arns = [
    for name in sort(tolist(var.aws_stack_bucket_names)) : "arn:aws:s3:::${name}"
  ]
}

data "aws_iam_policy_document" "aws_manage_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values   = local.trusted_subjects["aws"]
    }
  }
}

resource "aws_iam_role" "aws_manage" {
  name                 = "terraform-aws-s3-manage"
  description          = "GitHub Actions S3 bucket management role for terraform/aws (no state or object access)"
  assume_role_policy   = data.aws_iam_policy_document.aws_manage_trust.json
  max_session_duration = var.role_session_duration_seconds

  lifecycle {
    precondition {
      condition     = length(lookup(var.stack_workflow_files, "aws", [])) > 0
      error_message = "stack_workflow_files[\"aws\"] must be non-empty so terraform-aws-s3-manage can never fall back to the shared environment subject."
    }
  }
}

# Minimal bucket-level actions required by hashicorp/aws v6.x aws_s3_bucket and
# aws_s3_bucket_versioning Read/Apply. Because var.aws_stack_bucket_names is an
# unordered set of the three bucket names, s3:PutBucketVersioning is scoped to
# all three managed buckets (the role can only change versioning on those three).
data "aws_iam_policy_document" "aws_manage" {
  statement {
    sid    = "S3ReadForPlan"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetBucketPolicy",
      "s3:GetBucketAcl",
      "s3:GetBucketCORS",
      "s3:GetBucketWebsite",
      "s3:GetBucketVersioning",
      "s3:GetAccelerateConfiguration",
      "s3:GetBucketRequestPayment",
      "s3:GetBucketLogging",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
      "s3:GetEncryptionConfiguration",
      "s3:GetBucketObjectLockConfiguration",
      "s3:GetBucketTagging",
    ]
    resources = local.aws_manage_bucket_arns
  }

  statement {
    sid       = "S3WriteForApply"
    effect    = "Allow"
    actions   = ["s3:PutBucketVersioning"]
    resources = local.aws_manage_bucket_arns
  }

  statement {
    sid    = "DenyDestructiveBucketActions"
    effect = "Deny"
    actions = [
      "s3:DeleteBucket",
      "s3:PutBucketPolicy",
      "s3:DeleteBucketPolicy",
    ]
    resources = local.aws_manage_bucket_arns
  }

  # Scoped to object ARNs (arn:aws:s3:::*/*) only so s3:*Object* cannot match
  # bucket-level s3:GetBucketObjectLockConfiguration on arn:aws:s3:::<bucket>.
  statement {
    sid       = "DenyObjectAccess"
    effect    = "Deny"
    actions   = ["s3:*Object*"]
    resources = ["arn:aws:s3:::*/*"]
  }

  statement {
    sid    = "DenyStateBackend"
    effect = "Deny"
    actions = [
      "s3:*",
      "kms:*",
    ]
    resources = [
      aws_s3_bucket.state.arn,
      "${aws_s3_bucket.state.arn}/*",
      aws_kms_key.state.arn,
    ]
  }
}

resource "aws_iam_role_policy" "aws_manage" {
  name   = "aws-s3-manage"
  role   = aws_iam_role.aws_manage.id
  policy = data.aws_iam_policy_document.aws_manage.json
}
