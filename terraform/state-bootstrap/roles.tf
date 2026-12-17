locals {
  stacks = toset(var.stack_names)

  # Per stack: either its own workflow files (needs the repo OIDC sub template
  # to include job_workflow_ref), or the shared default subjects.
  trusted_subjects = {
    for s in local.stacks : s => (
      length(lookup(var.stack_workflow_files, s, [])) > 0
      ? [
        for f in var.stack_workflow_files[s] :
        "repo:${var.github_repository}:environment:${var.github_environment}:job_workflow_ref:${var.github_repository}/.github/workflows/${f}@*"
      ]
      : [for sub in var.trusted_subjects : "repo:${var.github_repository}:${sub}"]
    )
  }
}

data "aws_iam_policy_document" "trust" {
  for_each = local.stacks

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
      values   = local.trusted_subjects[each.key]
    }
  }
}

resource "aws_iam_role" "stack" {
  for_each = local.stacks

  name                 = "terraform-state-${each.key}"
  description          = "GitHub Actions access to the Terraform state of stack ${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.trust[each.key].json
  max_session_duration = var.role_session_duration_seconds
}

# Each role can only touch objects under stacks/<stack>/ (state, .tflock, and
# any workspaces, which the stack's backend config keeps inside that prefix).
data "aws_iam_policy_document" "stack" {
  for_each = local.stacks

  # No s3:prefix condition on purpose: HeadObject/GetObject of a key that does
  # not exist yet only returns 404 (instead of 403) when the caller holds
  # s3:ListBucket, and those requests carry no s3:prefix condition key, so a
  # prefix-conditioned grant would break the first plan of every new stack.
  # What this reveals is key names only; object access stays prefix-scoped.
  statement {
    sid       = "ListBucketForNotFound"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid       = "ReadWriteOwnState"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.state.arn}/stacks/${each.key}/*"]
  }

  # Only the lock file may be deleted. State objects are never deleted by a
  # normal run, and with versioning a stray delete would only add a marker, but
  # there is no reason to grant it.
  statement {
    sid       = "DeleteOwnLockFile"
    actions   = ["s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/stacks/${each.key}/*.tflock"]
  }

  # S3 SSE-KMS only needs GenerateDataKey (writes) and Decrypt (reads); the
  # service condition stops the role using the key outside S3.
  statement {
    sid       = "UseStateKeyViaS3"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.state.arn]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "stack" {
  for_each = local.stacks

  name   = "state-access"
  role   = aws_iam_role.stack[each.key].id
  policy = data.aws_iam_policy_document.stack[each.key].json
}
