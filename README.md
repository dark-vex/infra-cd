# infra-cd

This project is a personal exercise in infrastructure-as-code. My infrastructure spans several legacy services that I'm progressively migrating to IaC on spare time — far from perfect, always evolving.

## CI/CD & Tooling

- [Ansible](https://www.ansible.com/) — OS-level configuration and patching
- [FluxCD](https://fluxcd.io/) — GitOps continuous delivery for Kubernetes
- [Packer](https://www.packer.io/) — Machine image builds
- [Terraform](https://www.terraform.io/) — Infrastructure provisioning
- [Renovate](https://github.com/renovatebot/renovate) — Automated dependency updates
- [Robot Framework](https://robotframework.org/) — E2E cluster validation tests
- [pre-commit](https://pre-commit.com/) — YAML linting and whitespace enforcement
- [Claude Code](https://claude.ai/code) — AI-assisted development

## Secret & Identity Management

- [1Password Secrets Automation](https://developer.1password.com/docs/connect/get-started/) — Secret injection for Terraform and Kubernetes via Operator
- [SOPS + age](https://github.com/mozilla/sops) — Encrypted cluster variable substitution for FluxCD

## Hardware

| Hostname | Type | Model | CPU | Memory | Storage | IPv6 | Location | Bandwidth | Active? |
|---|---|---|---|---|---|---|---|---|---|
| astronomical-01-prg | Server | HP Proliant DL360 Gen9 | 2x Xeon E5-2680 v4 | 256 GB | 2x500GB SSD + 3x1920GB SSD Kingston DC600M | N/A | PRG 🇨🇿 | 1 Gbit down/up | ❌ |
| rabbit-01-psp | Server | HP Proliant DL360 Gen9 | 2x Xeon E5-2680 v4 | 128 GB | 2x500GB SSD + 6x960GB SSD Kingston DC500M | No | BGY 🇮🇹 | 1 Gbit down/up | ✅ |
| gozzi-01-lug | Server | HP Proliant DL360 Gen9 | 2x Xeon E5-2680 v4 | 128 GB | 2x500GB SSD + 3x960GB SSD | Yes | LUG 🇨🇭 | 10 Gbit down/up | ✅ |
| gozzi-02-lug | Server | HP Proliant DL380e Gen8 | 2x Xeon E5-2420 v2 | 64 GB | 2x72GB SAS 15K rpm + 16x600GB SAS 10K rpm | Yes | LUG 🇨🇭 | 10 Gbit down/up | ✅ |
| ms01-mxp | MicroServer | Miniserver MS-01 | 1x i9-13900H | 64 GB | 1x2TB M.2 SSD + 1x1920GB U.2 SSD | Yes | MXP 🇮🇹 | 2x2.5 Gbit down/1 Gbit up | ✅ |
| dcknuc | Server | Intel NUC7CJYH | — | — | — | — | MXP 🇮🇹 | — | ✅ |
| mail2 | VPS | N/A | 2 Cores | 4 GB | 1x40 GB | Yes | NBG 🇩🇪 | 5 Gbit down/up | ✅ |
| k8s-arm | VPS | N/A | 4 Cores | 12 GB | — | No | ZRH 🇨🇭 | 1 Gbit down/up | ✅ |
| teleport | VPS | OCI (ZRH) | 1 Core | 1 GB | 47 GB | — | ZRH 🇨🇭 | — | ✅ |
| test-vpn | VPS | OCI (ZRH) | 1 Core | 1 GB | 47 GB | — | ZRH 🇨🇭 | — | ✅ |
| vpn-01 | VPS | N/A | 1 Core | 1 GB | — | No | NL 🇳🇱 | 500 Mbit down/up | ✅ |
| vpn-02 | VPS | N/A | 1 Core | 1 GB | — | No | NL 🇳🇱 | 500 Mbit down/up | ✅ |
| rmon-vpn | VPS | Hostbrr (FRA) | 2 Cores | 10 GB | 80 GB | — | FRA 🇩🇪 | — | ✅ |

## Kubernetes Clusters ☸️

| Name | Type | CP Nodes | Worker Nodes | Region |
|---|---|---|---|---|
| kubenuc | Virtual Machines (k3s) | 3x 2 Cores / 6 GB | 3x 8 Cores / 16 GB | MXP, BGY, LUG |
| kubenuc-test | Ephemeral (k3s, CI-provisioned) | — | — | Self-hosted runner |
| k3s-prod-test | Ephemeral (k3s, CI-provisioned) | — | — | Self-hosted runner |
| k3s-rabbit | Virtual Machine (k3s) | 1x node | — | BGY |
| k8s-vms-daniele | Virtual Machines (k3s) | 1x node | — | LUG |
| oc-ampere | k3s (OCI) | ARM compute | — | ZRH (OCI) |

## Terraform Environments

| Directory | Purpose | CI Runner |
|---|---|---|
| `terraform/DNS/` | Cloudflare DNS records | `[self-hosted, PSP, terraform]` |
| `terraform/auth0/` | Auth0 SSO tenant | `[self-hosted, PSP, terraform]` |
| `terraform/authentik/` | Authentik SSO | `[self-hosted, PSP, terraform]` |
| `terraform/aws/` | AWS S3 buckets | `[self-hosted, PSP, terraform]` |
| `terraform/backblaze/` | Backblaze B2 bucket | `[self-hosted, PSP, terraform]` |
| `terraform/cloudflare-tunnel/` | Cloudflare Tunnel routing | `[self-hosted, PSP, terraform]` |
| `terraform/grafana/` | Grafana folders, dashboards, alerts & contact points | `[self-hosted, PSP, terraform]` |
| `terraform/hetzner/` | Hetzner Cloud VPS | `[self-hosted, PSP, terraform]` |
| `terraform/hostbrr/` | Hostbrr VPS (`rmon-vpn`) | `[self-hosted, PSP, terraform]` |
| `terraform/netbox/` | NetBox DCIM/IPAM state (Cloudflare R2 backend) | `[self-hosted, PSP, terraform]` |
| `terraform/oci/` | Oracle Cloud Infrastructure (`k8s-armchair`, `teleport`, `test_vpn`, `ams_vpn`) | `[self-hosted, PSP, terraform]` |
| `terraform/portainer/` | Portainer BE configuration & Git stacks | `[self-hosted, PSP, terraform]` |
| `terraform/proxmox/gozzi-hpelvisor/` | Gozzi-01 + hpelvisor Proxmox hosts (LUG) | `[self-hosted, LGU, terraform]` |
| `terraform/proxmox/rabbit/` | Rabbit-01 Proxmox host (BGY) | `[self-hosted, PSP, terraform]` |
| `terraform/proxmox/runners/` | Self-hosted GitHub Actions & e2e runner VMs | Manual (workstation) |
| `terraform/state-bootstrap/` | AWS S3 state backend, KMS key & GitHub OIDC roles | Manual (workstation) |

## Terraform Modules

Reusable modules published as standalone repositories:

| Module | Repository | Registry |
|---|---|---|
| Proxmox VM | [dark-vex/terraform-proxmox-vm](https://github.com/dark-vex/terraform-proxmox-vm) | `github.com/dark-vex/terraform-proxmox-vm?ref=vX.Y.Z` |
| Proxmox LXC | [dark-vex/terraform-proxmox-lxc](https://github.com/dark-vex/terraform-proxmox-lxc) | `github.com/dark-vex/terraform-proxmox-lxc?ref=vX.Y.Z` |
| Hetzner Server | [dark-vex/terraform-hetzner-server](https://github.com/dark-vex/terraform-hetzner-server) | `github.com/dark-vex/terraform-hetzner-server?ref=vX.Y.Z` |
| Cloudflare DNS | [dark-vex/terraform-cloudflare-dns](https://github.com/dark-vex/terraform-cloudflare-dns) | `github.com/dark-vex/terraform-cloudflare-dns?ref=vX.Y.Z` |
| Cloudflare Tunnel | [dark-vex/terraform-cloudflare-tunnel](https://github.com/dark-vex/terraform-cloudflare-tunnel) | `github.com/dark-vex/terraform-cloudflare-tunnel?ref=vX.Y.Z` |

## Claude Code MCP Setup

This repo ships a project-scoped `.mcp.json` (Graylog, Grafana, NetBox, Proxmox, Pangolin) with env-var references only — no tokens are committed. Export the required variables before starting Claude Code, e.g. from 1Password:

```sh
export GRAYLOG_MCP_TOKEN="$(op read op://<vault>/<graylog-item>/token)"
export GRAFANA_URL="$(op read op://<vault>/<grafana-item>/url)"
export GRAFANA_API_KEY="$(op read op://<vault>/<grafana-item>/api-key)"
export NETBOX_URL="$(op read op://<vault>/<netbox-item>/url)"
export NETBOX_TOKEN="$(op read op://<vault>/<netbox-item>/token)"
export PROXMOX_MCP_CONFIG_DIR="/path/to/your/proxmox-mcp-config"
export PANGOLIN_CLOUD_BASE_URL="$(op read op://<vault>/<pangolin-cloud-item>/url)"
export PANGOLIN_CLOUD_API_KEY="$(op read op://<vault>/<pangolin-cloud-item>/api-key)"
export PANGOLIN_SELFHOSTED_BASE_URL="$(op read op://<vault>/<pangolin-selfhosted-item>/url)"
export PANGOLIN_SELFHOSTED_API_KEY="$(op read op://<vault>/<pangolin-selfhosted-item>/api-key)"
export PANGOLIN_OPENAPI_FILE="/path/to/pangolin-integration-api.json"
```

Replace the placeholder `op://` paths above with your actual 1Password vault/item names — real paths aren't committed here since internal identifiers are treated as sensitive per this repo's conventions. `mcp-grafana` must be installed and on `PATH`; the NetBox MCP server runs via `uvx netbox-mcp-server` (no separate install needed beyond `uv`). The `proxmox-gozzi`/`proxmox-hpelvisor`/`proxmox-rabbit` servers run via `docker compose -f "$PROXMOX_MCP_CONFIG_DIR/docker-compose.yml"` — set `PROXMOX_MCP_CONFIG_DIR` to wherever you keep that compose file and its Proxmox API credentials locally (not committed here, machine-specific).

The two `pangolin-*` servers (Pangolin Cloud and the self-hosted instance) run [`mcp-pangolin`](https://github.com/FGRibreau/mcp-pangolin) in **read-only mode** (`PANGOLIN_READ_ONLY=true`; only GET calls are exposed, enforced both when listing tools and at call time) and give state only (sites, resources, targets, Newt/site status), not proxy or request logs. There is no release binary, so build it once from the pinned, reviewed commit and put it on `PATH`: `cargo install --git https://github.com/FGRibreau/mcp-pangolin --rev b7aa4adedb0602f556ee985c24d302e923701571 mcp-pangolin`. It needs the Integration API's OpenAPI JSON (`PANGOLIN_OPENAPI_FILE`, kept outside the repo; the spec version should match the instance) and one API key per instance: create them read-only where Pangolin allows scoping, store them in 1Password, never commit them. Bump the pinned commit only after re-reading the diff (the server holds an API key).

## AWX Playbook Execution Setup

Live Ansible playbook runs default to **AWX** via `scripts/awx-run.py` (REST API launch with a scoped OAuth2 Personal Access Token — check mode first, then apply with `--check-job <check-job-id> --confirm-apply`). Local `ansible-playbook` is only for Molecule testing (mandatory), linting, syntax checks, and the documented exceptions in `ansible/CLAUDE.md`. Export the controller URL and token from 1Password before launching jobs (replace placeholders with your actual vault/item names):

```sh
export AWX_URL="$(op read 'op://<vault>/<awx-item>/url')"
export AWX_TOKEN="$(op read 'op://<vault>/<awx-item>/token')"

scripts/awx-run.py list
scripts/awx-run.py inspect <template>-check
scripts/awx-run.py launch <template>-check [--limit <host>] [--survey key=value]
scripts/awx-run.py launch <template>-apply --check-job <check-job-id> --confirm-apply [--limit <host>] [--survey key=value]
```

Optional environment variables: `AWX_ORG` (organization filter/disambiguator), `AWX_CA_BUNDLE` (custom CA bundle; TLS verification is always enabled), `AWX_POLL_INTERVAL` (default `3.0` seconds), and `AWX_TIMEOUT` (default `1800` seconds). `scripts/awx-run.py` validates template pairing and historical check-job fields (including normalized optional-null survey values) before apply, always requires an explicit `--limit` when `ask_limit_on_launch` is true, refuses password-type survey values on CLI arguments, and sanitizes `AWX_URL`/`AWX_TOKEN` before truncating errors as well as from output and tracebacks (playbooks must still set `no_log: true` and `diff: false` on secret-bearing tasks). Never commit URLs, tokens, or decrypted inventory.

Known limitations (check-to-apply revision race and direct AWX launch bypass, effective/inherited RBAC and additive membership reconciliation, and playbook-side `--limit` validation for ops roles) are documented in `ansible/CLAUDE.md` and tracked in follow-up ticket `CODE-171`.
