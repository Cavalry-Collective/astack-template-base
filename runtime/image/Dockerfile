# Agent image: the Hermes base plus the small toolset every agent here expects.
#
# Built on the host by runtime/host/agents-sync whenever this file changes, and
# tagged hermes-agent-local. Never `docker commit` a running container: an image
# nobody can rebuild cannot take an upstream patch.
#
# The base is multi-arch (amd64 + arm64), so the same file builds on Graviton.
# Bump BASE to a release tag (vX.Y.Z) and re-pin the digest with:
#   docker buildx imagetools inspect nousresearch/hermes-agent:<tag>
ARG BASE=nousresearch/hermes-agent:v0.22.5@sha256:9c5561579f3ffdf333401797094ac3a743738d6c25d40f4331c7bf77b694238d
FROM ${BASE}

USER root

# gh comes from GitHub's own keyed apt repo; jq and python-is-python3 from Debian.
# libbrotli1 >= 1.1.0-2+deb13u1 patches CVE-2026-111497 in the system library (curl and
# fontconfig link it); the base ships 1.1.0-2+b7. The build stops if the fix is missing.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg git jq python-is-python3 libbrotli1; \
    dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libbrotli1)" ge 1.1.0-2+deb13u1; \
    install -m 0755 -d /etc/apt/keyrings; \
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli.gpg; \
    chmod 0644 /etc/apt/keyrings/githubcli.gpg; \
    echo "deb [signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends gh; \
    apt-get clean; rm -rf /var/lib/apt/lists/*

# Slack adapter pins. slack-sdk >= 3.44.1 ends the Socket Mode "Session is closed"
# zombie loop; brotlicffi >= 1.2.1.0 patches CVE-2026-111497. uv sits off PATH in
# the base and the venv has no pip.
RUN set -eux; \
    uv=""; for c in /opt/hermes/tools/uv-*/uv /usr/local/bin/uv /usr/bin/uv; do [ -x "$c" ] && { uv="$c"; break; }; done; \
    [ -n "$uv" ] || { echo "uv not found in the base image"; exit 1; }; \
    "$uv" pip install --python /opt/hermes/.venv/bin/python --no-cache \
      --exclude-newer-package brotlicffi=2026-10-23T00:00:00Z \
      slack-bolt==1.30.0 slack-sdk==3.44.1 brotlicffi==1.2.1.0

# The pinned slack-sdk makes the adapter call agents.sessions.setStatus, which Slack
# rejects for Hermes' free-text status. Turn it off; remove when Hermes fixes it.
RUN set -eux; \
    f=/opt/hermes/plugins/platforms/slack/adapter.py; \
    if grep -qxF '_AGENT_SESSIONS_SUPPORTED: Optional[bool] = None' "$f"; then \
      sed -i 's/^_AGENT_SESSIONS_SUPPORTED: Optional\[bool\] = None$/_AGENT_SESSIONS_SUPPORTED: Optional[bool] = False/' "$f"; \
    else echo "note: slack agent-sessions anchor not found; check the patch after a Hermes bump"; fi

# pnpm for developer agents working on Node repos. Node 25+ no longer ships
# corepack, so install a pinned pnpm globally. Projects that pin another version
# in packageManager still get it: pnpm switches itself per repo. The base sets
# npm's global prefix off PATH, hence --prefix /usr/local.
ARG PNPM_VERSION=10.25.0
RUN set -eux; npm install -g --prefix /usr/local --no-fund --no-audit "pnpm@${PNPM_VERSION}"; pnpm --version

RUN set -eux; \
    for b in gh git curl jq python3 node pnpm; do command -v "$b" >/dev/null || { echo "MISSING: $b"; exit 1; }; done; \
    env -i /bin/bash -l -c "command -v jq" >/dev/null || { echo "jq missing from a stripped-env login shell"; exit 1; }

# Do not add USER or ENTRYPOINT. The base s6 /init must start as root and drops
# to the hermes user (uid 10000) for the gateway.
