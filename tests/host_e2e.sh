#!/usr/bin/env bash
# User flow: "declare an agent in git, the host deploys it, a change redeploys it,
# removing it stops it". Runs the real runtime/host/agents-sync inside a Linux
# container against the local Docker daemon, with file-based secrets and fake
# chat tokens. No cloud account needed.
#
#   tests/host_e2e.sh [work dir under a Docker-shared path]   (default: ./.e2e)
#
# Needs Docker. Leaves nothing running when it exits.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mkdir -p "${1:-$here/.e2e}" && cd "${1:-$here/.e2e}" && pwd)"
agent=e2edev
pass=0
ok() { echo "  ✓ $*"; pass=$((pass + 1)); }
die() { echo "  ✗ $*" >&2; exit 1; }
# check <message> <command...>: pass or stop the run.
check() { local msg=$1; shift; if "$@"; then ok "$msg"; else die "$msg"; fi; }
label() { docker inspect -f "{{ index .Config.Labels \"$1\" }}" "hermes-$agent"; }

cleanup() {
  docker rm -f "hermes-$agent" agents-e2e-runner >/dev/null 2>&1 || true
  docker network rm "agent-$agent" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup
rm -rf "$work" && mkdir -p "$work/root/secrets" "$work/src"

echo "· building a test repo"
rsync -a --exclude .git --exclude .e2e --exclude .rendered --exclude agents --exclude project.yaml "$here/" "$work/src/"
cat >"$work/src/project.yaml" <<'EOF'
project: e2e
timezone: UTC
owner: {name: Test, mention: "<@U0OWNER>"}
github: {org: example-org}
model: {provider: openai-codex, default: gpt-6.1-sol, contextLength: 272000}
deploy: {mode: aws-docker, secrets: {backend: file}}
EOF
mkdir -p "$work/src/agents/$agent"
cat >"$work/src/agents/$agent/agent.yaml" <<'EOF'
role: developer
access:
  platforms:
    slack: {enabled: true, homeChannel: C0HOME}
secrets: [SLACK_BOT_TOKEN, SLACK_APP_TOKEN]
env: {SENTRY_ORG: example}
resources: {memory: 1g, cpus: "1.0"}
tasks:
  - preset: triage
  - preset: daily-audit
EOF
printf 'SLACK_BOT_TOKEN=xoxb-fake\nSLACK_APP_TOKEN=xapp-fake\nGH_PAT=fake\nSENTRY_AUTH_TOKEN=fake\n' >"$work/root/secrets/$agent.env"
git -C "$work/src" init -q -b main && git -C "$work/src" add -A && git -C "$work/src" -c user.name=t -c user.email=t@t commit -qm init
git clone -q --bare "$work/src" "$work/origin.git"

cat >"$work/host.env" <<EOF
REPO_URL=$work/origin.git
REPO_BRANCH=main
SECRETS_BACKEND=file
EOF

docker run -d --name agents-e2e-runner \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$work:$work" \
  -e AGENTS_ROOT="$work/root" -e AGENTS_HOST_ENV="$work/host.env" -e AGENTS_LOG="$work/sync.log" \
  --entrypoint sleep docker:27-cli infinity >/dev/null
docker exec agents-e2e-runner apk add -q --no-cache bash git python3 py3-yaml jq rsync util-linux coreutils >/dev/null
docker exec agents-e2e-runner git config --global --add safe.directory '*'
sync() { docker exec agents-e2e-runner bash "$work/root/repo/runtime/host/agents-sync"; }
# The data dir belongs to the container's hermes user, so read it as root through the runner.
host() { docker exec agents-e2e-runner "$@"; }
# First run: agents-sync clones the repo itself, so bootstrap it from the source copy.
docker exec agents-e2e-runner git clone -q --branch main "$work/origin.git" "$work/root/repo"

echo "· flow 1: first deploy"
sync || die "agents-sync failed: $(tail -5 "$work/sync.log")"
check "container hermes-$agent is running" [ "$(docker inspect -f '{{.State.Running}}' "hermes-$agent")" = true ]
check "2 tasks seeded into cron/jobs.json" [ "$(host jq '.jobs | length' "$work/root/data/$agent/cron/jobs.json")" = 2 ]
check "secrets written to the agent's .env" host grep -q '^SLACK_BOT_TOKEN=xoxb-fake$' "$work/root/data/$agent/.env"
check "config.yaml is mounted read-only" grep -q '/opt/data/config.yaml=false' <(docker inspect -f '{{range .Mounts}}{{.Destination}}={{.RW}} {{end}}' "hermes-$agent")
check "shared skills copied into the data dir" host test -x "$work/root/data/$agent/skills/shared/dev-workspace/dev-workspace"
first_hash=$(label agents.hash)
echo "  … waiting 60s for the gateway to start"
sleep 60
check "gateway did not crash-loop" [ "$(docker inspect -f '{{.RestartCount}}' "hermes-$agent")" = 0 ]
check "Hermes accepts the rendered config version" host bash -c "! grep -q 'config migration skipped' '$work/root/data/$agent/logs/agent.log'"
check "daily-audit health checks are silent on a healthy agent" [ -z "$(docker exec -u hermes "hermes-$agent" bash /opt/data/scripts/daily_audit.sh)" ]
check "the dev-workspace wrapper refuses a path outside its root" bash -c "! docker exec -u hermes hermes-$agent /opt/data/skills/shared/dev-workspace/dev-workspace push /opt/data 2>/dev/null"
check "gateway loaded the declared plugins" host bash -c "grep -q slack-replay-guard '$work/root/data/$agent/logs/'*.log"
check "no allow-list: members-only plugin loaded" host bash -c "grep -q slack-members-only '$work/root/data/$agent/logs/'*.log"

echo "· flow 2: an unchanged repo does not redeploy"
started=$(docker inspect -f '{{.State.StartedAt}}' "hermes-$agent")
sync
check "container left running as it was" [ "$(docker inspect -f '{{.State.StartedAt}}' "hermes-$agent")" = "$started" ]

echo "· flow 3: a task change redeploys and reseeds"
printf '  - {name: weekly-note, schedule: "0 9 * * 1", prompt: "Say hello."}\n' >>"$work/src/agents/$agent/agent.yaml"
git -C "$work/src" -c user.name=t -c user.email=t@t commit -qam 'add a task' && git -C "$work/src" push -q "$work/origin.git" main
sync
check "new hash deployed" [ "$(label agents.hash)" != "$first_hash" ]
check "3 tasks after reseed" [ "$(host jq '.jobs | length' "$work/root/data/$agent/cron/jobs.json")" = 3 ]

echo "· flow 4: a broken agent keeps the last good deploy"
hash=$(label agents.hash)
sed -i.bak 's/^env: {SENTRY_ORG: example}/env: {SENTRY_ORG: example, SLACK_ALLOW_ALL_USERS: "true"}/' "$work/src/agents/$agent/agent.yaml" && rm "$work/src/agents/$agent/agent.yaml.bak"
git -C "$work/src" -c user.name=t -c user.email=t@t commit -qam 'break it' && git -C "$work/src" push -q "$work/origin.git" main
if sync; then die "sync should fail on a render error"; fi
check "render error logged" grep -q 'opens access' "$work/sync.log"
check "running agent untouched" [ "$(label agents.hash)" = "$hash" ]

echo "· flow 5: removing the agent stops it and keeps its data"
git -C "$work/src" rm -rq "agents/$agent" && git -C "$work/src" -c user.name=t -c user.email=t@t commit -qm 'remove' && git -C "$work/src" push -q "$work/origin.git" main
sync
docker inspect "hermes-$agent" >/dev/null 2>&1 && die "container still exists"
ok "container removed"
check "data dir kept" host test -f "$work/root/data/$agent/cron/jobs.json"

echo "$pass checks passed"
