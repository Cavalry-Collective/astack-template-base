# Changelog

Changes in each release of the agent template, listed newest first. Versions follow [semantic versioning](https://semver.org). Full release notes are available on the [releases page](https://github.com/Cavalry-Collective/astack-template-base/releases).

See the release checklist in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## 0.1.1 — 2026-12-23

**Changed**

- Update the Google Cloud Terraform provider requirement to `~> 8.12`. For an
  existing GCP deployment, run `terraform init -upgrade` and review the plan
  before applying.

## 0.1.0 — 2026-12-23

The first public release.

**Added**

- **`setup/apply.py`.** Turns the answers from the setup form (`/astack:start` in [Agent Stack](https://github.com/Cavalry-Collective/agent-stack)) into `project.yaml`, `agents/<name>/agent.yaml` and the Terraform variables, and lists every secret with the command to set it. Answers carry a `schema` number, and `apply.py` refuses a shape it does not know.
- **Roles.** Developer, Product Assistant, SRE and Custom roles, each with its own mission, playbooks, guardrails and style.
- **Tasks.** Triage monitors the sources you specify and reports each new or worsening item once. Daily audit checks the agent's health and reports its activities and outstanding items. Scheduled tasks run in the project's timezone.
- **Integrations.** Agents access external services through the `service-api` wrapper, which keeps tokens out of the terminal and enforces read-only access for services configured as such.
- **Chat.** Slack (Socket Mode, members-only access by default and a ready-to-use app manifest) and Telegram (home group only), with administrative commands restricted to designated users and hand-offs between agents through `slack.peers`.
- **Host.** A single VM runs each agent in its own Docker container. `agents-sync` pulls changes from the repository every five minutes and redeploys affected components. Terraform supports AWS and GCP, with Spot instances by default and access to the instance metadata service blocked from agent containers.
