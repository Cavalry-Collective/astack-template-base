# Security policy

## Reporting a vulnerability

Email **adam@cavalry.sg**. Do not open a public issue to report a security vulnerability.

Include the affected file, the potential impact of the vulnerability and steps to reproduce it, if available. Expect an acknowledgement within five working days.

## Why this matters here

Teams create their agent repositories from this template. The agents it defines operate unattended, have access to chat, source code and cloud credentials, and act on the information they receive. Treat `main` as a distribution point, not merely a document store.

In scope:

- A chat message, issue, web page or file that causes an agent to act outside its `scope` or guardrails.
- A secret that can be exposed through logs, chat replies, the model or rendered files.
- Host, Terraform or container configurations that grant more access than documented.
- A shell command or wrapper that mishandles untrusted input, such as a branch name, URL or path.
- A workflow change that expands permissions or allows untrusted input to reach a privileged step.

Out of scope: vulnerabilities in Hermes itself (report these to [Nous Research](https://github.com/NousResearch/hermes-agent)) and vulnerabilities in repositories created from this template, unless they originate from a rule or default defined here.

## What runs on every change

`.github/workflows/security.yml` runs the following scans on every pull request, on every push to `main` and on a weekly schedule. The `Security gates` job fails unless all three scans report success. Skipped or cancelled scans block merges in the same way as failed scans.

| Scan            | Tool                                 | What it enforces                                                                                                                                                                                             |
| --------------- | ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Static analysis | CodeQL, `security-and-quality` suite | Detects injection vulnerabilities, path traversal and unsafe DOM construction in the renderer, `setup/apply.py` and the skill wrappers. Findings appear in the repository's Security tab.      |
| Secret scan     | Gitleaks                             | Checks that no credentials are present in any commit. It scans the full commit history rather than just the working tree because any credential that has ever been committed must be considered compromised. |
| Workflow audit  | zizmor                               | Audits the workflows themselves, including token permissions, credential persistence and untrusted input reaching a `run` block.                                                                             |

**OpenSSF Scorecard** runs through `.github/workflows/scorecard.yml` weekly and on `main`. It evaluates the repository's security practices rather than its code, including branch protection, pinned actions and token permissions. It also publishes the score displayed by the README badge.

Two rules keep these security gates effective:

- Fix findings rather than suppressing them. If a suppression is necessary, include a comment explaining why the finding cannot be fixed, next to the affected line.
- Pin actions by commit SHA and include the version in a trailing comment. Tags can be moved, potentially allowing unreviewed code to run. Dependabot proposes version updates weekly.

## Supported versions

Only `main` is supported. There are no maintained release branches.
