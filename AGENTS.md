# AGENTS.md — AI Assistant Guide for infra-cd

`infra-cd` is a **production-grade GitOps infrastructure-as-code repository** managing multiple Kubernetes clusters, Terraform-managed cloud infrastructure (Hetzner, OCI, Proxmox), FluxCD v2 continuous deployment, Ansible automation, and automated dependency management via Renovate. **Changes to this repository drive infrastructure state** — handle all modifications carefully.

---

## Technology Stack

| Layer | Technology |
|---|---|
| GitOps/CD | FluxCD v2 |
| K8s packaging | Helm + Kustomize |
| IaC | Terraform (AWS S3 state via GitHub OIDC; NetBox on Cloudflare R2 — see `terraform/CLAUDE.md`) |
| Config management | Ansible |
| Secrets | 1Password Secrets Automation + 1Password Operator |
| CI/CD | GitHub Actions (self-hosted runners) |
| Image builds | Packer |
| Dependency updates | Renovate |
| Testing | Robot Framework + k3s (ephemeral CI clusters) |
| Storage | OpenEBS, Longhorn |
| Database | PostgreSQL (Zalando operator) |

---

## Secrets Management

This repository uses **1Password** for most secrets, and **SOPS** (age-encrypted) for values that must live in git but not in plaintext: each cluster's Flux `cluster-vars`, Ansible inventory `host_vars`, the e2e test credentials under `clusters/kubenuc-test/test-credentials/`, the Zabbix TLS-PSK master (`ansible/CLAUDE.md`), and Terraform-only, stack-local, non-credential values (hostnames, zone/tunnel IDs, IP addresses; `carlpett/sops` provider). See `terraform/CLAUDE.md` for the per-stack breakdown.

- **Kubernetes secrets:** 1Password Operator syncs secrets as Kubernetes `Secret` resources via `OnePasswordItem` CRDs
- **Terraform secrets:** 1Password Terraform provider or the SOPS provider (per-stack, see `terraform/CLAUDE.md`) reads secrets at plan/apply time
- **CI secrets:** Stored as GitHub Actions repository secrets

**Never:**
- Commit `.env` files, plaintext credentials, or Kubernetes `Secret` manifests with base64-encoded values
- Add TLS certificates, SSH private keys, or tokens to git
- Hardcode hostnames, FQDNs, or internal service URLs — these are treated as sensitive infrastructure details regardless of whether they appear to be "just configuration"

**Always:**
- Reference secrets via `OnePasswordItem` CRDs, `ExternalSecret` resources, or the SOPS-encrypted file for the cases listed above
- Store new secrets in 1Password (or the relevant SOPS file, for the cases listed above) first, then reference by path
- Store server URLs and FQDNs in 1Password alongside credentials (e.g. use `.url` or `.hostname` from a `onepassword_item` data source in Terraform, or a `OnePasswordItem` field in Kubernetes)

---

## Commit Message Conventions

Follow semantic commit format (consistent with Renovate and existing history):

```
<type>(<scope>): <description>

# Examples:
chore(deps): update helm release harbor to v24.1.0
feat(kubenuc): add nextcloud application
fix(terraform): correct hetzner server region
docs: update AGENTS.md with cluster conventions
```

Types: `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`

---

## Git Workflow

**Never push directly to `main`.** The branch has a PR rule — always create a feature branch and open a pull request. Never bypass the rule.

---

## Key Rules for AI Assistants

1. **GitOps is the source of truth** — all cluster state changes must go through git, never `kubectl apply` directly in production
2. **Never commit secrets** — credentials come from 1Password references; SOPS only for the cases listed under Secrets Management
3. **Run `terraform fmt`** before any Terraform commit
4. **Respect `dependsOn` chains** — storage → database → application ordering is intentional
5. **YAML validation** — all YAML must pass the `check-yaml` pre-commit hook
6. **Renovate owns versions** — do not manually edit chart versions managed by Renovate unless fixing a break
7. **Per-cluster isolation** — changes to one cluster's directory should not affect others
8. **Sync intervals** — do not reduce sync intervals below `5m` without a documented reason
9. **Self-hosted runners** — Terraform workflows run on `[self-hosted, PSP, terraform]` runners (no sudo; the PSP host has a CPU new enough for the x86-64-v3 provider builds, the gen8 runner does not, so only the BIO stack uses `LGU`) — served by both the VM runners (`ansible/github-runner`) and ephemeral ARC runner scale sets on `kubenuc` (`clusters/kubenuc/apps/arc-runners/`, `arc-terraform-psp` pinned to `kubenuc-w3`/`w4` and `arc-terraform-lgu` pinned to `kubenuc-w2` via required `nodeAffinity`, with GitHub job routing configured through `scaleSetLabels`). Host-level k3s validation runs exclusively on `[self-hosted, e2e]` (root, separate VM — never ARC); never use a bare `runs-on: self-hosted`, or a job can land on the wrong kind of runner (CODE-135, `ansible/github-runner`). Ensure runner availability before expecting CI to pass
10. **Submodule awareness** — `ansible/ansible-os-updates` is a git submodule; use `git submodule update --init` after cloning
11. **Document before opening the PR** — before opening a PR for a structural infra change, a new app/cluster, an incident fix, a security-hardening trade-off, or a version-pin rationale, decide whether README.md, a CLAUDE.md, or Confluence needs updating

---

## Path-Specific Conventions

Detailed conventions are in nested `CLAUDE.md` files, auto-loaded by Claude Code when working in those directories (readable by any AI tool):

- `clusters/CLAUDE.md` — Kubernetes clusters, FluxCD conventions, cluster CI workflows
- `clusters/kubenuc/CLAUDE.md` — BetterStack bridge, per-app gotchas, Ansible-managed node config, PDB policy
- `clusters/k8s-vms-daniele/CLAUDE.md`, `clusters/k3s-rabbit/CLAUDE.md`, `clusters/oc-ampere/CLAUDE.md` — per-cluster gotchas and CI e2e coverage
- `terraform/CLAUDE.md` — Terraform conventions, provider patterns, CI workflows
- `ansible/CLAUDE.md` — Ansible conventions, Molecule testing requirements
