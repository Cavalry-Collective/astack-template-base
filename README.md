<img src="docs/brand/vstack-lockup-tile-1120.png" alt="Visual Stack" width="420">

# astack-template-base

[![CI](https://github.com/Cavalry-Collective/astack-template-base/actions/workflows/ci.yml/badge.svg)](https://github.com/Cavalry-Collective/astack-template-base/actions/workflows/ci.yml)
[![Security](https://github.com/Cavalry-Collective/astack-template-base/actions/workflows/security.yml/badge.svg)](https://github.com/Cavalry-Collective/astack-template-base/actions/workflows/security.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Cavalry-Collective/astack-template-base/badge)](https://scorecard.dev/viewer/?uri=github.com/Cavalry-Collective/astack-template-base)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

The starting repository for a team of [Hermes](https://hermes-agent.nousresearch.com/docs/) agents. It is part of [Agent Stack](https://github.com/Cavalry-Collective/agent-stack).

Each agent is defined in a YAML file. Push a change and the host redeploys within five minutes. All agents run on a single small AWS or GCP VM.

## Getting started

Install [Agent Stack](https://github.com/Cavalry-Collective/agent-stack) and run `/astack:start`. It creates your repository from this template and opens the setup form.

Without the plugin, click **Use this template**, write `project.yaml` and `agents/<name>/agent.yaml` yourself, and run `tools/py runtime/render.py --check`.

## Learn more

- [`CLAUDE.md`](CLAUDE.md): Operating rules and known Hermes issues.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): How to test and propose changes.
- [`SECURITY.md`](SECURITY.md): How to report security issues privately.

## License

[MIT](LICENSE).
