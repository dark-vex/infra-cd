# Clusters — Conventions & Recipes

## Kubernetes Clusters

| Cluster | Type | Purpose | Flux bootstrap |
|---|---|---|---|
| `kubenuc` | VM-based (Proxmox, nodes on `rabbit-01-psp` and `gozzi` hosts) | Primary production — 3 control plane + 3 workers | Flux Operator (`FluxInstance`) |
| `kubenuc-test` | Bare metal | Pre-production testing, overlays `kubenuc` manifests | Legacy classic bootstrap (`flux-system/`) |
| `k3s-prod-test` | k3s | Production-like test environment, overlays `k8s-vms-daniele` manifests | Legacy classic bootstrap (`flux-system/`) |
| `k3s-rabbit` | k3s | Rabbit server cluster | Flux Operator (`FluxInstance`) |
| `k8s-vms-daniele` | VMs | Development cluster | Flux Operator (`FluxInstance`) |
| `oc-ampere` | k3s (OCI, ARM/Ampere) | Flux Operator + Teleport agent + system-upgrade-controller + ngx-webhook (4 real apps) | Flux Operator (`FluxInstance`) |

---

## Cluster Configuration Conventions

Four of the six clusters (`kubenuc`, `k3s-rabbit`, `k8s-vms-daniele`, `oc-ampere`) are managed by the **Flux Operator** via a `FluxInstance` custom resource — there is no `flux-system/` bootstrap directory for these, and no classic `flux bootstrap`-generated manifests in the repo. `kubenuc-test` and `k3s-prod-test` are the two remaining holdouts still on the legacy classic-bootstrap pattern (`flux-system/gotk-components.yaml` + `gotk-sync.yaml`, committed in-repo); don't assume every cluster has a `flux-system/` directory.

```
clusters/{cluster-name}/
├── flux-instance.yaml      # FluxInstance CRD (Flux Operator clusters only)
├── flux-system/            # Legacy classic-bootstrap clusters only (kubenuc-test, k3s-prod-test)
├── cluster-vars.yaml       # Reference to the SOPS-encrypted cluster-vars Secret
├── vars/
│   └── cluster-vars.sops.yaml
├── apps.yaml               # Top-level Kustomization -> ./apps/ (interval: 10m)
├── charts.yaml             # Top-level Kustomization -> ./charts/ (interval: 5m; 1m on
│                           # k3s-rabbit/k8s-vms-daniele/oc-ampere is known pending debt,
│                           # not a documentation error — see Plan C interval-policy work)
├── charts/
│   └── {repo-name}.yml     # HelmRepository manifests
├── components/             # Optional, cluster-specific: shared Kustomize `Component`s
│   └── {component-name}/   # (kind: Component) consumed via an app's manifests/
│       ├── kustomization.yaml   # kustomization.yaml `components:` field — not a Flux
│       └── {resource}.yml       # reconciliation target itself, pure build-time content
└── apps/
    └── {app-name}/
        ├── deploy.yaml     # Per-app Kustomization (interval: 15m), healthChecks the HelmRelease
        ├── namespace.y*ml  # Raw Namespace manifest, only if the app creates its own —
        │                   # lives here, NOT nested under manifests/ (see note below)
        ├── secrets/        # 1Password-backed OnePasswordItem CRDs
        └── manifests/      # HelmRelease (interval: 15m) + any raw Kubernetes manifests
```

**Key conventions:**
- Each application lives in its own directory under `apps/`
- Dependencies are declared explicitly in the per-app Kustomization's `.spec.dependsOn`, not in the HelmRelease
- Common pattern: storage (OpenEBS) → database (PostgreSQL) → application
- Sync intervals in practice: `charts.yaml` `5m`, `apps.yaml` `10m`, per-app Kustomization/HelmRelease `15m` — never go below `5m` anywhere without a documented reason
- All secrets use 1Password `OnePasswordItem`/`ExternalSecret` — **never commit raw secrets**
- An app's own `Namespace` manifest (when it has one) goes at the app's top level and is listed directly in the cluster's root `apps/kustomization.yaml` — never nested under `manifests/`. See "Explicit `apps/kustomization.yaml`" below for why.
- Most apps' `manifests/` have no `kustomization.yaml` of their own — Flux's kustomize-controller auto-generates one, flattening every YAML file in the directory. The moment an app's `manifests/` gets an explicit `kustomization.yaml` (e.g. to pull in a shared `components/` entry), its `resources:` list must name every file in that directory — an explicit list is exhaustive, not additive, and any file left off silently stops rendering with no error. (`net-mon/manifests/kustomization.yaml` previously hit this bug in PR #1561 and was fixed to list both `NetworkPolicy` files.) When adding an explicit `kustomization.yaml` to a previously auto-discovered `manifests/` directory, cross-check its `resources:` against `ls` of that directory, not against what you remember editing.

---

## Common Tasks

### Add a new application to a cluster

1. Create `clusters/{cluster}/apps/{app-name}/deploy.yaml` with a per-app `Kustomization` (path -> `./manifests`, `healthChecks` referencing the `HelmRelease`)
2. Add the `HelmRelease` under `clusters/{cluster}/apps/{app-name}/manifests/release.yml`
3. Add secrets under `clusters/{cluster}/apps/{app-name}/secrets/` using `OnePasswordItem` CRDs
4. Add `dependsOn` in the Kustomization if the app requires storage or a database
5. If the app needs its own `Namespace` (rather than relying on Helm's `install.createNamespace`), put it at `clusters/{cluster}/apps/{app-name}/namespace.y*ml` — **not** nested inside `manifests/` — with `kustomize.toolkit.fluxcd.io/prune: disabled` set on it. This is required on any cluster with an explicit `apps/kustomization.yaml` (step 6): the root `apps` Kustomization applies with no `dependsOn` on anything app-specific, so listing the namespace directly in `apps/kustomization.yaml` guarantees it's created before either the app's `manifests` Kustomization or its `secrets` Kustomization can reconcile — closing off a from-scratch-bootstrap deadlock that a `manifests/`-nested namespace can hit if the app's `manifests` Kustomization `dependsOn`s its own `secrets` Kustomization. `oc-ampere` and `k3s-rabbit` sidestep this entirely by bundling the namespace inside `secrets/` instead — either placement works there since neither cluster's split-secrets apps have this dependsOn shape.
6. `oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`, and `kubenuc` each have an explicit `apps/kustomization.yaml` — add the new app's nested Kustomization file (or its directory, if it has its own wrapper `kustomization.yaml`), **and** its `namespace.y*ml` if it has one, to that `resources:` list, or it silently never gets applied. `kubenuc-test` and `k3s-prod-test` (legacy classic-bootstrap clusters) have no `apps/kustomization.yaml`; Flux/kustomize auto-discovers all YAML files in a path there.

### Add a new Helm repository

1. Add a `HelmRepository` manifest under `clusters/{cluster}/charts/`
2. It's auto-discovered by `clusters/{cluster}/charts.yaml`'s Kustomization (same auto-discovery as above)
3. Use the repository source in `HelmRelease` specs via `sourceRef`

### Update FluxCD components

- **Flux Operator clusters** (`kubenuc`, `k3s-rabbit`, `k8s-vms-daniele`, `oc-ampere`): the Flux version is the `X.Y.x` pin in `flux-instance.yaml` (`spec.distribution.version`): Flux Operator moves patches inside the pin by itself, and Renovate (custom manager in `.renovate/customManagers.json5`) proposes the minor bumps, one PR per cluster and per minor, approval-gated: tick the oldest pending minor in the Renovate Dependency Dashboard to have its PR opened (nothing stops you skipping one). Read the Flux release notes in the PR before merging (a minor can carry breaking changes, e.g. 2.10 promotes the notification `Alert`/`Provider` APIs to `v1`). Do not manually edit unless fixing a bootstrap issue.
- **Legacy classic-bootstrap clusters** (`kubenuc-test`, `k3s-prod-test`): Renovate auto-PRs `flux-system/gotk-components.yaml` bumps — same rule, don't hand-edit outside a bootstrap fix.
- **Flux Operator's own installation** (the `controlplaneio-fluxcd/flux-operator` binary itself, distinct from the `FluxInstance` CR it reconciles): on all four Flux Operator clusters (`kubenuc`, `k8s-vms-daniele`, `oc-ampere`, `k3s-rabbit`) this is now HelmRelease-managed via `clusters/{cluster}/apps/flux-operator/` (`charts/flux-operator.yml` HelmRepository + per-app Kustomization/HelmRelease), Renovate-tracked like any other chart. `k3s-rabbit` was added last (PRs #1799/#1804/#1805), closing the gap previously noted here — no cluster remains on the untracked manual install for this component.
- **`system-upgrade-controller`** (Rancher's k3s auto-upgrade controller, driven by `Plan` CRs under `apps/system-upgrade-controller/`): on `oc-ampere` this is now GitOps-managed (backported to `kubenuc`, `k8s-vms-daniele`, and `k3s-rabbit` in a companion PR) via `clusters/{cluster}/system-upgrade-controller/` (vendored verbatim `crd.yaml` + `controller.yaml` from the matching `rancher/system-upgrade-controller` GitHub release) plus a top-level `clusters/{cluster}/system-upgrade-controller.yaml` Kustomization that `apps` `dependsOn` (health-checked on the controller `Deployment`). This is a **new cluster-scoped CRD/RBAC install**, kept out of `apps/` deliberately — same ownership-separation reasoning as `flux-operator`/`charts`/`cluster-vars` each owning a sibling top-level directory. Renovate's `customManagers` entry only bumps the `image:` tag in `controller.yaml` — a version bump PR does **not** update the CRD schema, RBAC, or ConfigMap; those must be manually re-vendored from the matching release (same convention as `flux-system/gotk-components.yaml`). **Image tags have converged to `v0.20.1` across all four clusters** — not a deliberate pin. Renovate's `customManagers` entry auto-bumped the `image:` tag in all four `controller.yaml` files (commit `9829dab7`, PR #1700, 2026-07-25), exactly the tag-only-bump behavior described above; this was never reconciled against the "pinned to `v0.19.2`" decision previously documented here, which is now stale. Only `oc-ampere`'s vendored `crd.yaml` actually originates from the `v0.20.1` release — `kubenuc`/`k8s-vms-daniele`/`k3s-rabbit` still carry a `v0.19.2`-vintage `crd.yaml` alongside the newer image tag, an unreconciled CRD schema-version skew (CRD only — `controller.yaml`'s Deployment/RBAC/ConfigMap are byte-identical across both versions aside from the vendoring header comment). Not yet known to have caused any issue. See Confluence for the full incident history and live-check details.
- **Explicit `apps/kustomization.yaml`** (listing every app's nested Kustomization file, or its directory for apps with their own wrapper `kustomization.yaml`, instead of relying on kustomize-controller's recursive auto-discovery) is now in place on all four Flux Operator clusters (`oc-ampere`, `k3s-rabbit`, `k8s-vms-daniele`, `kubenuc`) — this closes a dual-ownership bug where an app's live objects were reconciled by both the flattened `apps` Kustomization and its own nested child Kustomization (hit in practice on `oc-ampere`'s and `k8s-vms-daniele`'s `system-upgrade-controller` `Plan` CRs, and on `k8s-vms-daniele`'s `awx/backup/backup.yml` CronJob, which had no nested Kustomization CR of its own and is now listed explicitly to avoid it silently dropping out of the build). See "Add a new application to a cluster" above: any new app on one of these clusters must be added to its `apps/kustomization.yaml`'s `resources:` list.
- **App-owned `Namespace` objects moved out of `manifests/` to the app's top level** on `k8s-vms-daniele` and `kubenuc` (PRs #1707–#1710), listed directly in the cluster's root `apps/kustomization.yaml` so the root `apps` Kustomization owns/creates them. The old pattern — `namespace.y*ml` nested inside `manifests/`, applied only by the app's `manifests` Kustomization, which itself `dependsOn`s the app's `secrets` Kustomization — deadlocks a from-scratch bootstrap: `secrets` can't go `Ready` without the namespace, and the `manifests` Kustomization that would create it never runs while blocked on `secrets`. Invisible on an already-live cluster (the namespace already exists), real on a genuine rebuild. `apps` applies with no `dependsOn` on anything app-specific, so this ownership makes the namespace structurally guaranteed to exist before any per-app Kustomization — `manifests` or `secrets` — can even start reconciling. Safe to move without triggering pruning of the (already-live) namespace because every such manifest carries `kustomize.toolkit.fluxcd.io/prune: disabled`, which exempts the object from garbage collection regardless of which Kustomization currently or formerly owns it. `oc-ampere` and `k3s-rabbit` don't need this — every split-secrets app there already bundles its own `namespace.yml` inside `secrets/` instead, so no `dependsOn` cycle exists on those two clusters. See "Add a new application to a cluster" above for the convention going forward.

### Flux notification alerting (Slack)

Live on `kubenuc`, `k8s-vms-daniele`, and `k3s-rabbit` via `clusters/{cluster}/apps/fluxcd/` (`notifications.yaml`: a `notification.toolkit.fluxcd.io` `Provider`+`Alert` pair, plus `secrets.yaml`/`secrets/slack-secret.yml` syncing a shared `OnePasswordItem` at `vaults/k8s_secrets/items/slack-url` — the same 1Password item across all three, not a per-cluster secret). `eventMetadata.cluster` in the `Alert` must be set to the real cluster name; the tuned `exclusionList` (transient DNS/socket noise) should be copied verbatim. `kubenuc`/`k8s-vms-daniele` additionally have a `github` `Receiver` for push-triggered reconcile and (`kubenuc` only) a `betterstack-bridge` `Provider`/`Alert` scoped to Nextcloud maintenance — neither is part of this pattern; don't copy them when extending alerting to a new cluster.

**Not extended to the other 3 clusters, deliberately:**
- **`oc-ampere`** has no 1Password Operator (`FluxInstance.spec.components` only lists the four core Flux controllers, and there's no `apps/1password/`) — adding Slack alerting here would need introducing 1Password onto the cluster. This is independent of app count: `oc-ampere` has 4 real apps (`flux-operator`, `system-upgrade-controller`, `teleport-agent`, `ngx-webhook`; see `clusters/oc-ampere/CLAUDE.md`), not just Teleport — the no-1Password gap, not app scope, is what blocks this. Needs a product decision (add 1Password there, or use a different secret mechanism), not a copy-paste.
- **`kubenuc-test` and `k3s-prod-test`** are the two legacy classic-bootstrap clusters (auto-discovery, no `apps/kustomization.yaml`). Every app there is either flat auto-discovered files or a nested `Kustomization` CR that cross-references another cluster's real content (see "Add a new application to a cluster" and `kubenuc-test`'s `overlays kubenuc manifests` convention) — there's no clean shape for notifications specifically: a flat copy would apply the production `OnePasswordItem`, which no test cluster can resolve (the e2e has no 1Password operator and no token since CODE-152); a nested `secrets` Kustomization pointed at its own `apps/fluxcd/secrets/` would be double-reconciled by auto-discovery (the exact class of bug fixed in PRs #1697–#1710); and cross-referencing the paired live cluster's whole `apps/fluxcd/` directory drags in resources that don't belong on a test cluster (`kubenuc`'s Nextcloud-specific `betterstack-bridge`, or a `webhook-ingress.yaml` that needs its own `postBuild.substituteFrom` to avoid applying a literal, invalid `${FLUX_WEBHOOK_HOST:=...}` hostname). Needs its own design, not a template copy: `k3s-prod-test` once had one (a `fluxcd` mirror that cross-referenced the paired cluster's directory and patched the drag-in away), removed in CODE-152 because nothing could run it (see the next bullet); it remains in git history.
- **`k3s-prod-test` has no `fluxcd` or `teleport-agent` mirror any more (removed in CODE-152).** Both applied production `secrets` paths (real `OnePasswordItem`s), were excluded from `validate-k8s-vms.yml`, and could not run without the 1Password operator the e2e no longer deploys. Both stay in that workflow's `EXCLUDED_APPS` on purpose: the real `k8s-vms-daniele/apps/fluxcd/` has no `deploy.y*ml`, so without the exclusion the per-app loop would fail closed, and `teleport-agent` would otherwise fall through to its production deploy. The mirror shape that cross-referenced `k8s-vms-daniele/apps/fluxcd` and patched it (JSON6902 `eventMetadata.cluster`, `$patch: delete` for the `Receiver`, the webhook `Ingress` and the nested `slack-secrets` `Kustomization`) is in git history if a notifications mirror is ever needed again.

### Level-based Flux freshness alerting (CODE-163)

None of the four production clusters run Prometheus Operator (`PrometheusRule` CRD). Level-based Flux freshness alerting for `kubenuc` and `k8s-vms-daniele` lives in `terraform/grafana/alerting.tf` (`grafana_rule_group.flux_freshness_guard`, routed to `infra-slack`), using the already-live `controller_runtime_reconcile_total` metric (0 new active series against the 15,000 Grafana Cloud cap): `Flux*GitRepositoryStalled` (`critical`, `no_data_state = "Alerting"`, `for = "15m"`) and `Flux*ReconcileErrorsSustained` (`warning`, `for = "1h"`). `controller_runtime_reconcile_total` aggregates all `GitRepository` objects in the controller (`result!="error"` includes `requeue_after`), so the stalled rule catches a stalled controller or missing scrapes rather than a single stale/suspended `Kustomization` or a second `GitRepository`, and the sustained-error rule can miss or reset on `HelmRelease` `Stalled`, `dependsOn`-waiting Kustomizations, or `>20m` intervals without a shorter `retryInterval`. `gotk_reconcile_condition` was removed in Flux 2.x, and both `gotk_.*` and `flux_resource_info` are currently dropped in Alloy `write_relabel_config`; exposing a scoped `flux_resource_info` subset requires live `query_prometheus` verification of label names and series headroom first.

**Open gaps on the other two production clusters:**
- **`k3s-rabbit`** has no metrics stack in-cluster (no Grafana Alloy or Prometheus) — it has event-based Slack alerts and GitHub commit statuses only. Needs a product decision (deploy `grafana-alloy` with proxy egress and series-budget review, or add an external dead-man check).
- **`oc-ampere`** has neither a 1Password Operator / `apps/fluxcd/` Slack alerting nor a metrics stack in-cluster. Needs both decisions (secret mechanism for Flux notifications, and ARM64-compatible metrics/alerting or external dead-man check).

---

## CI Workflows

| Workflow | Trigger | Purpose |
|---|---|---|
| `validate-kubenuc.yml` | PR | Full `kubenuc` cluster E2E validation (2h timeout) |
| `validate-k8s-vms.yml` | PR | `k8s-vms-daniele` cluster validation |
| `validate-k3s-rabbit.yml` | PR | `k3s-rabbit` cluster E2E validation (1h timeout) — real k3s + Flux install + reconcile; 3 of 4 real apps are excluded (each carries a live external side-effect), and `flux-operator` deploys for real via tier 3 (same as `oc-ampere`'s `flux-operator`); also proves bootstrap, GitRepository resolution, the chart source, and the top-level `system-upgrade-controller` install |
| `validate-oc-ampere.yml` | PR | `oc-ampere` cluster E2E validation (1h timeout) — 2 of 4 real apps (`flux-operator`, `ngx-webhook`) deploy for real; runs on `ubuntu-latest` (since #2620; x86_64) against genuinely ARM64 production compute, so it validates manifest/reconciliation correctness, not ARM64 image availability |
| `validate-apps-kustomization.yml` | PR/push touching `{cluster}/apps/**` | Static check: every `apps/` directory is referenced by the cluster's root `apps/kustomization.yaml`, and every listed entry resolves to a real file/directory |
| `security-static-analysis.yml` | PR/push to `clusters/**` | KubeLinter static analysis + checkov across all cluster apps |
| `gitleaks.yml` | PR/push to `main` | Secret scanning |

`validate-kubenuc.yml` runs k3s + Flux CD with a 2-hour timeout and Robot Framework E2E tests via `tests/robot/robot-test-job.yaml`; `validate-k8s-vms.yml` (cert-manager and a test ClusterIssuer, but no CoreDNS override and no Robot Framework), `validate-k3s-rabbit.yml` and `validate-oc-ampere.yml` (no cert-manager/ClusterIssuer, no CoreDNS override, no Robot Framework) have a smaller step footprint — keyed to conditions those clusters don't have (no `Ingress`/`cert-manager` on any of the three, no `-test` mirror cluster or `apps/1password/` on `k3s-rabbit`/`oc-ampere`).

**E2E credentials (CODE-152):** `validate-kubenuc.yml` and `validate-k8s-vms.yml` no longer deploy the 1Password operator and no longer pass `secrets.OP_TOKEN` to the job, so no `OnePasswordItem` can resolve in the throwaway cluster. Mirrors that needed credentials either use static, SOPS-encrypted test credentials under `clusters/kubenuc-test/test-credentials/<app>/` (forgejo, harbor, nextcloud; decrypted with the `sops-age` secret, kept outside the auto-discovered `apps/` tree), no longer apply the production secrets path because nothing consumes it (postgresql; sso, whose HelmReleases carry `kustomize.toolkit.fluxcd.io/reconcile: disabled` so kustomize-controller never creates them), or are in `EXCLUDED_APPS`. `.github/scripts/e2e-preflight-opi.sh` (tests: `test-e2e-preflight-opi.sh`, run by the `test-e2e-preflight` workflow) refuses, before any app is deployed, a non-excluded app whose mirror directory or real deploy file holds a `OnePasswordItem`, following `path: ./clusters/...` lines and local kustomize `resources:`/`components:`/`bases:` transitively; a read error while scanning also fails the run. It is a fast tripwire for recognised committed YAML, not a renderer. Not seen: items rendered by Helm, JSON or flow-style manifests, remote bases, symlinked files, and the generic top-level resources applied before it runs. For such an item the missing CRD should fail the run, but that is no guarantee: it may only show at the 30-minute `kubectl wait kustomization --all` (HelmRelease waits ignore failures). Give such an app static test credentials or exclude it with a documented reason. **Still to do outside git:** the files that held the per-consumer Connect tokens, `clusters/{kubenuc-test,k3s-prod-test}/1password-secrets/`, were removed (CODE-152; removing the files does not revoke the tokens), but their ciphertext stays in git history and the jobs still receive the age keys it was encrypted to, so the tokens must be revoked in 1Password (safe: the test clusters are ephemeral). `OP_TOKEN` itself stays a repo-level secret used by the Terraform workflows, so any same-repo PR workflow can still reference it: this change removes the exposure through manifests, it is not a boundary.

All four cluster E2E workflows use a shared `EXCLUDED_APPS`-first, fail-closed per-app loop: an app not in `EXCLUDED_APPS` must resolve via a `-test` mirror directory, a real per-app `deploy.y*ml`, or (added for `k3s-rabbit`/`oc-ampere`) a `dirname()`-resolved raw-file entry in the root `apps/kustomization.yaml` — anything else fails the job rather than silently skipping. `validate-kubenuc.yml` and `validate-k8s-vms.yml` run their `cluster-test` job on `[self-hosted, e2e]`: since CODE-135/146 that label belongs to the dedicated, root-enabled e2e runner VMs (one per Proxmox host; the Terraform runners are sudo-less and do not carry it), `validate-k3s-rabbit.yml` and `validate-oc-ampere.yml` run entirely on `ubuntu-latest`. No `concurrency:` guard exists across these — confirmed unnecessary: each e2e runner processes one job at a time, and the runner's job hook resets k3s and its data before and after every job. `e2e-runner-smoke.yml` (manual, no secrets) proves a newly registered e2e runner before it takes real jobs.

**`validate-kubenuc.yml` and `validate-k8s-vms.yml` still don't build the real root `apps/kustomization.yaml`:** both derive their app list from `git diff` path-parsing and create one synthetic `flux create kustomization app-<name>` CR per changed app, never building/applying a Kustomization pointed at the whole `clusters/{cluster}/apps` directory. Both also deploy exclusively from the `-test` cluster directories (`kubenuc-test`, `k3s-prod-test`), which don't have a root `apps/kustomization.yaml` at all — only the prod directories (`kubenuc`, `k8s-vms-daniele`, plus `k3s-rabbit`/`oc-ampere`) do. The specific failure mode that motivated this — an app directory silently un-owned or double-listed because the real `resources:` list was never checked — is closed: `validate-apps-kustomization.yml` statically validates every cluster's real `apps/kustomization.yaml` directly (orphaned app directories, stale/typo'd entries) on every PR touching its `apps/`, independent of what the two E2E workflows happen to exercise. It does not run `kustomize build` against the file, so it won't catch invalid YAML or duplicate resource entries within an otherwise-complete list — only orphans and dangling paths. See memory `project_kubenuc_e2e_bootstrap_gap.md` / `project_k8s_vms_e2e_ci_gap.md` for the E2E-workflow history this doesn't change.

---

## Renovate

**k3s versions:** the `k3s-io/k3s` rule in `.renovate/versioning.json5` disables major/minor and sets `separateMinorPatch: true`, so Renovate proposes only the patch/build update inside each cluster's pinned minor channel (without it the patch shared a bucket with the disabled minor and was never proposed).

### Benign `Excess registryUrls` warning

During Renovate runs you will see:

```
WARN: Excess registryUrls found for datasource lookup - using first configured only
```

This is **expected and harmless**. Several `HelmRepository` names (e.g. `1password-chart`, `grafana-charts`) are intentionally defined in multiple cluster directories — per-cluster isolation is by design. Renovate's Flux/helm manager aggregates all matching repo definitions repo-wide and attaches the URL once per occurrence; the helm datasource uses only the first URL. Because every duplicate name maps to the **same URL** across all clusters, the correct URL is always used. No action needed; do not rename `HelmRepository` resources to silence this warning.
