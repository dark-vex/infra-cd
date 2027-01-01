---
name: flux-operations
description: FluxCD/GitOps operations for infra-cd — add/update apps, HelmRepositories, SOPS variable substitution, and dependency chains. Hands long kustomize builds to kubernetes-agent.
paths: clusters/**
---

# FluxCD / GitOps Operations Skill

Use this skill when adding or modifying Kubernetes applications, Helm chart sources, or Flux configuration in any cluster.

## When to use

- Adding a new application to a cluster
- Adding a new Helm chart repository
- Updating a HelmRelease values
- Configuring SOPS-encrypted variable substitution
- Setting up `dependsOn` chains between applications
- Creating kubenuc-test overlay patches from kubenuc manifests

## Repository patterns

### Application directory structure

```
clusters/{cluster}/apps/{app-name}/
  deploy.yaml          # Flux Kustomization (namespace: flux-system)
  namespace.yml        # Namespace (if needed) — at the app's top level, never under manifests/
  manifests/
    release.yml        # HelmRelease with chart sourceRef and values
    backup.yml         # Optional: PostgreSQL backup CronJob
  secrets/             # 1Password-backed secrets
    secret-name.yml    # OnePasswordItem CRD
```

On `kubenuc`, `k8s-vms-daniele`, `k3s-rabbit` and `oc-ampere`, add the app's `deploy.yaml` (and `namespace.yml`) to the cluster's `apps/kustomization.yaml`, or it is never applied. The full rules are in `clusters/CLAUDE.md` ("Add a new application to a cluster").

### deploy.yaml template (Flux Kustomization)

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: {app-name}
  namespace: flux-system
spec:
  interval: 15m
  path: ./clusters/{cluster}/apps/{app-name}/manifests
  prune: true
  sourceRef:
    kind: GitRepository
    name: flux-system
  targetNamespace: {app-namespace}
  dependsOn:
    - name: openebs           # if app needs storage
    - name: {db-name}         # if app needs a database
  postBuild:
    substituteFrom:
      - kind: Secret
        name: cluster-vars    # for ${VAR} substitution from SOPS
```

### HelmRelease template

```yaml
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: {app-name}
  namespace: {app-namespace}
spec:
  interval: 15m
  chart:
    spec:
      chart: {chart-name}
      version: ">=1.0.0 <2.0.0"
      sourceRef:
        kind: HelmRepository
        name: {repo-name}
        namespace: flux-system
  values:
    {}
```

### Dependency chain convention

```
openebs → {database} → {application}
```

Always declare `dependsOn` in Kustomization, not in HelmRelease.

### kubenuc-test overlay pattern

`kubenuc-test` reuses `kubenuc` manifests via path reference and applies JSON patches (replica count, storage size). See the `cluster-operations` skill's "kubenuc-test overlay pattern" section for the full patch template — don't duplicate it here, and don't trust a copy of this section anywhere else that doesn't match it.

### Storage class

Use `openebs-hostpath` for all persistent volumes (the default storage class on kubenuc).

### Sync intervals

- `charts.yaml`: `5m`; `apps.yaml`: `10m`; per-app Kustomization and HelmRelease: `15m`
- Never below `5m` without a documented reason (`clusters/CLAUDE.md`)

## SOPS variable substitution

Variables encrypted in `clusters/{cluster}/vars/cluster-vars.sops.yaml` are available as `${VAR_NAME}` in manifests when `postBuild.substituteFrom` references the `cluster-vars` Secret.

Common variables: `${S3_API_HOST}`, `${S3_WEB_HOST}`, `${CLUSTER_DOMAIN}`.

## Agent delegation

`kubernetes-agent` (Agent tool, `subagent_type: kubernetes-agent`) runs these commands in its container. Hand it a build when the output is long and you only need the result (several apps or a whole cluster); run a single `kustomize build` yourself. Brief it once and don't redo its work:

```bash
cd docker/agents && docker compose up -d kubernetes-agent

# Validate after changes
docker compose exec kubernetes-agent kustomize build \
  /workspace/clusters/kubenuc/apps/{app-name}/manifests

# Generate HelmRelease values YAML via Ollama
docker compose exec kubernetes-agent sh -c \
  "echo 'Generate a HelmRelease for {chart} with openebs-hostpath storage' | \
   curl -s $OLLAMA_HOST/api/generate -d @-"
```

## Verification checklist

- [ ] `kustomize build` renders without errors for modified clusters
- [ ] `pre-commit run --all-files` passes (YAML lint, whitespace)
- [ ] `dependsOn` chain is complete and correct
- [ ] Secrets reference 1Password items (not raw values)
- [ ] `kubenuc-test` patches apply correctly if the app exists on both clusters
- [ ] PR created and CI validation passes
