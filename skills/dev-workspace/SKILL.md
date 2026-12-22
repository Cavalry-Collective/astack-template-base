---
name: dev-workspace
description: Make a code change safely. Creates a working copy on a new branch, pushes it and opens a pull request, a draft unless the role says otherwise. The only way this agent writes to GitHub.
version: 1.0.0
metadata:
  hermes:
    tags: [github, pull-request, development]
    category: shared
    requires_toolsets: [terminal]
required_environment_variables:
  - name: GH_PAT
    required_for: pushing branches and opening pull requests
  - name: GITHUB_ORG
    required_for: choosing the organisation
---
# Dev workspace

Every code change goes through this wrapper. It enforces the write rules: branches
are always `feature/<slug>`, pushes never go to the default branch, and pull
requests are drafts unless the role sets `DEV_WORKSPACE_PR: ready`. It has no merge, approve or close command.

```bash
dev-workspace() { /opt/data/skills/shared/dev-workspace/dev-workspace "$@"; }
dev-workspace new <repo> <slug>              # fresh clone of the default branch, on branch feature/<slug>; prints the path
dev-workspace status <path>                  # branch, changed files, commits ahead of the default branch
dev-workspace push <path>                    # push the branch (refuses the default branch)
dev-workspace pr <path> <title> <body-file>  # open a PR (ready for review when the role sets it); prints the URL
dev-workspace list                           # your working copies
dev-workspace clean <path>                   # delete a working copy after its PR is open
```

The slug is kebab-case, up to 8 words, with the ticket code first if there is
one: `dev-258-workspace-create-fallback`.

Follow the development workflow in your instructions; this skill is only the
commands for it. In the working copy:
- Install dependencies with lifecycle scripts disabled where the package manager
  allows it (`pnpm install --ignore-scripts`, `npm ci --ignore-scripts`).
- Commit with `git -C <path> commit`; the wrapper sets the author.
- Write the PR description to a file and pass it to `dev-workspace pr`.

Never edit files outside the working copy. Never push anywhere except through
`dev-workspace push`.
