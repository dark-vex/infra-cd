locals {
  stacks_repository_url = "https://github.com/dark-vex/infra-cd-docker"

  stacks = {
    "env-6/nut-exporter" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-8/ripe-atlas" = {
      env       = "env_8"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-8/wg-easy" = {
      env       = "env_8"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-6/ripe-probes" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-8/bareos" = {
      env            = "env_8"
      source_id      = tonumber(portainer_gitops_source.compose.id)
      env_item       = "Portainer-Stack-env8-bareos"
      env_wo_version = 2
      env_vars = [
        "BAREOS_FD_PASSWORD",
        "BAREOS_SD_PASSWORD",
        "BAREOS_WEBUI_PASSWORD",
        "DB_ADMIN_PASSWORD",
        "DB_ADMIN_USER",
        "DB_PASSWORD",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "SLACK_WEBHOOK_URL",
      ]
    }
    "env-6/bareos" = {
      env            = "env_6"
      source_id      = tonumber(portainer_gitops_source.compose.id)
      env_item       = "Portainer-Stack-env6-bareos"
      env_wo_version = 2
      env_vars = [
        "BAREOS_FD_PASSWORD",
        "BAREOS_SD_PASSWORD",
        "BAREOS_WEBUI_PASSWORD",
        "DB_ADMIN_PASSWORD",
        "DB_ADMIN_USER",
        "DB_PASSWORD",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "SLACK_WEBHOOK_URL",
      ]
    }
    "env-6/netbootxyz" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-7/homeassistant" = {
      env       = "env_7"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-6/grafana-unifi" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
      env_item  = "Portainer-Stack-env6-grafana-unifi"
      env_vars = [
        "SELFHOSTED_LOGS_HOST",
        "SELFHOSTED_METRICS_HOST",
      ]
    }
    "env-6/network-monitoring" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
      active    = false
    }
    "env-7/minio" = {
      env       = "env_7"
      source_id = tonumber(portainer_gitops_source.compose.id)
      env_item  = "Portainer-Stack-env7-minio"
      env_vars = [
        "MINIO_ROOT_PASSWORD",
        "MINIO_ROOT_USER",
      ]
    }
    "env-7/seaweedfs" = {
      env       = "env_7"
      source_id = tonumber(portainer_gitops_source.compose.id)
      env_item  = "Portainer-Stack-env7-seaweedfs"
      env_vars = [
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "SEAWEEDFS_ADMIN_PASSWORD",
      ]
    }
    "env-7/acme-nas-certificate" = {
      env       = "env_7"
      source_id = tonumber(portainer_gitops_source.compose.id)
      env_item  = "Portainer-Stack-env7-acme-nas-certificate"
      env_vars = [
        "CF_Email",
        "CF_Token",
        "SYNO_CERTIFICATE",
        "SYNO_HOSTNAME_FQDN",
        "SYNO_HOSTNAME_IP",
        "SYNO_PASSWORD",
        "SYNO_USERNAME",
      ]
    }
    "env-6/n8n" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
      env_item  = "Portainer-Stack-env6-n8n"
      env_vars = [
        "POSTGRES_DB",
        "POSTGRES_NON_ROOT_PASSWORD",
        "POSTGRES_NON_ROOT_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_USER",
      ]
    }
    "env-7/downloads" = {
      env       = "env_7"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-6/wg-easy" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-6/pbs" = {
      env       = "env_6"
      source_id = tonumber(portainer_gitops_source.compose.id)
    }
    "env-9/pangolin" = {
      env       = "env_9"
      source_id = tonumber(portainer_gitops_source.compose.id)
      path      = "stacks/env-9/pangolin/compose.yaml"
      env_item  = "Portainer-Stack-env9-pangolin"
      env_vars = [
        "GEOIPUPDATE_ACCOUNT_ID",
        "GEOIPUPDATE_LICENSE_KEY",
      ]
    }
    "env-9/reverseproxy" = {
      env       = "env_9"
      source_id = tonumber(portainer_gitops_source.compose.id)
      path      = "stacks/env-9/reverseproxy/compose.yaml"
      env_item  = "Portainer-Stack-env9-reverseproxy"
      env_vars = [
        "PANGOLIN_WILDCARD_DOMAIN_REGEX",
        "TRAEFIK_ACME_EMAIL",
        "TRAEFIK_BASIC_AUTH_USERS",
        "TRAEFIK_DASHBOARD_HOST",
      ]
    }
    "env-9/zabbix" = {
      env       = "env_9"
      source_id = tonumber(portainer_gitops_source.compose.id)
      path      = "stacks/env-9/zabbix/compose.yaml"
      env_item  = "Portainer-Stack-env9-zabbix"
      env_vars = [
        "BACKUP_MYSQL_PASSWORD",
        "BACKUP_MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_ROOT_PASSWORD",
        "MYSQL_USER",
        "MYSQLDUMP_DATABASE",
        "S3_ACCESS_KEY_ID",
        "S3_BUCKET",
        "S3_PREFIX",
        "S3_REGION",
        "S3_SECRET_ACCESS_KEY",
        "SCHEDULE",
        "ZABBIX_SERVER_ALLOW_LIST",
        "ZABBIX_WEB_ALLOW_LIST",
        "ZABBIX_WEB_HOST",
        "ZABBIX_WEB_HOST_SECONDARY",
      ]
    }
    "env-9/netbird" = {
      env       = "env_9"
      source_id = tonumber(portainer_gitops_source.compose.id)
      path      = "stacks/env-9/netbird/compose.yaml"
      env_item  = "Portainer-Stack-env9-netbird"
      env_vars = [
        "AUTH_AUDIENCE",
        "AUTH_AUTHORITY",
        "AUTH_CLIENT_ID",
        "AUTH_REDIRECT_URI",
        "AUTH_SILENT_REDIRECT_URI",
        "AUTH_SUPPORTED_SCOPES",
        "LETSENCRYPT_DOMAIN",
        "NB_AUTH_SECRET",
        "NB_PROXY_ACME_CERTIFICATES",
        "NB_PROXY_ACME_CHALLENGE_TYPE",
        "NB_PROXY_ADDRESS",
        "NB_PROXY_ALLOW_INSECURE",
        "NB_PROXY_CERTIFICATE_DIRECTORY",
        "NB_PROXY_DOMAIN",
        "NB_PROXY_MANAGEMENT_ADDRESS",
        "NB_PROXY_PROXY_PROTOCOL",
        "NB_PROXY_TOKEN",
        "NETBIRD_DOMAIN",
        "NETBIRD_MGMT_API_ENDPOINT",
        "NETBIRD_MGMT_GRPC_API_ENDPOINT",
        "NGINX_SSL_PORT",
        "POSTGRES_PASSWORD",
        "POSTGRES_USER",
        "USE_AUTH0",
        "ZITADEL_DATABASE_POSTGRES_ADMIN_PASSWORD",
        "ZITADEL_DATABASE_POSTGRES_ADMIN_SSL_MODE",
        "ZITADEL_DATABASE_POSTGRES_ADMIN_USERNAME",
        "ZITADEL_DATABASE_POSTGRES_DATABASE",
        "ZITADEL_DATABASE_POSTGRES_HOST",
        "ZITADEL_DATABASE_POSTGRES_PORT",
        "ZITADEL_DATABASE_POSTGRES_USER_PASSWORD",
        "ZITADEL_DATABASE_POSTGRES_USER_SSL_MODE",
        "ZITADEL_DATABASE_POSTGRES_USER_USERNAME",
        "ZITADEL_EXTERNALDOMAIN",
        "ZITADEL_EXTERNALPORT",
        "ZITADEL_EXTERNALSECURE",
        "ZITADEL_FIRSTINSTANCE_ORG_MACHINE_MACHINE_NAME",
        "ZITADEL_FIRSTINSTANCE_ORG_MACHINE_MACHINE_USERNAME",
        "ZITADEL_FIRSTINSTANCE_ORG_MACHINE_PAT_EXPIRATIONDATE",
        "ZITADEL_FIRSTINSTANCE_ORG_MACHINE_PAT_SCOPES",
        "ZITADEL_FIRSTINSTANCE_PATPATH",
        "ZITADEL_LOG_LEVEL",
        "ZITADEL_MASTERKEY",
        "ZITADEL_TLS_ENABLED",
      ]
    }
  }

  stacks_to_import = { for k, v in local.stacks : k => v if try(v.stack_id, null) != null }

  stack_env_items = toset([for v in values(local.stacks) : v.env_item if try(v.env_item, null) != null])

  # Every field of every section of the stack's 1Password item (ephemeral;
  # never enters Terraform state). Only the names a catalog entry lists in
  # env_vars are exported to the stack (see the env_wo block on portainer_stack.this).
  stack_env = {
    for k, v in local.stacks : k => merge([
      for s in ephemeral.onepassword_item.stack_env[v.env_item].section : { for f in s.field : f.label => f.value }
    ]...)
    if try(v.env_item, null) != null
  }

  # Field labels only (names, never values): labels are not secret.
  stack_env_labels = nonsensitive({ for k, f in local.stack_env : k => toset(keys(f)) })

  # Declared names that the 1Password item does not have, per stack.
  stack_env_missing = {
    for k, v in local.stacks : k => sort(setsubtract(toset(try(v.env_vars, [])), local.stack_env_labels[k]))
    if try(v.env_item, null) != null
  }
}

ephemeral "onepassword_item" "stack_env" {
  for_each = local.stack_env_items

  vault = "66qfxcmgwlhutunx6slav6fyve"
  title = each.value
}

import {
  for_each = local.stacks_to_import
  to       = portainer_stack.this[each.key]
  id       = "${local.environments[each.value.env].id}-${each.value.stack_id}-standalone-repository"
}

resource "portainer_stack" "this" {
  for_each = local.stacks

  name            = element(split("/", each.key), 1)
  deployment_type = "standalone"
  method          = "repository"
  endpoint_id     = tonumber(portainer_environment.this[each.value.env].id)

  repository_url            = try(each.value.repository_url, local.stacks_repository_url)
  repository_reference_name = "refs/heads/main"
  file_path_in_repository   = try(each.value.path, "stacks/${local.portainer_values.environments[each.value.env].name}/${element(split("/", each.key), 1)}/compose.yaml")

  source_id                     = try(each.value.source_id, null)
  git_repository_authentication = try(each.value.source_id, null) != null

  active          = try(each.value.active, true)
  stack_webhook   = false
  update_interval = try(each.value.update_interval, "30m")
  pull_image      = try(each.value.pull_image, false)
  force_update    = try(each.value.prune, false)

  # Only the names declared in env_vars are exported via write-only env_wo; extra
  # fields in the 1Password item are ignored. A declared name missing from the
  # item fails the plan (preconditions below), so the env can never shrink
  # silently by a typo. Increment that catalog entry's env_wo_version (default 1)
  # when rotating a stack env value so only that stack redeploys.
  env_wo_version = try(each.value.env_item, null) != null ? try(each.value.env_wo_version, 1) : null

  dynamic "env_wo" {
    for_each = try(each.value.env_item, null) != null ? toset(try(each.value.env_vars, [])) : toset([])
    content {
      name  = env_wo.value
      value = local.stack_env[each.key][env_wo.value]
    }
  }

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = (try(each.value.env_item, null) != null) == (try(each.value.env_vars, null) != null)
      error_message = "stack_env allowlist: env_item and env_vars must be set together on a catalog entry."
    }

    precondition {
      condition     = alltrue([for n in try(each.value.env_vars, []) : can(regex("^[A-Za-z_][A-Za-z0-9_]*$", n))])
      error_message = "stack_env allowlist: env_vars entries must be plain variable names."
    }

    precondition {
      condition = length(lookup(local.stack_env_missing, each.key, [])) == 0
      # Keep error_message non-ephemeral (only reference each.key) so Terraform
      # does not suppress the "stack_env allowlist:" prefix needed by tf-error-hint.sh.
      error_message = "stack_env allowlist: ${each.key} declares env_vars missing from its 1Password item (verify section field labels)."
    }
  }
}

# proof
