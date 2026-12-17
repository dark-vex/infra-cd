# HCP Terraform incident: what waits for the owner (CODE-134, CODE-139)

A living checklist so that nothing gets lost between sessions. Everything below needs the owner: a private
key, a console, an approval or a decision. Claude prepares and verifies but never handles a private key.
It holds no secret: only names, ticket numbers and the order of work. **Last updated 2026-12-15.**

How to keep it current: tick an item here when it is done (a small PR, or edit the file locally) and put the
evidence in the Jira ticket named next to it; the ticket comments are the log, this file is the map.
Rules that hold for every item: keys are generated and handled only on the owner's machine, the new private
key goes into a NEW 1Password item (never the old `SOPS Keys` note), nothing with a key or a hostname goes into
Jira or a PR, and an old key is retired only after the proof the runbook asks for.

## 0. Time-critical: evidence that expires, and one finding (CODE-141)

- [ ] **Preserve it first, today.** Proxmox, on each node: copy `/var/log/pveproxy/access.log*` (rotates daily,
      7 kept, so 12-04 and 12-05 are about to be lost) and `journalctl -u pveproxy -u pvedaemon -u ssh --since
      2026-12-04`, search them for the three IOC addresses and list the source of successful logins. GitHub keeps
      git events only 7 days: export your personal Security log and the Fastnetserv org audit log (Settings,
      Audit log). The exact commands are in the CODE-141 comment.
- [ ] **Finding: the Cloudflare API token named `Terraform` was used from Azure address ranges, outside our
      CI**, 11 times on 12-05 and 12-06: 77 read-only reads of exactly the objects the `cloudflare-tunnel` stack
      manages (the footprint of a Terraform refresh of that one stack), no writes, nothing after 12-06. It fits an
      HCP Terraform run and it fits someone using the token; HCP's own audit is gone, so the two cannot be told
      apart. After exporting the Cloudflare audit log, **rotate that token first** (CODE-138), and review the token
      list (names, last used, creation dates).
- [ ] **Delete the HCP webhook** on the repository and **revoke the HCP GitHub authorization** (personal and
      org), after the evidence above is saved. Do not wait for CODE-145.
- [ ] **Confirm what only you can:** the Snyk webhook edited today 15:16 UTC; the three DNS records created in one
      batch on 12-06 around 11:40 UTC and the TLS setting changes on 12-09 (from one IPv6 /48: yours?); that PR #2598
      (a two-line haproxy TLS change) came from your own Claude Code session; and what the old repository secrets
      `REPO_SCOPED_TOKEN` and `PUB_KEY` (2022) are (delete or rotate if unused).

## 1. Next actions, in order

- [x] **Make `policy` a required status check on `main`** (Settings, Branches, the `main` rule, required
      status checks, add `policy`; it is the job of the workflow `sops-recipient-policy`). Until then a PR can
      merge without the SOPS guardrail. *(CODE-139)*
- [x] **Re-key the two test clusters** (done 2026-12-14: #2648, #2649, canary #2650, old keys retired in #2652),
      `kubenuc-test` first, following `docs/sops-rekey-runbook.md`
      (steps 0 to 6). Ten commands per phase, all rehearsed. Evidence to record on CODE-139: the two masked
      retired keys, the PR numbers, the green e2e runs, and that `decrypt fail` for the old key and the
      data-key check passed. *(CODE-139)*
- [x] **Re-key `netbox`** (done 2026-12-14: #2653, #2655, canary closed, old key retired in #2657), the first Terraform stack and the only one with a CI proof, following
      `docs/sops-rekey-terraform-runbook.md`: `K=~/.sops-rekey scripts/sops-rekey-phase.sh a netbox`, then the
      steps in the runbook. It also moves `SOPS_AGE_KEY_NETBOX` into the environment `terraform-prod`
      (you approve its plan and apply). *(CODE-139)*
- [x] **Decide `ec200`:** removed the stack (`terraform/proxmox/ec200/`), its workflow (`terraform-mxp.yml`),
      its SOPS rule and retired its old key. Follow-ups: delete repo secret `SOPS_AGE_KEY_EC200`, hand-apply
      the `state-bootstrap` role removal, and delete the HCP workspace under CODE-145. *(CODE-139)*
- [ ] **Deactivate the idle AWS access keys** in the IAM console (reversible, delete them after a week if
      nothing broke): `terraform-s3-read` (AKIA..DOJD, idle since 2026-09-18), `aws-cli` (AKIA..CI7O, idle since
      2025-11) and `birrificiosottobisio-backups` (AKIA..QT6Y, idle since 2024-03), once you are sure nothing
      uses them. The four live keys are rotated later with their consumers. *(CODE-137)*
- [ ] **Review the 1Password Connect servers and tokens** in the console: list every server and token (name,
      vaults, expiry, last used), map each to a consumer, revoke only those with no consumer and an old last-used
      date after a test, and give each trust domain its own token with only the vaults it needs. This is the
      input the production-cluster runbook needs. *(CODE-136)*

## 2. Coming from the open work (links get filled in when the PRs are merged)

- [ ] **Production clusters** (`k3s-rabbit`, then `k8s-vms-daniele`, `kubenuc` last): the runbook with the
      Connect server replacement. PR: #2654 (merged), `docs/sops-rekey-clusters-runbook.md`. The new key must be in the in-cluster
      `sops-age` secret before phase A merges, and the Connect credentials are replaced by a new server, not
      re-encrypted. Revoking a server kills all its tokens at once, and `kubenuc`'s Connect serves the Terraform CI
      (`OP_ENDPOINT`/`OP_TOKEN` in `terraform-prod`), your shell and `docker/agents`.
- [ ] **Ansible** (19 files under one shared key, to be split per family; 6 Zabbix files with the AWX key;
      4 symlinks never re-keyed in place): the runbook. PR: #2651 (merged), `docs/sops-rekey-ansible-runbook.md`.
- [ ] **The remaining IOC checks** that only you can run (Authentik events, Hetzner, OCI Audit in both
      tenancies, Backblaze key list, Teleport audit, VirtFusion, Zabbix and Grafana and Portainer audit or token
      lists, `gh auth refresh -s admin:org` so org secrets and app installations can be listed, DNS or egress logs for
      the two IOC domains): the twelve-step owner checklist is in the CODE-141 comment. *(CODE-141)*

## 3. When the stacks migrate to the new backend (CODE-143, CODE-144)

HCP Terraform was restored on 2026-12-15. The plan does not change: the stacks are rebuilt in the new backend
by `import`, not by copying state, because HCP state is assumed exposed. We are on the free plan, so there is no
HCP audit trail to export. State holds data-source values in plain text (the `terraform/aws` state holds the
1Password `aws_credentials` item's key), so rotate that key or use a fresh IAM user before applying the bootstrap.

- [ ] Apply `terraform/state-bootstrap` (needs fresh AWS admin credentials after the CODE-137 rotation), then
      migrate the 12 HCP stacks by import, in waves (a `0 add / 0 change / 0 destroy` gate each). *(CODE-143, CODE-144)*
- [ ] **Re-key each of those stacks in the same sitting as its migration**, with the workflow re-enabled only
      for the migration PR (the first run must be the PR plan; a push to `main` applies). Retire the old key only
      after the first green plan. `aws` and `backblaze` are split together. *(CODE-139)*

## 4. Credential rotations that follow (the keys do not undo exposure that already happened)

- [ ] Rotate the credentials themselves: cloud and VPS (CODE-137), identity and control plane (CODE-138),
      application secrets, the shared LXC password and Slack webhooks (CODE-140). The per-domain rule: right after
      a domain's age key is excluded and its data key is new, rotate that domain's values.
- [ ] **Before the first e2e image bump:** read a real `terraform plan` of the runners stack. *(CODE-153)*
- [ ] **Follow-up:** the two e2e workflows expand `${{ secrets.SOPS_AGE_KEY_* }}` into the shell text of a
      step; pass it through `env:` and `--from-file=age.agekey=/dev/stdin` instead. *(CODE-139)*
- [ ] **When HCP returns:** audit and decommission the HCP organisation, update the docs. *(CODE-145)*

## 5. Already decided (do not reopen without a reason)

- All SOPS age private keys, and so the three Connect credentials files in git, are treated as exposed.
- Auth0 logs: not checked, by decision. 1Password has no audit log on the plan, so the Connect API logs (no
  401 or 403 in the window) are the only compensating evidence.
- The Zabbix TLS-PSK master and the Zabbix Super Admin token are **not** rotated for now; the six Zabbix SOPS
  files are re-keyed like the others and their values stay. Revisit if the AWX key or the PSK master is ever
  found used.
- `charts-test` stays removed; the Terraform CI Connect token is a new one in `terraform-prod` behind a
  required reviewer, and the old one is revoked.
- Old git history is not rewritten (repository rule): old ciphertext stays decryptable with the old keys, so
  credentials are rotated at the source and hostnames or addresses are accepted as exposed topology.

## 6. Housekeeping on the owner's machine

- [ ] Fast-forward the main checkout before any Terraform or Ansible work: `git switch main && git merge
      --ff-only origin/main` (a plain `git pull` is blocked by the long-staged `.claude/settings.json`). It is
      far behind `origin/main`, so the new scripts and runbooks are not there yet.
- [ ] If the SSH agent still answers `signing failed`, unlock the 1Password SSH agent; commits still sign, and
      pushes can go over HTTPS with `gh` meanwhile.

## Where things are

| What | Where |
|---|---|
| The idea, hygiene, phase A and B, rollback for a cluster-style area | `docs/sops-rekey-runbook.md` |
| The 12 Terraform stacks | `docs/sops-rekey-terraform-runbook.md`, `scripts/sops-rekey-stacks.sh list` |
| Credential rotation checklist (CODE-137, 138, 140) | `docs/credential-rotation-checklist.md` |
| One phase, fail-closed | `K=~/.sops-rekey scripts/sops-rekey-phase.sh a\|b <stack>` |
| Evidence without printing a value | `scripts/sops-rekey-verify.sh decrypt\|rotated\|list` |
| The guardrail and its rules | `.github/scripts/check-sops-recipients.py`, `.sops-retired-recipients` |
| The epic and the log | Jira CODE-134 (epic), CODE-136, 137, 139, 141, 143, 144, 153 |
