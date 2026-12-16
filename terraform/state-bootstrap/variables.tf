variable "region" {
  description = "AWS region for the state bucket and KMS key (same region as terraform/aws)"
  type        = string
  default     = "eu-south-1"
}

variable "state_bucket_name" {
  description = "Globally unique name of the Terraform state bucket. Deliberately has no default and is never committed (repo convention: bucket names are not hardcoded); pass it with -var / TF_VAR_state_bucket_name."
  type        = string
}

variable "github_repository" {
  description = "GitHub repository (owner/name) whose workflows may assume the per-stack roles"
  type        = string
  default     = "dark-vex/infra-cd"
}

variable "trusted_subjects" {
  description = <<-EOT
    GitHub OIDC `sub` claim suffixes (after "repo:<owner>/<name>:") allowed to
    assume the per-stack roles. Jobs that declare `environment: X` get the
    sub `environment:X` (not `ref:...` or `pull_request`), and every Terraform
    workflow here uses `environment: terraform-prod` for both PR plans and
    main applies, so the default cannot tell plan from apply. Splitting the
    environments (plan vs apply) is the follow-up that makes a read-only plan
    role possible.
  EOT
  type        = list(string)
  default     = ["environment:terraform-prod"]
}

variable "github_environment" {
  description = "GitHub environment every Terraform workflow job declares; it determines the OIDC sub claim"
  type        = string
  default     = "terraform-prod"
}

variable "stack_workflow_files" {
  description = <<-EOT
    Optional per-stack restriction to workflow files (file names under
    .github/workflows/), e.g. { aws = ["terraform-aws.yml"] }. A stack listed
    here only trusts jobs whose job_workflow_ref is one of its files; a stack
    not listed falls back to trusted_subjects. Requires the repository OIDC
    subject claim template to include job_workflow_ref (see README, "Per-stack
    trust") and one debug run to confirm the exact sub before use: with the
    default template the sub has no workflow information, so entries here
    would match nothing and lock CI out.
  EOT
  type        = map(list(string))
  default = {
    auth0                   = ["terraform-auth0.yml"]
    authentik               = ["terraform-authentik.yml"]
    aws                     = ["terraform-aws.yml"]
    backblaze               = ["terraform-backblaze.yml"]
    cloudflare-tunnel       = ["terraform-cloudflare-tunnel.yml"]
    dns                     = ["terraform-dns.yml"]
    grafana                 = ["terraform-grafana.yml", "terraform-grafana-drift.yml"]
    hetzner                 = ["terraform.yml"]
    hostbrr                 = ["terraform-hostbrr.yml"]
    netbox                  = ["terraform-netbox.yml"]
    oci-ams-vpn             = ["terraform-oci.yml"]
    oci-k8s-armchair        = ["terraform-oci.yml"]
    oci-teleport            = ["terraform-oci.yml"]
    oci-test-vpn            = ["terraform-oci.yml"]
    portainer               = ["terraform-portainer.yml"]
    proxmox-ec200           = ["terraform-mxp.yml"]
    proxmox-gozzi-hpelvisor = ["terraform-bio.yml"]
    proxmox-rabbit          = ["terraform-psp.yml"]
  }

  validation {
    condition     = alltrue([for k in keys(var.stack_workflow_files) : contains(var.stack_names, k)])
    error_message = "Every key of stack_workflow_files must be an entry of stack_names."
  }
}

variable "role_session_duration_seconds" {
  description = "Maximum session of a stack role. Long applies (the Proxmox stacks) must still be able to write state and release the lock at the end, so keep it above the longest job; workflows pass the same value as role-duration-seconds."
  type        = number
  default     = 7200
}

variable "stack_names" {
  description = "One IAM role and one state prefix (stacks/<name>/) per entry. Renaming an entry destroys the old role: add the new name, copy the state object, switch the stack, then remove the old name (README, Operations)."
  type        = list(string)
  default = [
    "auth0",
    "authentik",
    "aws",
    "backblaze",
    "cloudflare-tunnel",
    "dns",
    "grafana",
    "hetzner",
    "hostbrr",
    "netbox",
    "oci-ams-vpn",
    "oci-k8s-armchair",
    "oci-teleport",
    "oci-test-vpn",
    "portainer",
    "proxmox-ec200",
    "proxmox-gozzi-hpelvisor",
    "proxmox-rabbit",
  ]

  validation {
    condition = (
      alltrue([for s in var.stack_names : can(regex("^[a-z0-9][a-z0-9-]{0,47}$", s))])
      && length(var.stack_names) == length(distinct(var.stack_names))
      && !contains(var.stack_names, "state-bootstrap")
    )
    error_message = "stack_names must be unique, lower-case [a-z0-9-], at most 48 characters (IAM role names are capped at 64 with the 16-character prefix), and must not contain state-bootstrap."
  }
}

variable "noncurrent_version_expiration_days" {
  description = "Days a superseded state version is kept before it is expired (rollback window)"
  type        = number
  default     = 180
}

variable "kms_deletion_window_days" {
  description = "Waiting period before a scheduled KMS key deletion takes effect"
  type        = number
  default     = 30
}

variable "aws_stack_bucket_names" {
  description = "Names of the three S3 buckets managed by terraform/aws. Deliberately has no default and is never committed; pass via TF_VAR_aws_stack_bucket_names from the owner's shell."
  type        = set(string)
  sensitive   = true

  validation {
    condition = (
      length(var.aws_stack_bucket_names) == 3
      && alltrue([for n in var.aws_stack_bucket_names : length(trimspace(n)) > 0 && can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", n))])
    )
    error_message = "aws_stack_bucket_names must contain exactly 3 valid non-empty S3 bucket names."
  }
}
