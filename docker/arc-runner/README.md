# infra-cd-arc-runner

Custom hardened runner image for the GitHub Actions Runner Controller (ARC)
scale sets deployed on `kubenuc` (`clusters/kubenuc/apps/arc-runners/`).

## What it changes over `ghcr.io/actions/actions-runner`

- Installs tools required by this repository's Terraform and OIDC workflows:
  `ca-certificates`, `curl`, `git`, `jq`, `python3`, `python3-venv`, `unzip`.
- Installs `/usr/local/bin/node` (`node-launcher.sh`), which invokes the
  Node.js runtime bundled under `/home/runner/externals/` so
  `hashicorp/setup-terraform`'s `#!/usr/bin/env node` wrapper works without
  maintaining a second Node.js installation.
- Hardens parity with `ansible/github-runner` (`terraform` profile): removes
  `runner` from the `sudo` and `docker` groups, purges `sudo`, and removes
  `/etc/sudoers.d/*`.
- Runs as numeric `USER 1001:1001` so Kubernetes `runAsNonRoot: true` accepts
  the image directly without non-numeric username errors.

- Bakes in `job-guard.sh` as the job-started hook, refusing jobs from forks before any step
  runs (CODE-187; details in `ansible/github-runner/README.md`). `job-guard-test.sh` checks it
  in the smoke test.

Merging a change under this directory changes the live runners: the build pushes the same
version tag and both scale sets pull it with `imagePullPolicy: Always`. Roll back by reverting
the commit, which rebuilds the image.

## Base image updates

The base image tag and digest in `Dockerfile` are pinned and tracked by
Renovate's built-in `dockerfile` manager. When updating the runner version,
also update the image tag referenced in
`clusters/kubenuc/apps/arc-runners/manifests/release-*.yml`. Both releases set
`imagePullPolicy: Always` so nodes do not serve stale cached layers while on a
mutable version tag; after anonymous pull is verified, you can optionally pin
the verified `image:tag@sha256:<digest>` from `build-arc-runner.yml`'s job
summary (tracked by `.renovate/customManagers.json5`).

## First publish to GHCR (bootstrap order)

1. Merge to `main` and let `.github/workflows/build-arc-runner.yml` push
   `ghcr.io/dark-vex/infra-cd-arc-runner`.
2. The GHCR package is created **private** on its first push. Nothing secret is
   inside the image. Make the package **Public** once (GitHub Package settings
   -> Change visibility), then re-run `build-arc-runner.yml`'s `publish` job
   so the anonymous pull verification succeeds and `kubenuc` can pull without
   `imagePullSecrets`.
3. Only **after** anonymous pull succeeds, create the 1Password item
   `vaults/k8s_secrets/items/arc-github-app` so ARC does not register scale
   sets and claim jobs into `ImagePullBackOff` before the image is pullable.
