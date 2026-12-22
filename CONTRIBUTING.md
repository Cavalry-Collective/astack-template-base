# Contributing

This repository is a template that teams use to run autonomous agents. Changes made here affect every repository created from it thereafter, and those agents operate unattended with real credentials. Treat changes to the wording of a role, task, guardrail or [`CLAUDE.md`](CLAUDE.md) as seriously as changes to code.

## Before you open a PR

- Read [`CLAUDE.md`](CLAUDE.md). Its operating and agent definition rules apply to this repository as well.
- Work on a short-lived branch off `main` and open a PR. All changes to `main` require a PR.
- Keep roles, tasks and `soul/` generic. Do not include real company names, product names, personal names or chat IDs. Use placeholders such as `acme`, `@sam` and `example.com`.
- Never commit a secret, a real chat ID or an internal hostname, even in a test.
- Verify any new Hermes configuration key against the Hermes documentation and the source code in the pinned image.

## Testing a change

Extend the tests covering the user flow you changed. CI runs on every PR and performs the same checks you can run locally:

```bash
tools/py -m unittest discover -s tests            # renderer and setup rules
tests/host_e2e.sh                                 # deploy, change, break and remove an agent with real Docker
for d in deploy/*/; do terraform -chdir="$d" validate; done
```

The setup form and its skill live in [agent-stack](https://github.com/Cavalry-Collective/agent-stack). For a change to `setup/apply.py`, `presets/` or `soul/`, run `/astack:start` against a scratch repository created from your branch and complete the entire form. A role or task that has only been reviewed, but never exercised, remains untested.

If the shape of the setup answers changes, raise `SCHEMA` in `setup/apply.py` and release the matching form in agent-stack.

## Passing the security gates

CI also runs the scans listed in [SECURITY.md](SECURITY.md). All scans must pass before a PR can be merged. Two of these can be run locally before you push:

```bash
gitleaks git --no-banner --redact --verbose          # every commit, not the working tree
uvx zizmor@1.29.0 .github/workflows/                 # only if you touched a workflow
```

CodeQL reports findings directly in the pull request. Review each finding before dismissing it as a false positive. `setup/apply.py` reads files from disk and runs `gh`, making it a potential source of genuine vulnerabilities.

When adding a workflow step that uses an action, pin it by commit SHA and include the version in a trailing comment, following the convention used by existing steps. Copy the SHA from the release you intend to use:

```bash
gh api repos/<owner>/<action>/commits/<tag> --jq .sha
```

## Cutting a release

There is no separate release process. Merging to `main` constitutes a release because teams create their repositories directly from `main`.

Version changes therefore accompany the changes themselves. Any pull request that modifies what a repository created from this template runs (`runtime/`, `presets/`, `soul/`, `plugins/`, `skills/`, `setup/`, `deploy/`, `scripts/`, `tools/` or `CLAUDE.md`) must add a new entry at the top of [`CHANGELOG.md`](CHANGELOG.md), headed `## X.Y.Z — YYYY-MM-DD`. The entry is published verbatim as the release notes, so write it for teams running agents rather than for reviewers. CI fails the PR if the entry is missing.

Follow semantic versioning: MAJOR for changes that break an existing `agent.yaml`, `project.yaml` or host; MINOR for new behaviour; PATCH for fixes.

Once the PR is merged, `.github/workflows/release.yml` tags `main` as `vX.Y.Z` and publishes a GitHub release using your changelog entry as the release notes. Do not create tags or releases manually. A merge that introduces no new version does not publish a release, as intended for documentation or CI-only changes.

## Reporting problems

- For bugs or unclear rules, open an issue.
- For anything you would prefer not to discuss publicly, email **adam@cavalry.sg**.
- For security concerns, follow [SECURITY.md](SECURITY.md) instead.
