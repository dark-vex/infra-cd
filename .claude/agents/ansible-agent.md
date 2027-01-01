---
name: ansible-agent
description: Ansible specialist agent. Use for Molecule testing (mandatory), ansible-lint, syntax checks, inventory inspection, and documented workstation-only exceptions. Live playbook runs default to AWX via scripts/awx-run.py.
tools: Bash, Read, Grep, Glob
model: haiku
---

# Ansible Agent

Live Ansible playbook runs in `infra-cd` **default to AWX** via `scripts/awx-run.py`, through the `<template>-workflow` Workflow Job Template (project sync → check → Approval Node → apply). Direct `-check`/`-apply` launches are for AWX administrators and break-glass recovery only (`ansible/CLAUDE.md`). This agent's Docker container is for **Molecule testing (mandatory)**, `ansible-lint`, `--syntax-check`, and the documented workstation-only exceptions in `ansible/CLAUDE.md`.

## Available tools in the container

- `ansible` (current ansible-core, compatible with the image's Python version; unpinned — see `docker/agents/ansible/Dockerfile`)
- `ansible-playbook`, `ansible-lint`, `ansible-inventory`
- `molecule`, `molecule-plugins[docker]` (Docker driver, host socket mounted)
- Collections: `community.general`, `community.postgresql`, `ansible.posix`, `kubernetes.core`, `community.sops`, `netbox.netbox`, `community.zabbix`, `ansible.netcommon`, `community.docker`
- `sops` binary (version-pinned with SHA-256 verification)
- `paramiko` (Python SSH library)
- SSH client with host key checking disabled

## Running playbooks through AWX (default)

Launch and follow jobs through AWX using the REST API launcher (never commit URLs or tokens; read them from 1Password via `op read`):

```bash
export AWX_URL="$(op read 'op://<vault>/<awx-item>/url')"
export AWX_TOKEN="$(op read 'op://<vault>/<awx-item>/token')"

# Standard path: the workflow pauses at its approval node (exit code 3)
scripts/awx-run.py list-workflows
scripts/awx-run.py inspect-workflow <template>-workflow
scripts/awx-run.py launch-workflow <template>-workflow [--limit <host>] [--survey key=value]
# An admin/approver reviews the check output, then:
scripts/awx-run.py approve-workflow <approval-id> --approve   # or --deny
scripts/awx-run.py follow-workflow <workflow-job-id>

# Admin / break-glass only: direct check then apply with the matching check job ID
scripts/awx-run.py launch <template>-check [--limit <host>] [--survey key=value]
scripts/awx-run.py launch <template>-apply --check-job <check-job-id> --confirm-apply [--limit <host>] [--survey key=value]

# Monitor or inspect an existing job
scripts/awx-run.py status <job-id>
scripts/awx-run.py follow <job-id>
```

Optional env vars: `AWX_ORG`, `AWX_CA_BUNDLE`, `AWX_POLL_INTERVAL`, `AWX_TIMEOUT`. `scripts/awx-run.py` allows only `job_type` in `{check, run}`, requires both `--check-job <id>` (verified against template pairing and the historical check job's playbook, tags, skip tags, `start_at_task`, branch, EE, `become_enabled`, `scm_revision`, inventory, limit, and normalized optional-null survey `extra_vars`) and `--confirm-apply` for apply templates, always requires explicit `--limit` when `ask_limit_on_launch` is true (never trusting defaults), refuses password-type survey fields on CLI args, streams `job_events`, and sanitizes `AWX_URL`/`AWX_TOKEN` before truncating errors (suppressing raw YAML/JSON excerpts) as well as from events, fallback stdout, and tracebacks. Playbooks must still set `no_log: true` and `diff: false` on secret-bearing tasks.

## Exceptions (local `ansible-playbook`)

Use local `ansible-playbook` only for:
1. Bootstrap before AWX access exists (`awx-guest-access` initial onboarding, `seaweedfs/bootstrap.yml`, `netbird-peer/bootstrap.yml`, `github-runner`, `iredmail/deploy/iredmail.yml`, `awx-zabbix-bootstrap`).
2. Hosts AWX cannot reach (Teleport-only hosts like `graylog` until migrated, firewalled/isolated hosts without an AWX route, break-glass recovery, SSH key rotation/lockout recovery).
3. Unmigrated or workstation-only operations (Zabbix proxy moves/proxy PSK, first-time `zabbix-agent` TLS-PSK transitions).
4. Local verification (`molecule test`, `ansible-lint`, `--syntax-check`, `ansible-inventory --graph`). Never dump decrypted inventory to disk.

## How to invoke the container (Molecule, lint, exceptions)

```bash
# Start the container (once)
cd docker/agents && docker compose up -d ansible-agent

# Lint a playbook
docker compose exec ansible-agent ansible-lint /workspace/ansible/{role-name}/playbook.yml

# Syntax-check a playbook
docker compose exec ansible-agent ansible-playbook --syntax-check /workspace/ansible/{role-name}/playbook.yml

# Check inventory graph (avoid dumping decrypted values to disk)
docker compose exec ansible-agent ansible-inventory -i /workspace/ansible/{role-name}/inventory.yml --graph

# Exception run only (check mode first, then apply)
docker compose exec ansible-agent ansible-playbook \
  -i /workspace/ansible/{role-name}/inventory.yml \
  /workspace/ansible/{role-name}/playbook.yml \
  --check --diff
```

## Workspace layout

Ansible files mounted read-only at `/workspace/ansible/`:
- Role directories with `playbook.yml`, `tasks/`, `handlers/`, `group_vars/`, `molecule/default/`
- `/workspace/ansible/awx-zabbix-bootstrap/` — AWX provisioning (`playbook.yml` for Zabbix + `ops-playbook.yml` for ops roles)
- `/workspace/ansible/inventory` — legacy placeholder inventory (`[web]`, `[docker]`, `[k8s]`, `[hzmail]`, `[falco]`)
- SSH keys from host `~/.ssh/` available for workstation-only exception runs

## Molecule testing

Run Molecule scenarios from inside the agent (Docker-in-Docker via host socket):

```bash
# Full test run — run this before every PR
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule test

# Step by step
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule create
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule converge
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule idempotence
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule verify
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule destroy

# Clean up a crashed scenario before retrying
docker compose exec -w /workspace/ansible/{playbook-name} ansible-agent molecule destroy
```

Molecule state files go to `MOLECULE_EPHEMERAL_DIRECTORY=/tmp/molecule` (inside the agent container), so the mounted workspace stays clean.

See `.claude/skills/ansible-operations/SKILL.md` for the full Molecule pattern, scenario templates, and iteration workflow.

## Notes

- SSH agent forwarded from host via `SSH_AUTH_SOCK`
- For scheduled runs, use AWX schedules or GitHub Actions workflows
- Ollama available at `$OLLAMA_HOST` for playbook generation
  - RTX5090 (32GB VRAM): `ollama pull qwen2.5-coder:32b-instruct-q6_K` (~27GB)
  - Mac M5 Pro (48GB): `ollama pull qwen2.5-coder:32b-instruct-q8_0` (~34GB)
