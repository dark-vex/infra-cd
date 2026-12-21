FROM ghcr.io/actions/actions-runner:2.339.0@sha256:10b27a808cadac719f97ba54e0aad3f97de2809fae33a9d7c0e7173147952359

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

WORKDIR /home/runner
USER 1001:1001
