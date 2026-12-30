FROM ghcr.io/actions/actions-runner:2.339.1@sha256:c42d2486c3e48af611257202bf1616cceaa916d5b56d5a1c84a5a138d206e84f

USER root

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    jq \
    python3 \
    python3-venv \
    unzip \
    && (gpasswd -d runner sudo 2>/dev/null || true) \
    && (gpasswd -d runner docker 2>/dev/null || true) \
    && SUDO_FORCE_REMOVE=yes apt-get purge -y --auto-remove sudo \
    && rm -rf /etc/sudoers.d/* /var/lib/apt/lists/*

COPY --chown=root:root --chmod=0755 node-launcher.sh /usr/local/bin/node

# Refuses jobs from forks before any step runs (CODE-187). Script and variable stay together in
# the image: a variable pointing at a missing file would fail every job.
COPY --chown=root:root --chmod=0755 job-guard.sh /usr/local/lib/github-runner/job-guard.sh
ENV ACTIONS_RUNNER_HOOK_JOB_STARTED=/usr/local/lib/github-runner/job-guard.sh

WORKDIR /home/runner
USER 1001:1001
