# CLAUDE.md — AI Assistant Guide for infra-cd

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

This repository uses **1Password** for most secrets, and **SOPS** (age-encrypted) for values that must live in git but not in plaintext: each cluster's Flux `cluster-vars`, Ansible inventory `host_vars`, the e2e test credentials under `clusters/kubenuc-test/test-credentials/`, the Zabbix TLS-PSK master (`ansible/CLAUDE.md`), and Terraform-only, stack-local, non-credential values (hostnames, zone/tunnel IDs, IP addresses; `carlpett/sops` provider). See `terraform/CLAUDE.md` for the per-stack breakdown of which provider each Terraform stack uses.

- **Kubernetes secrets:** 1Password Operator syncs secrets as Kubernetes `Secret` resources via `OnePasswordItem` CRDs
- **Terraform secrets:** 1Password Terraform provider or the SOPS provider (per-stack, see `terraform/CLAUDE.md`) reads secrets at plan/apply time
- **CI secrets:** Stored as GitHub Actions repository secrets

**Never:**
- Commit `.env` files, plaintext credentials, or Kubernetes `Secret` manifests with base64-encoded values
- Add TLS certificates, SSH private keys, or tokens to git
- Hardcode hostnames, FQDNs, or internal service URLs — these are treated as sensitive infrastructure details regardless of whether they appear to be "just configuration"

**Always:**
- Reference secrets via `OnePasswordItem` CRDs, `ExternalSecret` resources, or a stack's SOPS-encrypted `secrets.sops.yaml`
- Store new secrets in 1Password (or the relevant stack's SOPS file) first, then reference by path
- Store server URLs and FQDNs in 1Password alongside credentials (e.g. use `.url` or `.hostname` from a `onepassword_item` data source in Terraform, or a `OnePasswordItem` field in Kubernetes) — unless the stack uses SOPS for hostnames, per `terraform/CLAUDE.md`

**SOPS recipients (CODE-139):** the age keys were treated as exposed after HCSEC-2026-64 and are being replaced one area at a time. `.sops.yaml` is the single source of truth: `.github/scripts/check-sops-recipients.py` (workflow `sops-recipient-policy`, also a pre-commit hook; it parses the files with PyYAML/json, it does not pattern-match) fails a change if a `*.sops.*` file does not carry exactly the recipients of the first rule matching its path (each listed once: a retried `sops rotate --add-age` duplicates a recipient and a later `--rm-age` panics); if a recipient listed in `.sops-retired-recipients` appears in a rule or file (that list may only grow against the PR base or the previous `main`); if a file with a SOPS name is not structurally a SOPS file (one document, a top-level sops mapping with age recipients each holding an encrypted data key, a MAC in the SOPS format, no other key mechanism, every value the rule's `encrypted_regex` selects, or every value when it has none, in `ENC[AES256_GCM,...]` form); if a file's own `encrypted_regex` differs from its rule's; if a file with a sops mapping has no SOPS name; or if a symlinked alias does not resolve to a tracked SOPS file. A rule may only use `path_regex`, `age` and `encrypted_regex`, and its regexes may not use shorthand classes (`\w`, `\d`, `\b`, ...), `(?` groups other than `(?:`, or POSIX classes, because Go (sops) and Python read those differently; a `*_unencrypted` key is refused (SOPS leaves it in plaintext). To re-key, edit the rule and the files in the SAME change. Phase A adds the new recipient (`sops updatekeys`, or `sops rotate --add-age`); phase B removes the old one with `sops rotate -i --rm-age <old> <file>`: `updatekeys` keeps the same data key, so a holder of the old key can still unwrap it from older git history and decrypt the new file, only `rotate` makes a new data key. Never run `sops` in place on the four symlinked Ansible aliases, re-key their targets. The check reads only public metadata and is structural: it cannot prove a value is really encrypted, that the MAC is valid, that a data key was rotated or that a file decrypts, so after a re-key record a new-key-only decrypt check. Add a key to `.sops-retired-recipients` when its private half is retired. The step-by-step, tested procedure is `docs/sops-rekey-runbook.md`; `scripts/sops-rekey-verify.sh` gives the decrypt and rotation evidence without printing any value. For the 12 Terraform stacks (`SOPS_AGE_KEY_*`, one key per stack; `ec200` was removed) use `docs/sops-rekey-terraform-runbook.md`; `scripts/sops-rekey-stacks.sh` holds the per-stack facts (a test keeps it equal to `.sops.yaml`, the files, the workflows and the backends), `scripts/sops-rekey-phase.sh a|b <stack>` does a phase fail-closed and resumably (it uses `scripts/sops-rekey-rules.py`, which edits exactly one rule). For the SOPS files under `ansible/` (two areas, the second with the AWX key that AWX holds as a single `SOPS_AGE_KEY`) use `docs/sops-rekey-ansible-runbook.md` and `scripts/sops-rekey-area.py a|b <area>`; nothing in CI decrypts them, so the proof there is local plus AWX check runs. For the production clusters (`oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`) and the 1Password Connect server replacement use `docs/sops-rekey-clusters-runbook.md`: `scripts/sops-rekey-cluster.sh a|b-vars <cluster>` re-keys the files, `scripts/sops-rekey-connect-replace.py <cluster>` replaces the Connect Secrets with a new server's values (a fresh data key, new key only), `scripts/sops-rekey-connect-vaults.sh <cluster>` prints the vaults the new server must be granted; there is no CI canary there, the proof is Flux Ready at the merged commit.

---

## Claude Code MCP Servers

The project-scoped `.mcp.json` at the repo root configures Graylog, Grafana, and NetBox MCP servers for observability/troubleshooting and infra-inventory lookups, plus two read-only Pangolin servers (`pangolin-cloud`, `pangolin-selfhosted`; third-party `mcp-pangolin`, built from a pinned reviewed commit, state only, no request logs). It references credentials via env vars only (`${GRAYLOG_MCP_TOKEN}`, `${GRAFANA_URL}`, `${GRAFANA_API_KEY}`, `${NETBOX_URL}`, `${NETBOX_TOKEN}`) — no tokens are committed. See the README's "Claude Code MCP Setup" section for how to export them from 1Password before starting a session. NetBox access through this MCP is **read-only** by convention — inventory writes always go through `terraform/netbox/*.tf` PRs, never a direct MCP write (see the `documentation` skill).

---

## Commit Message Conventions

Follow semantic commit format (consistent with Renovate and existing history):

```
<type>(<scope>): <description>

# Examples:
chore(deps): update helm release harbor to v24.1.0
feat(kubenuc): add nextcloud application
fix(terraform): correct hetzner server region
docs: update CLAUDE.md with cluster conventions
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
11. **Document before opening the PR** — before opening a PR for a structural infra change, a new app/cluster, an incident fix, a security-hardening trade-off, or a version-pin rationale, decide whether README.md, a CLAUDE.md, or Confluence needs updating — route the decision through the `documentation` skill

---

## Path-Specific Conventions

Detailed conventions are in nested `CLAUDE.md` files, auto-loaded when working in those directories:

- `clusters/CLAUDE.md` — Kubernetes clusters, FluxCD conventions, cluster CI workflows
- `clusters/kubenuc/CLAUDE.md` — BetterStack bridge, per-app gotchas, Ansible-managed node config, PDB policy
- `clusters/k8s-vms-daniele/CLAUDE.md`, `clusters/k3s-rabbit/CLAUDE.md`, `clusters/oc-ampere/CLAUDE.md` — per-cluster gotchas and CI e2e coverage
- `terraform/CLAUDE.md` — Terraform conventions, provider patterns, CI workflows
- `ansible/CLAUDE.md` — Ansible conventions, Molecule testing requirements
