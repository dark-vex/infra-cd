# HCP Terraform incident: what waits for the owner (CODE-134, CODE-139)

A living checklist so that nothing gets lost between sessions. Everything below needs the owner: a private
key, a console, an approval or a decision. Claude prepares and verifies but never handles a private key.
It holds no secret: only names, ticket numbers and the order of work. **Last updated 2026-12-13.**

How to keep it current: tick an item here when it is done (a small PR, or edit the file locally) and put the
evidence in the Jira ticket named next to it; the ticket comments are the log, this file is the map.
Rules that hold for every item: keys are generated and handled only on the owner's machine, the new private
key goes into a NEW 1Password item (never the old `SOPS Keys` note), nothing with a key or a hostname goes into
Jira or a PR, and an old key is retired only after the proof the runbook asks for.

## 1. Next actions, in order

- [ ] **Make `policy` a required status check on `main`** (Settings, Branches, the `main` rule, required
      status checks, add `policy`; it is the job of the workflow `sops-recipient-policy`). Until then a PR can
      merge without the SOPS guardrail. *(CODE-139)*
- [ ] **Re-key the two test clusters**, `kubenuc-test` first, following `docs/sops-rekey-runbook.md`
      (steps 0 to 6). Ten commands per phase, all rehearsed. Evidence to record on CODE-139: the two masked
      retired keys, the PR numbers, the green e2e runs, and that `decrypt fail` for the old key and the
      data-key check passed. *(CODE-139)*
- [ ] **Re-key `netbox`**, the first Terraform stack and the only one with a CI proof, following
      `docs/sops-rekey-terraform-runbook.md`: `K=~/.sops-rekey scripts/sops-rekey-phase.sh a netbox`, then the
      steps in the runbook. It also moves `SOPS_AGE_KEY_NETBOX` into the environment `terraform-prod`
      (you approve its plan and apply). *(CODE-139)*
- [ ] **Decide `ec200`:** remove the stack, its rule and its secret (its file is only `lxc: {}` and its
      workflow wants a runner label `mxp` that no longer exists), or re-key it offline. *(CODE-139)*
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
      Connect server replacement. PR: *(see CODE-139 / CODE-136)*. The new key must be in the in-cluster
      `sops-age` secret before phase A merges, and the Connect credentials are replaced by a new server, not
      re-encrypted. Revoking a server kills all its tokens at once, and `kubenuc`'s Connect serves the Terraform CI
      (`OP_ENDPOINT`/`OP_TOKEN` in `terraform-prod`), your shell and `docker/agents`.
- [ ] **Ansible** (19 files under one shared key, to be split per family; 6 Zabbix files with the AWX key;
      4 symlinks never re-keyed in place): the runbook. PR: *(see CODE-139)*.
- [ ] **The remaining IOC checks** that only you can run (Authentik events, Hetzner, OCI Audit, Backblaze key
      list, Teleport audit, VirtFusion, the Fastnetserv GitHub org audit-log export, Proxmox pveproxy logs,
      DNS or egress logs for the two IOC domains): the owner checklist is in the CODE-141 comment. *(CODE-141)*

## 3. When the stacks migrate to the new backend (CODE-143, CODE-144)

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
| The 13 Terraform stacks | `docs/sops-rekey-terraform-runbook.md`, `scripts/sops-rekey-stacks.sh list` |
| One phase, fail-closed | `K=~/.sops-rekey scripts/sops-rekey-phase.sh a\|b <stack>` |
| Evidence without printing a value | `scripts/sops-rekey-verify.sh decrypt\|rotated\|list` |
| The guardrail and its rules | `.github/scripts/check-sops-recipients.py`, `.sops-retired-recipients` |
| The epic and the log | Jira CODE-134 (epic), CODE-136, 137, 139, 141, 143, 144, 153 |
