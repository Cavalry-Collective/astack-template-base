# What the template takes from the reference fleets

Two fleets run Hermes agents in production today. This file records what the
template takes from each, what it changes, and what it leaves out.

| | `cavalry-agents` | `archus-agents` |
|---|---|---|
| Host | GCE e2 Spot VM, k3s | One GCE VM per agent (e2-small, e2-micro) |
| Deploy | Flux reconciles a Helm chart per agent | `sync.sh` rsyncs repo ↔ live dir every 5 minutes, both ways |
| Agent definition | Declarative `values:` → rendered config, SOUL, cron | Hand-edited live files, created by `hermes setup` |
| Secrets | Secret Manager, fetched by an init container | `.env` on the VM |
| Self-edits | Config read-only; memory writable | Agent edits sync back into git |
| Agents | `ava` (assistant, inbox) | SRE (watch, security, cost), PA (Jira, Telegram) |

## Taken and generalised

| From | What | Where in the template |
|---|---|---|
| cavalry | Agent as declarative tenets: scope, access, memory, tasks | `agents/<name>/agent.yaml`, `runtime/render.py` |
| cavalry | Fail-closed chat access; refuse an ungated agent | `render.py` platform checks |
| cavalry | Shared SOUL partials: limits, untrusted content, approvals, style | `soul/` |
| cavalry | Read-only `config.yaml` and `SOUL.md`; `jobs.json` seeded onto the data dir | `agents-sync` `deploy()` |
| cavalry | Spot host that stops on preemption and comes back by itself | `deploy/*/` (AWS: persistent Spot; GCP: scheduler + workflow) |
| cavalry | No inbound ports, keyless access (IAP) | AWS: SSM Session Manager; GCP: IAP |
| cavalry | Container hardening: dropped capabilities, no privilege escalation, per-agent isolation | `docker run` flags, one network per agent |
| archus | Slack hardening: strict mention, admin lists for slash commands, no `app_mention` | `render.py`, `CLAUDE.md` |
| archus | Issue ledger CLI for de-duplicated reporting | `skills/issue-ledger` |
| archus | Sentry wrapper with status checks and retry | `skills/sentry-query` |
| archus | Credential-safe clone wrapper | `skills/repo-checkout` |
| archus | `env-fallback.sh` for the parallel `skill_view` credential bug | `scripts/env-fallback.sh` |
| archus | No-model health tasks: SOUL scanner check, cron health check | `scripts/`, `presets/tasks/` |
| archus | Gateway plugins for three upstream bugs | `plugins/` |
| archus | Slack watchdog for the reconnect zombie | `runtime/host/watchdog` |
| archus | Image with pinned Slack SDK and the agent-sessions patch | `runtime/image/Dockerfile` |
| archus | Gotchas: scanner, truncation, scheduler, root-owned files, `auth.json` | `CLAUDE.md` |

## Changed

- **Docker on one VM instead of k3s and Flux.** The same isolation per agent with
  less memory and fewer moving parts. A t4g.small runs two agents; k3s alone needs
  most of 1 GiB. A pull loop replaces Flux.
- **One-way sync instead of two-way.** Git is the source; the host never writes
  back. Agent memory and agent-created skills stay on the data disk, backed up by
  daily snapshots, and the cron health check lists every skill an agent changed.
- **A new `developer` role and `dev-workspace` skill.** Neither fleet had an
  agent that writes code. Its only write path is a wrapper that enforces
  `feature/*` branches and pull requests ready for review.
- **Secrets per backend.** AWS uses SSM Parameter Store SecureString (free tier)
  instead of Secrets Manager.

## Left out, and why

- **Hindsight memory.** Both fleets removed it on 2026-09-08: it cost more than it
  returned. Built-in file memory only.
- **k3s, Flux and the Helm chart.** Add them back from `cavalry-agents` when a
  fleet outgrows one VM or needs per-pod cloud identity.
- **Project-specific skills and scripts.** Security board, cost watch, Jira, Notion,
  inbox, kanban, WhatsApp listener. They depend on one organisation's systems.
- **The two-way `sync.sh`.** Its lockstep `.gitignore` and rsync excludes caused
  leaks and clobbered runtime files.

## Known limits

- All agents on a host share the host's cloud identity for secret reads. The
  host fetches secrets; containers cannot reach the instance credentials, but a
  host compromise exposes every agent's secrets.
- Egress is limited to ports 80 and 443, not to named domains. A domain
  allow-list needs a forward proxy.
- The `dev-workspace` wrapper is a guide rail. The real limit on GitHub writes is
  the token's scope and branch protection on each default branch.
