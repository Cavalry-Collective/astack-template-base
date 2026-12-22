---
name: issue-ledger
description: The issue ledger CLI. Use it in every watch or survey run to check whether a finding is already tracked, and to add, bump or resolve rows. Never read or edit the ledger files directly.
version: 1.0.0
metadata:
  hermes:
    tags: [issue-ledger, dedup, watch]
    category: shared
    requires_toolsets: [terminal]
---
# Issue ledger

One store, `/opt/data/docs/issue-ledger.json`, owned by this CLI:

```bash
ledger() { /opt/data/skills/shared/issue-ledger/ledger "$@"; }
```

`docs/issue-ledger.md` is a rendered copy for humans. Do not read it, and never
edit either file by hand: the CLI enforces unique ids, immutable summaries and
locking, and a hand edit is lost on the next write.

## Read (cheap, targeted)

| Need | Command |
|---|---|
| Is this finding already tracked? | `ledger find "<service or keyword>"` (searches open and resolved) |
| What is open for my environment? | `ledger open --env <env>` (environments come from `LEDGER_ENVS`) |
| Severe rows only | `ledger open --sev severe` |
| Rows with one prefix | `ledger open --prefix sentry-` |
| Everything about one row | `ledger get <id>` (JSON: notes, meta, routed dates, seen_count) |
| Counts | `ledger stats` |

Do not dump the whole ledger from a watch run. Look up each candidate finding with `find`.

## Write (only what this run observed)

| Situation | Command |
|---|---|
| New finding you are reporting | `ledger add --id <id> --sev severe\|minor --env <env> --service "<Name>" --summary "<condition>" --evidence <url>` |
| Tracked condition seen again | `ledger bump <id>` (add `--note "<delta>"` if it changed, `--sev severe` if it now affects users, `--meta k=v` for numbers the next run must compare) |
| Condition clearly gone | `ledger resolve <id> --note "<why>"` |
| You handed it to an owner | `ledger route <id>` |
| Same condition returns after resolve | `ledger add` with the same id: it reopens the row and keeps its history |

Rules the CLI enforces:
- `add` on an open id is refused (exit 2) and tells you to `bump`. Reuse ids; do not invent a second id for the same condition.
- The summary is the condition, not this run's numbers, and at most 200 characters. It never changes on `bump`; put changes in `--note` or `--meta`.
- `severe` means user-facing production functionality is impaired right now. Everything else is `minor`.
- Ids are stable and kebab-case. A scanner or Sentry id is passed exactly as the source gives it. Prefix by source where it helps: `sentry-<issue id>`, `staging-…`.

## Housekeeping (never from an agent run)

The `daily-audit` task runs `ledger expire` daily, before the agent writes its summary: minor rows unseen for
14 days are resolved, and resolved rows older than 30 days move to
`issue-ledger-archive.jsonl`. `ledger recap` and `ledger trailer` print a weekly
recap and a daily trailer line ready to paste.
