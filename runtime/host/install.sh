#!/usr/bin/env bash
# One-time host setup, run by cloud-init on first boot (and safe to re-run).
# Installs Docker and the sync tools, writes /etc/agents/host.env, fetches the repo
# deploy key, and starts the sync and watchdog timers.
#
# Environment (from the cloud-init template):
#   REPO_URL REPO_BRANCH SECRETS_BACKEND DEPLOY_KEY_ID [AWS_REGION | GCP_PROJECT]
set -euo pipefail

if command -v dnf >/dev/null; then          # Amazon Linux 2023
  dnf install -y -q docker git jq rsync python3-pyyaml cronie >/dev/null
elif command -v apt-get >/dev/null; then    # Debian / Ubuntu
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq docker.io git jq rsync python3-yaml curl >/dev/null
fi
systemctl enable --now docker

install -d -m 0755 /etc/agents /opt/agents /opt/agents/data /opt/agents/mounts
install -d -m 0700 /opt/agents/secrets
cat >/etc/agents/host.env <<ENV
REPO_URL=$REPO_URL
REPO_BRANCH=$REPO_BRANCH
SECRETS_BACKEND=$SECRETS_BACKEND
AWS_REGION=${AWS_REGION:-}
GCP_PROJECT=${GCP_PROJECT:-}
DEPLOY_KEY_ID=${DEPLOY_KEY_ID:-}
ENV
chmod 0644 /etc/agents/host.env

# Swap: Hermes start-up and dependency installs spike memory on small instances.
if [[ ! -f /swapfile ]]; then
  fallocate -l "${SWAP_SIZE:-2G}" /swapfile && chmod 600 /swapfile && mkswap -q /swapfile
  echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi
swapon -a || true

# Read-only deploy key for a private SSH repo (DEPLOY_KEY_ID is empty for HTTPS).
# The key may be added after `terraform apply`, so wait up to 30 minutes for it.
install -d -m 0700 /root/.ssh
if [[ -n "${DEPLOY_KEY_ID:-}" && ! -s /root/.ssh/agents_deploy_key ]]; then
  for _ in $(seq 60); do
    if key=$(/usr/local/bin/fetch-secret "$DEPLOY_KEY_ID"); then
      (umask 077; printf '%s\n' "$key" >/root/.ssh/agents_deploy_key); break
    fi
    echo "waiting for $DEPLOY_KEY_ID in the secret store"; sleep 30
  done
  [[ -s /root/.ssh/agents_deploy_key ]] || { echo "no deploy key after 30 minutes; add it, then rerun $0" >&2; exit 1; }
fi
[[ -s /root/.ssh/agents_deploy_key ]] && export GIT_SSH_COMMAND="ssh -i /root/.ssh/agents_deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
[[ -d /opt/agents/repo/.git ]] || git clone --quiet --branch "$REPO_BRANCH" "$REPO_URL" /opt/agents/repo

for f in agents-sync fetch-secret hx watchdog; do
  ln -sfn "/opt/agents/repo/runtime/host/$f" "/usr/local/bin/$f"
done
cp /opt/agents/repo/runtime/host/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now agents-metadata-block.service agents-sync.timer agents-watchdog.timer
systemctl start agents-sync.service || true
echo "agent host ready; follow /var/log/agents-sync.log"
