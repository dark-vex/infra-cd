---
name: ci-workflows
description: GitHub Actions workflow patterns for infra-cd — Terraform CI (fmt/init/validate/plan/apply), cluster validation (k3s + FluxCD + Robot Framework), and runner selection.
paths: .github/workflows/**, terraform/**
---

# CI Workflows Skill

Use this skill when creating or modifying GitHub Actions workflows. Complex CI decisions (e.g. matrix strategy, environment promotion gates) use Claude Code directly; boilerplate uses the Terraform/Kubernetes agents.

## Terraform CI workflow pattern

All Terraform workflows follow the same pattern. Copy from `.github/workflows/terraform.yml` and adjust the paths and runner.

### Key parameters to change

| Parameter | Location | Example |
|---|---|---|
| `on.push.paths` | trigger | `terraform/netbird/**` |
| `on.pull_request.paths` | trigger | `terraform/netbird/**` |
| `env.TF_WORKING_DIR` | env | `terraform/netbird` |
| `runs-on` | jobs | see runner table below |
| Workflow filename | file name | `terraform-netbird.yml` |

### Runner selection

| Runner | Used for |
|---|---|
| `[self-hosted, PSP, terraform]` | Every Terraform stack except BIO (never a bare `self-hosted`) |
| `[self-hosted, LGU, terraform]` | Gozzi-01 + hpelvisor (BIO, Lugano) |
| `[self-hosted, e2e]` | Dedicated root-enabled VMs for the host-level k3s validation (`validate-kubenuc`, `validate-k8s-vms`); the Terraform runners do not carry it (CODE-146) |

Choose LGU only for stacks that must reach the LGU Proxmox nodes; everything else, cloud providers included, uses PSP.

### Workflow stages

```yaml
permissions:
  id-token: write
  contents: read
  pull-requests: write

# Job uses `environment: terraform-prod` and `runs-on: [self-hosted, PSP, terraform]` (or `LGU` for BIO)
steps:
  - uses: actions/checkout@<pinned-sha>

  - uses: hashicorp/setup-terraform@<pinned-sha>
    with:
      terraform_version: 1.17.3

  - name: Assume the state role (OIDC)
    uses: aws-actions/configure-aws-credentials@<pinned-sha>
    with:
      role-to-assume: ${{ secrets.TF_STATE_ROLE_<STACK> }}
      aws-region: eu-south-1
      role-duration-seconds: 7200

  - name: Terraform Format Check
    run: terraform fmt -check
    working-directory: ${{ env.TF_WORKING_DIR }}

  - name: Terraform Init
    run: terraform init -backend-config="bucket=$STATE_BUCKET" -backend-config="kms_key_id=$STATE_KMS_KEY_ARN"
    working-directory: ${{ env.TF_WORKING_DIR }}
    env:
      STATE_BUCKET: '${{ secrets.TF_STATE_BUCKET }}'
      STATE_KMS_KEY_ARN: '${{ secrets.TF_STATE_KMS_KEY_ARN }}'

  - name: Terraform Validate
    run: terraform validate -no-color
    working-directory: ${{ env.TF_WORKING_DIR }}

  - name: Terraform Plan
    id: plan
    run: terraform plan -no-color -lock-timeout=5m
    working-directory: ${{ env.TF_WORKING_DIR }}
    env:
      TF_VAR_onepassword_token: ${{ secrets.OP_TOKEN }}
      TF_VAR_onepassword_endpoint: ${{ secrets.OP_ENDPOINT }}

  # Post plan as PR comment (copy the comment block from terraform.yml)

  - name: Terraform Apply
    if: github.ref == 'refs/heads/main' && github.event_name == 'push'
    run: terraform apply -auto-approve -lock-timeout=5m
    working-directory: ${{ env.TF_WORKING_DIR }}
    env:
      TF_VAR_onepassword_token: ${{ secrets.OP_TOKEN }}
      TF_VAR_onepassword_endpoint: ${{ secrets.OP_ENDPOINT }}
```

*(Exception: `terraform/netbox/` uses S3 on Cloudflare R2 instead of the AWS OIDC state role — see `terraform-netbox.yml` and `terraform/CLAUDE.md`.)*

## Cluster validation workflow pattern

Reference: `.github/workflows/validate-kubenuc.yml`

Key components:
- Spins up a k3s cluster (version pinned by `INSTALL_K3S_VERSION` in the workflow)
- Installs FluxCD via `flux install`
- Applies cluster manifests
- Runs Robot Framework E2E tests via `tests/robot/robot-test-job.yaml`
- 2-hour timeout
- Triggers on PRs touching `clusters/{cluster}/**`

## Self-hosted Renovate workflow

Reference: `.github/workflows/renovate.yml`

Runs Renovate via GitHub Actions instead of relying solely on the hosted Renovate GitHub App (modeled on `onedr0p/home-ops`'s `renovate.yaml`, see [[reference_homeops_repo_comparison]]):

- Live triggers are the hourly cron (`20 * * * *`), push to `main` on `renovate.json`/`.renovate/**.json5`, and `workflow_dispatch` (`dryRun` defaults to `true`). The earlier "cron/push commented out until the hosted app is uninstalled" note no longer applies: both are enabled, so make sure only one Renovate integration (this workflow or the hosted app) owns the repo, otherwise they open duplicate PRs or fight over `renovate/*` branches.
- Mints a short-lived GitHub App installation token via `actions/create-github-app-token`, scoped to just this repo (`owner` + `repositories` inputs)
- Runs `renovatebot/github-action` with `RENOVATE_AUTODISCOVER: false` and `RENOVATE_REPOSITORIES` locked to `github.repository` — never autodiscover-all
- The GitHub App needs: Checks (write), Contents (write), Issues (write), Pull requests (write), Commit statuses (write), Workflows (write — required because `renovate.json` extends `helpers:pinGitHubActionDigests`, which edits `.github/workflows/*.yml`), Vulnerability alerts (read)
- `RENOVATE_DRY_RUN`/`RENOVATE_PLATFORM_COMMIT` use the current string spellings (`full`/`enabled`) rather than boolean `true` — Renovate accepts booleans via a deprecated legacy coercion, but it logs a warning on every run
- App ID and private key are stored as plain GitHub Actions repo secrets (`RENOVATE_APP_ID`, `RENOVATE_APP_PRIVATE_KEY`) — consistent with how `OP_TOKEN` and the `TF_STATE_*` secrets are already handled in this repo, rather than pulled live from 1Password in-workflow (see `secrets-management` skill for why: no 1Password Service Account exists yet for Actions-time secret loading, only the Connect token used by Terraform)

## Advisory LLM review of Renovate PRs

Two-stage, advisory only (never a required check, never approves):

- `llm-pr-review-context.yml` (`pull_request`, `ubuntu-latest`, **no secrets**): for same-repo Renovate PRs (author `renovate-gihub-app[bot]` or the `renovate` label) builds a bounded, redacted context bundle (overrides, `flate build` base-vs-head diff, filtered file diffs, release notes) via `.github/scripts/llm/build_context.py` and uploads it as artifact `llm-context`.
- `llm-pr-review.yml` (`workflow_run`, runs from the default branch, `llm-review` environment): re-verifies the PR (open, same repo, SHA match, Renovate author/label) from the API, treats the artifact as untrusted data, re-redacts, calls the model once per head SHA (`review.py`; 429 honours `Retry-After`), validates the JSON and upserts one comment keyed by `<!-- llm-review sha=... -->`. Model text is never interpolated into script source.
- Concurrency is per PR (a single global group would drop queued runs: GitHub keeps only one pending run per group); the per-key 10 req/min limit is handled by backoff in `review.py`.
- Because stage 2 only runs from `main`, a first PR cannot test it end to end; use `workflow_dispatch` (inputs `run_id`, `head_sha`, `dry_run`, `force`; `force` re-reviews a SHA the comment already covers) against a stage-1 run after merge.
- Endpoint findings: both `json_object` and `json_schema` work. The endpoint is Ollama Cloud (Hetzner's program closed 2026-11-16). Thinking models think by default, and on Ollama only `reasoning_effort: "none"` turns thinking off (`enable_thinking` and `think=false` are ignored). **With thinking on and `max_tokens` 4000, about 18% of Renovate PRs (19 of the first 104 replayed) returned an empty answer** (`finish_reason=length`, content empty, all tokens spent on reasoning), which the review reported as "LLM unavailable (invalid model output)". `review.py` now defaults `max_tokens` to 8000 and, if the answer is still empty, retries once with `reasoning_effort: none` (`call_with_fallback`; the step log prints `fallback=yes`). `LLM_EXTRA_BODY` / `LLM_MAX_TOKENS` override.
- Evaluation: `.github/scripts/llm/replay_eval.py` replays the review over merged Renovate PRs locally (never posts; diff-only contexts, no flate render), throttled below the per-key request limit and resumable. Positives ("later caused trouble") are guessed from git history (reverts, fix merges touching the same files, human commits on the bot branch) into `labels.json`, which you should correct by hand: the guess finds only a handful of positives in this repo, so recall is statistically weak unless known-bad PRs are added. `--labels-only` and `--dry-run` need no API key.
- Kill switch: empty `LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL` makes stage 2 skip. Offline tests: `python3 -I .github/scripts/llm/test_llm_review.py`.
- `.github/scripts/apply_flate_fixtures.sh` is shared with `validate-flux-render.yml`.

## FluxCD cron update workflow

**Removed.** `flux-cron.yml` (weekly FluxCD component bump, Mondays 3 AM) was deleted in PR #1339 and does not exist in this repo. If a comparable cron-based Flux version bump is wanted again, either add Flux to Renovate's managed scope or re-create a dedicated workflow — don't assume this file exists.

## Required GitHub Actions secrets

| Secret | Purpose | Used by |
|---|---|---|
| `TF_STATE_BUCKET` | AWS S3 state bucket name (`terraform-prod` environment) | All AWS S3-backed Terraform workflows |
| `TF_STATE_KMS_KEY_ARN` | KMS key ARN for SSE-KMS S3 state encryption (`terraform-prod` environment) | All AWS S3-backed Terraform workflows |
| `TF_STATE_ROLE_<STACK>` | Per-stack GitHub OIDC IAM role ARN scoped to `stacks/<stack>/` (`terraform-prod` environment) | Each AWS S3-backed Terraform workflow |
| `OP_TOKEN` | 1Password Connect token (`terraform-prod` environment) | 1Password-using Terraform workflows |
| `OP_ENDPOINT` | 1Password Connect endpoint (`terraform-prod` environment) | 1Password-using Terraform workflows |
| `RENOVATE_APP_ID` | Renovate GitHub App ID | `renovate.yml` |
| `RENOVATE_APP_PRIVATE_KEY` | Renovate GitHub App private key (PEM) | `renovate.yml` |
| `LLM_BASE_URL` | OpenAI-compatible endpoint base URL (`llm-review` environment) | `llm-pr-review.yml` |
| `LLM_MODEL` | Model id served by that endpoint (`llm-review` environment) | `llm-pr-review.yml` |
| `LLM_API_KEY` | Dedicated, revocable key for CI (`llm-review` environment); empty = kill switch | `llm-pr-review.yml` |
| `GITHUB_TOKEN` | Built-in, no configuration needed | All workflows |

## Adding a new Terraform workflow

1. Copy `.github/workflows/terraform.yml` to `.github/workflows/terraform-{name}.yml`
2. Update `on.push.paths`, `on.pull_request.paths`, `env.TF_WORKING_DIR`, `runs-on`
3. If multiple working directories in one workflow, use a matrix or separate jobs (see `terraform-oci.yml` for the multi-job pattern)
4. Add the stack to `stack_names` and `stack_workflow_files` in `terraform/state-bootstrap/` (applied by hand), set `TF_STATE_ROLE_<STACK>` in the `terraform-prod` environment (alongside `TF_STATE_BUCKET` and `TF_STATE_KMS_KEY_ARN`), and confirm the runner is available

## Verification checklist

- [ ] Workflow triggers on the correct file paths
- [ ] Runner is available and has network access to managed infrastructure
- [ ] `terraform fmt -check` is the first step (CI enforces formatting)
- [ ] Plan output is posted as a PR comment
- [ ] Apply only runs on `main` branch push
- [ ] Required secrets (`TF_STATE_ROLE_<STACK>`, `TF_STATE_BUCKET`, `TF_STATE_KMS_KEY_ARN`, etc.) are present in the `terraform-prod` environment / repository settings
- [ ] Workflow file passes YAML validation (`pre-commit run --all-files`)
