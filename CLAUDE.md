# CLAUDE.md

Guidance for Claude Code in a repo made from the agent template. Follow these
rules for every change.

## What this repo is

The declarative source of truth for a small fleet of Hermes agents. One VM runs
every agent as a Docker container. `runtime/host/agents-sync` pulls this repo
every 5 minutes, renders each agent and redeploys the ones that changed.
Pushing to the deploy branch is the deployment.

To set up or add agents, run `/astack:start` from the
[agent-stack](https://github.com/Cavalry-Collective/agent-stack) plugin.

## Commands

```bash
tools/py runtime/render.py --check          # validate every agent
tools/py runtime/render.py dev              # render one agent into .rendered/dev/
tools/py -m unittest discover -s tests      # renderer rules
tests/host_e2e.sh                           # deploy flow against local Docker (~2 min)
tools/py setup/apply.py secrets             # every secret and the command to set it
terraform -chdir=deploy/<mode> validate
```

On the host (AWS: `aws ssm start-session --target <id>`; GCP: `gcloud compute ssh … --tunnel-through-iap`):

```bash
sudo agents-sync                         # sync now instead of waiting
sudo agents-sync --force <agent>         # redeploy one agent
sudo tail -f /var/log/agents-sync.log
sudo hx <agent> cron list                # Hermes CLI as the hermes user
sudo tail -f /opt/agents/data/<agent>/logs/agent.log
```

## Operating rules

- **Edit the YAML, never the rendered output.** `config.yaml`, `SOUL.md` and
  `jobs.json` are generated. On the host they are read-only or overwritten.
- **Never edit the host checkout** (`/opt/agents/repo`). Each sync resets it to
  the remote branch.
- **Never commit secrets.** Secrets live in SSM Parameter Store or Secret
  Manager. Never echo a secret value, and never ask a person to paste one in chat.
- **Infrastructure is Terraform.** Never create, change or delete cloud
  resources with the CLI. Ask before every `terraform apply`.
- **Least privilege.** A new agent starts read-only. Give `scoped-write` only
  with each write named in `scope.writes`. Each built-in role writes its own
  `scope.guardrails`; an agent with no role gets `soul/guardrails.md`. An
  agent's own `scope.guardrails` replaces either, so review every edit to it.
- **Run `tools/py runtime/render.py --check` before every push.** A render
  error blocks deployment of every agent until it is fixed.
- **Read the Hermes docs first.** Check https://hermes-agent.nousresearch.com/docs/
  before adding a config key. The docs lag the release: `--help` in the container
  and the source under `/opt/hermes` win. `runtime/render.py` lists only keys the
  reference fleets run on v0.22.5.
- **Upgrade Hermes deliberately.** Bump the base in `runtime/image/Dockerfile`
  and `_config_version` in `runtime/render.py` together, run `tests/host_e2e.sh`,
  then re-check every plugin in `plugins/` against the new adapter code.

## Agent definition rules

- Without `allowedUsers`, Slack answers full members of its own workspace only:
  the `slack-members-only` plugin refuses guests, people from other
  organisations, and anyone it cannot check. Telegram answers its home group
  only and refuses direct messages. With `allowedUsers`, only those people.
- Admin slash commands need `adminUsers`. With none, nobody can run them.
- Agents hand each other work only through `slack.peers` (bot user ids). For a peer the
  renderer sets `allow_bots: mentions`, lets that id past the allow-list or the
  members-only plugin, and sets `gateway.bot_loop_guard.bot_replies_expect_reply` so the
  peer's reply reaches the agent. Every other bot stays out. Telegram bots cannot see
  each other's messages, so there is no peer setting for Telegram.
- Slack apps: create each from `setup/slack-app-manifest.yaml` (Socket Mode, the bot scopes
  from the Hermes Slack guide, `message.*` events, interactivity). Leave out `app_mention`: in a shared channel it delivers the same
  message twice and the agent answers twice.
- Name workspace credentials so Hermes does not scrub them: `GH_PAT`, not
  `GITHUB_TOKEN` or `GH_TOKEN`. The renderer refuses the scrubbed names.
- Put every authenticated call in a wrapper script and reference only the
  wrapper in `SKILL.md`. The cron threat scanner blocks a whole task when a
  `SKILL.md` contains `curl -H "Authorization: …"`.
- A task prompt must be self-contained. Memory does not reach a scheduled run,
  and neither does a skill that is not attached to it. `render.py` attaches all
  of the agent's skills to every task that runs the agent.
- Schedules are in the project's timezone (`project.yaml`; render.py sets it as
  `timezone` in each config.yaml, which Hermes reads cron in). Stagger them: the
  scheduler is single-threaded, and two tasks on the same minute means one
  silently skips. Avoid hour 00.
- A `script` task's empty output skips the model call; a `noAgent` task's empty
  output posts nothing. Use both to keep quiet tasks free and silent.
- Keep `SOUL.md` under 30,000 characters. Longer files lose their middle, where
  the limits sit. The renderer refuses longer files.
- `approvalAllowlist` entries match approval-pattern descriptions, not command
  names. One category label auto-approves a whole class of commands. Leave it
  empty unless you have tested the entry.

## Known Hermes problems (v0.22.x)

- **The prompt scanner can block the whole `SOUL.md`.** One phrase that looks
  like an attack ("you are now …", "heartbeat to …", "you must register …")
  replaces the entire file. The `daily-audit` task's health checks report it.
- **A provider 429 can park a task for days** without a message. The
  `daily-audit` task's health checks report parked and failing tasks.
- **Slack reconnect zombie.** After an in-process reconnect an old task can
  retry forever and starve the scheduler. The image pins `slack-sdk` 3.44.1, and
  `runtime/host/watchdog` restarts a stuck agent.
- **Manual `cron run` uses up the next scheduled slot** of that task.
- **`docker exec` as root leaves root-owned files** that lock the gateway out.
  Always use `hx`, which runs as the `hermes` user.
- **Never copy `auth.json` between hosts.** Refresh tokens rotate on use; two
  copies invalidate each other.

## Key files

- `runtime/render.py`: the only place agent YAML becomes Hermes config. Base
  config is `BASE_CONFIG`.
- `runtime/host/agents-sync`: the deploy loop. Container flags live in `deploy()`.
- `presets/roles/*.yaml`, `presets/tasks/*.yaml`: starting points. Lists in a
  role (limits, writes, skills, plugins, secrets) are a floor that an agent adds
  to. An agent's `mission` and `scope.playbooks` replace the role's, so the
  setup form's Instructions panel can edit them.
- `presets/integrations/*.yaml`: services an agent can call. `render.py` adds the
  token to the agent's secrets, refuses a missing required setting, lists each
  service under "Tools and skills available" in SOUL.md, and writes its `request:`
  block into `services.json` for the `service-api` wrapper. The agent calls a
  service only through that wrapper, which reads the token from `.env` itself:
  Hermes strips undeclared credentials from the terminal, and a `curl` with an
  `Authorization` header in an attached skill blocks the cron job.
  The `detect` block is what the setup scan looks for.
- `soul/*.md`: the generic agent. `mission.md` and `how-you-work.md` are the
  Custom role's starting text in the setup form; their `<…>` parts must be
  replaced. `guardrails.md` and `comms.md` apply to any agent whose role does not
  write its own. An agent's `scope.hardLimits` fill "Role-specific
  restrictions"; with none, `render.py` drops that section.
- `deploy/<mode>/`: Terraform for the host.
