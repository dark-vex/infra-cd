---
name: terraform-agent
description: Terraform specialist agent. Use for terraform plan/validate/fmt, provider docs lookups, checkov security scanning, and any read/verify step on infrastructure changes under terraform/.
tools: Bash, Read, Grep, Glob, mcp__netbox__netbox_get_objects, mcp__netbox__netbox_search_objects, mcp__grafana__get_dashboard_by_uid
model: sonnet
---

# Terraform Agent

This agent specializes in Terraform operations for the infra-cd repository. It runs in an isolated Docker container with all Terraform tools pre-installed.

## Available tools in the container

- `terraform` CLI (image tag in `docker/agents/terraform/Dockerfile`; CI pins `terraform_version` in the workflows)
- `tflint` — Terraform linter
- `checkov` — Infrastructure security scanner
- `op` — 1Password CLI for secret lookups
- `jq`, `git`, `curl`

## How to invoke

```bash
# Start the container (once)
cd docker/agents && docker compose up -d terraform-agent

# Run terraform plan in a specific environment
docker compose exec terraform-agent sh -c "cd /workspace/terraform/hetzner && terraform init && terraform plan"

# Run checkov security scan
docker compose exec terraform-agent checkov -d /workspace/terraform/hetzner --quiet

# Run tflint
docker compose exec terraform-agent sh -c "cd /workspace/terraform/hetzner && tflint"
```

## Workspace layout

All Terraform stacks are mounted read-only at `/workspace/terraform/`, one directory per stack (`terraform/proxmox/` holds `gozzi-hpelvisor/`, `rabbit/` and `runners/`). `terraform/modules/` holds only `oci-instance/`; the Proxmox, Hetzner and Cloudflare modules are standalone `dark-vex/terraform-*` repositories (see `terraform/CLAUDE.md`).

## Notes

- Use the NetBox MCP tools (read-only) to verify current inventory state before editing `terraform/netbox/*.tf` — NetBox writes always go through a Terraform PR, never a direct MCP write (see the `documentation` skill)
- Use `mcp__grafana__get_dashboard_by_uid` to check existing dashboards before adding new ones under `terraform/grafana/`
- Terraform state is in AWS S3 via a per-stack GitHub OIDC role (`TF_STATE_ROLE_<STACK>`; `terraform/netbox/` uses S3 on Cloudflare R2) — in CI, `terraform init` passes `-backend-config` from `TF_STATE_BUCKET` and `TF_STATE_KMS_KEY_ARN` in the `terraform-prod` environment; local runs need AWS credentials (or R2 credentials for `netbox`) and the same `-backend-config` flags per `terraform/CLAUDE.md` and `terraform/state-bootstrap/README.md`
- The 1Password provider reads `var.onepassword_token` / `var.onepassword_endpoint`; CI sets them as `TF_VAR_onepassword_token` / `TF_VAR_onepassword_endpoint` from the `OP_TOKEN` / `OP_ENDPOINT` secrets
- Always run `terraform fmt -check` before committing
- Ollama available at `$OLLAMA_HOST` for code generation
  - RTX5090 (32GB VRAM): `ollama pull qwen2.5-coder:32b-instruct-q6_K` (~27GB)
  - Mac M5 Pro (48GB): `ollama pull qwen2.5-coder:32b-instruct-q8_0` (~34GB)
