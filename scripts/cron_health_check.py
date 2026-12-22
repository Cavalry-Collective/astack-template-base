#!/usr/bin/env python3
"""Deterministic guard: are the scheduled jobs actually running?

Run as a ``--no-agent`` cron. Prints nothing when healthy. Reports, in one message:

  1. Jobs parked by a provider quota hold (``quota_hold_until`` in the future). This is the only detector for that state; Hermes has no alert for it.
  2. Jobs whose last run failed / was blocked, or whose failure_streak > 0.
  3. ``hermes cron doctor`` findings (exit 1 = actionable: failed delivery, next_run_at
     in the past, missing script, ...).
  4. Cron tool calls BLOCKED by ``approvals.cron_mode: deny`` in the last 24h, per job.
     Each one is a wasted model turn and an instruction the prompt should not contain.
  5. Skills the agent created or changed in the last 24h, from Hermes' own skill ledger
     (``skills/.curator_ledger.jsonl``: one row per ``skill_manage`` write with actor, action,
     skill, files) plus ``.usage.json`` ``created_at``. Skill writes auto-approve
     (``skills.write_approval: false``); this is the review trail.
  6. Agent writes waiting for human approval, if ``skills.write_approval`` or
     ``memory.write_approval`` is ever turned on (``<data-dir>/pending/{skills,memory}``).

Nothing here depends on the model. Reads /opt/data/cron/jobs.json and agent.log,
and shells out to the hermes CLI for ``cron doctor`` only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA = Path(os.environ.get("HERMES_HOME", "/opt/data"))
JOBS = DATA / "cron" / "jobs.json"
LOGS = DATA / "logs"
HERMES = "/opt/hermes/.venv/bin/hermes"
# Who to tag when a job is parked or waiting for approval, e.g. "<@U012345>". Set by the renderer.
OWNER = os.environ.get("AGENT_OWNER_MENTION", "")
BLOCKED_RE = re.compile(r"\[(cron_[A-Za-z0-9_-]+?)_\d{8}_\d{6}\].*BLOCKED: Command flagged as dangerous \(([^)]*)\)")
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def load_jobs() -> list[dict]:
    try:
        d = json.loads(JOBS.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ cron-health-check: cannot read {JOBS}: {e}")
        return []
    return d if isinstance(d, list) else d.get("jobs", [])


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def sgt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def check_jobs(jobs: list[dict], now: datetime) -> tuple[list[str], list[str]]:
    holds, failures = [], []
    for j in jobs:
        if not j.get("enabled", True):
            continue
        name = j.get("name", j.get("id"))
        hold = parse_iso(j.get("quota_hold_until"))
        if hold and hold > now:
            failures_note = (j.get("last_error") or "").strip()
            holds.append(f"• `{name}` parked until {sgt(hold)} — {failures_note[:160] or 'provider quota hold'}")
            continue
        status = j.get("last_status")
        streak = int(j.get("failure_streak") or 0)
        if status in ("error", "failed", "blocked_config") or streak > 0:
            err = (j.get("last_error") or "").strip().splitlines()
            failures.append(f"• `{name}` last_status={status} streak={streak}" + (f" — {err[0][:160]}" if err else ""))
    return holds, failures


def run_doctor() -> tuple[int, str]:
    if not Path(HERMES).exists():
        return 0, ""
    try:
        p = subprocess.run([HERMES, "cron", "doctor"], capture_output=True, text=True, timeout=120)
    except Exception as e:  # noqa: BLE001
        return 1, f"cron doctor did not run: {e}"
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode, out.strip()


def blocked_last_24h(now: datetime) -> Counter:
    since = now - timedelta(hours=24)
    hits: Counter = Counter()
    for path in sorted(LOGS.glob("agent.log*"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "BLOCKED: Command flagged as dangerous" not in line:
                        continue
                    m = TS_RE.match(line)
                    if m:
                        try:
                            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                            if ts < since:
                                continue
                        except ValueError:
                            pass
                    b = BLOCKED_RE.search(line)
                    if b:
                        hits[(b.group(1), b.group(2))] += 1
        except OSError:
            continue
    return hits


def pending_approvals() -> list[str]:
    """One line per staged write under pending/{skills,memory}; empty when nothing waits."""
    out = []
    for subsystem in ("skills", "memory"):
        d = DATA / "pending" / subsystem
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime):
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                j = {}
            summary = str(j.get("summary") or (j.get("payload") or {}).get("name") or f.stem)[:120]
            origin = str(j.get("origin") or "")
            when = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)
            age_h = int((datetime.now(timezone.utc) - when).total_seconds() // 3600)
            out.append(f"• {subsystem} `{f.stem}` — {summary}" + (f" (from {origin})" if origin else "") + f", waiting {age_h}h")
    return out


def skills_changed_last_24h(now: datetime) -> list[str]:
    """Agent skill writes in the last 24h, one line per skill, from the curator ledger and .usage.json."""
    since = now - timedelta(hours=24)
    by_skill: dict = {}
    ledger = DATA / "skills" / ".curator_ledger.jsonl"
    if ledger.exists():
        try:
            for line in ledger.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    r = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if r.get("actor") != "agent":
                    continue
                ts = parse_iso(r.get("ts"))
                if not ts or ts < since:
                    continue
                e = by_skill.setdefault(r.get("skill") or "?", {"actions": Counter(), "files": set(), "sessions": set(), "new": False})
                e["actions"][r.get("action") or "?"] += 1
                for f in (r.get("after") or []) + (r.get("before") or []):
                    path = str((f or {}).get("path") or "")
                    if path:
                        e["files"].add(path.split("/skills/", 1)[-1])
                sid = str(((r.get("evidence") or {}).get("session_id")) or "")
                if sid:
                    e["sessions"].add(sid)
        except OSError:
            pass
    usage = DATA / "skills" / ".usage.json"
    if usage.exists():
        try:
            for name, u in json.loads(usage.read_text(encoding="utf-8")).items():
                created = parse_iso((u or {}).get("created_at"))
                if created and created >= since and (u or {}).get("created_by"):
                    by_skill.setdefault(name.split("/")[-1], {"actions": Counter(), "files": set(), "sessions": set(), "new": False})["new"] = True
        except Exception:  # noqa: BLE001
            pass
    out = []
    for skill, e in sorted(by_skill.items()):
        acts = ", ".join(f"{k} ×{v}" for k, v in e["actions"].most_common()) or "created"
        files = sorted(e["files"])
        shown = ", ".join(f"`{f}`" for f in files[:4]) + (f" +{len(files) - 4} more" if len(files) > 4 else "")
        out.append(f"• {'🆕 ' if e['new'] else ''}`{skill}` — {acts}" + (f": {shown}" if shown else "") + (f" (sessions: {len(e['sessions'])})" if e["sessions"] else ""))
    return out


def job_names_by_id(jobs: list[dict]) -> dict:
    return {f"cron_{j.get('id')}": j.get("name", j.get("id")) for j in jobs}


def main() -> int:
    now = datetime.now(timezone.utc)
    jobs = load_jobs()
    holds, failures = check_jobs(jobs, now)
    rc, doctor = run_doctor()
    blocked = blocked_last_24h(now)
    pending = pending_approvals()
    changed = skills_changed_last_24h(now)
    if not (holds or failures or rc != 0 or blocked or pending or changed):
        return 0
    names = job_names_by_id(jobs)
    out = ["⚠️ Cron health check"]
    if holds:
        out.append(f"*Quota hold — jobs are silently skipped until the hold expires* {OWNER}")
        out += holds
        out.append("A hold lifts on its own when the window reopens; to release earlier, edit the job's schedule (any value) so the scheduler recomputes next_run_at, then check `/usage`.")
    if failures:
        out.append("*Jobs whose last run failed*")
        out += failures
    if rc != 0 and doctor:
        out.append("*hermes cron doctor*")
        out.append("```\n" + doctor[:1500] + "\n```")
    if blocked:
        out.append("*Cron commands blocked by approvals.cron_mode (last 24h)* — each is a wasted turn; fix the prompt or skill that asks for it")
        for (sid, reason), n in blocked.most_common(10):
            out.append(f"• `{names.get(sid, sid)}` ×{n}: {reason}")
    if changed:
        out.append(f"*Skills the agent created or changed in the last 24h ({len(changed)})* — auto-approved; review each with `/skills diff` or on the host under the agent's data dir")
        out += changed[:10]
        if len(changed) > 10:
            out.append(f"• … +{len(changed) - 10} more")
    if pending:
        out.append(f"*Agent writes waiting for your approval ({len(pending)})* — review with `/skills pending`, then `/skills diff <id>` and `/skills approve <id>` or `/skills reject <id>` {OWNER}")
        out += pending[:10]
        if len(pending) > 10:
            out.append(f"• … +{len(pending) - 10} more")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
