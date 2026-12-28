# HCP Terraform incident: what is left for the owner (CODE-134, CODE-139)

The incident is closed: CODE-134 and its children CODE-135 to CODE-140, CODE-142 to CODE-147 are Done
(2026-12-20). This file was the map of what waited for the owner; it now records the end state and the few
things that are still open. It holds no secret: only names, ticket numbers and decisions. **Last updated
2026-12-28.** The per-entry rotation evidence is in `docs/credential-rotation-checklist.md` and in the Jira
ticket comments, which are the log.

## 1. Done

- **State off HCP:** all stacks run on the S3 backend (NetBox on R2) with a per-stack GitHub OIDC role; the HCP
  organisation, its workspaces and tokens are deleted, and so are the Bitbucket Cloud leftovers, the
  `TF_API_TOKEN` and `SOPS_AGE_KEY_EC200` secrets and the HCP webhook. The docs no longer describe Terraform
  Cloud as a live backend (#2778). *(CODE-143, CODE-144, CODE-145)*
- **SOPS re-key:** every area is re-keyed and its old recipient retired in `.sops-retired-recipients`: the two
  test clusters, the 12 Terraform stacks (`ec200` removed), the Ansible files and the four production clusters.
  `policy` is a required check on `main`. *(CODE-139)*
- **1Password Connect:** the Terraform CI token and the cluster Connect servers were replaced by new ones; the old
  shared server is deleted. *(CODE-136)*
- **Credential rotations:** cloud and VPS (CODE-137), identity and control plane (CODE-138), application
  secrets, Portainer stack env, Slack webhooks (CODE-140): the entries of `docs/credential-rotation-checklist.md`
  are rotated and proven, or skipped by decision (section 3). The Cloudflare API token that was seen from outside
  our CI is among the rotated ones.
- **Runners:** the Terraform runners were rebuilt without sudo, the e2e runners are separate VMs, and the Terraform
  CI uses the pinned CLI and committed lock files. *(CODE-135, CODE-142, CODE-146)*

## 2. Follow-ups

- [x] **IOC hunt finished** (2026-12-28): owner confirmations, unused `REPO_SCOPED_TOKEN` deletion, and remaining console/log checks (GitHub personal/`Fastnetserv` org, Authentik, OCI both tenancies, Teleport, Cloudflare Audit/Workers/R2/Access, Hetzner, Backblaze B2, VirtFusion, Zabbix, Grafana Cloud, Portainer, DNS/firewall egress) completed with no matching IOC activity; residual retention gaps recorded on Jira `CODE-141` (Done). *(CODE-141)*
- [x] **Zabbix API token and TLS-PSK master rotation**, completed 2026-12-27 (PRs #2885 and #2886: dedicated Super admin API token + TLS-PSK master generation 2 across all 18 enabled hosts and global autoregistration; AWX check runs passed). *(CODE-158)*
- [x] **Runner follow-ups completed:** disk sizes (CODE-148), old runner VMs retired (CODE-149), `gen8-runner` proven on `terraform-bio` (CODE-151).
- [ ] **Runner follow-up still open:** decide per Proxmox stack how applies run in CI. *(CODE-150)*
- [ ] **Backlog tickets from the rotation:** per-LXC passwords (CODE-155), Authentik least privilege
      (CODE-156), retire MinIO and re-initialise SeaweedFS (CODE-157).
- [x] **Follow-up (CODE-139):** the two e2e workflows (`validate-k8s-vms.yml`, `validate-kubenuc.yml`) now pass `SOPS_AGE_KEY_*` through `env:` and `--from-file=age.agekey=/dev/stdin`.
- [ ] **Before the first e2e image bump:** read a real `terraform plan` of the runners stack. *(CODE-153)*
- [x] Confirmed by the owner 2026-12-20: the idle AWS access keys are deactivated (CODE-137), and the Proxmox and
      GitHub log copies were taken before they rotated (CODE-141).

## 3. Already decided (do not reopen without a reason)

- All SOPS age private keys, and so the three Connect credentials files in git, were treated as exposed.
- Auth0 logs: not checked, by decision. 1Password has no audit log on the plan, so the Connect API logs (no
  401 or 403 in the window) are the only compensating evidence.
- Not rotated, accepted: the n8n application secrets (not exposed) and the Bareos database, FD, SD and WebUI
  passwords (not exposed over the internet), recorded on CODE-140. SeaweedFS is re-initialised later instead of
  rotated (CODE-157).
- `charts-test` stays removed; the Terraform CI Connect token lives in `terraform-prod` behind a required
  reviewer.
- Old git history is not rewritten (repository rule): old ciphertext stays decryptable with the old keys, so
  credentials were rotated at the source and hostnames or addresses are accepted as exposed topology.

## Where things are

| What | Where |
|---|---|
| The idea, hygiene, phase A and B, rollback for a cluster-style area | `docs/sops-rekey-runbook.md` |
| The 12 Terraform stacks | `docs/sops-rekey-terraform-runbook.md`, `scripts/sops-rekey-stacks.sh list` |
| The Ansible areas | `docs/sops-rekey-ansible-runbook.md` |
| The production clusters and the Connect replacement | `docs/sops-rekey-clusters-runbook.md` |
| Credential rotation checklist (CODE-137, 138, 140) | `docs/credential-rotation-checklist.md` |
| One phase, fail-closed | `K=~/.sops-rekey scripts/sops-rekey-phase.sh a\|b <stack>` |
| Evidence without printing a value | `scripts/sops-rekey-verify.sh decrypt\|rotated\|list` |
| The guardrail and its rules | `.github/scripts/check-sops-recipients.py`, `.sops-retired-recipients` |
| The epic and the log | Jira CODE-134 (epic), CODE-136 to CODE-145, CODE-148 to CODE-158 |
