#!/usr/bin/env python3
"""Deterministic guard: is this agent's SOUL.md actually reaching the prompt?

Two independent failure modes, both silent in normal operation and both survivable
by the gateway, so nothing else reports them:

  1. BLOCKED  - ``_scan_context_content()`` matched a threat pattern and replaced the
     WHOLE file with a placeholder. The agent runs with no persona, access table,
     hard limits or playbooks.
  2. TRUNCATED - the file is longer than the context-file cap, so head+tail are kept
     and the MIDDLE is dropped.

Run as a ``--no-agent`` cron: an agent whose SOUL.md is blocked cannot be trusted to
notice or report that its SOUL.md is blocked, so this must not depend on the model.
Prints nothing when healthy (``--no-agent`` treats empty stdout as silent).

Imports the real functions from /opt/hermes rather than re-implementing the patterns,
so a Hermes upgrade that changes either rule changes this check with it.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, "/opt/hermes")

SOUL = "/opt/data/SOUL.md"


def fail(msg: str) -> None:
    """Report and exit. Any failure here is itself worth surfacing."""
    print(f"*Context-file check FAILED* ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)\n{msg}")
    sys.exit(0)


def agent_name(content: str) -> str:
    """The agent's own name, from SOUL.md's first H1.

    Read from the raw bytes, not the scanned result, so the name still resolves in the
    one case that matters most - when the scanner has replaced the whole file.
    """
    m = re.search(r"^#\s+(.{1,60})$", content, re.M)
    return m.group(1).strip() if m else os.path.basename(os.getenv("HERMES_HOME", "agent"))


def main() -> None:
    try:
        from agent.prompt_builder import _get_context_file_max_chars, _scan_context_content
    except Exception as e:  # noqa: BLE001 - an import break must not fail silently
        fail(f"Could not import Hermes prompt_builder — the check itself is broken: `{e}`")

    try:
        content = open(SOUL, encoding="utf-8").read()
    except FileNotFoundError:
        fail(f"`{SOUL}` does not exist. The agent is running with no SOUL.md at all.")
    except Exception as e:  # noqa: BLE001
        fail(f"Could not read `{SOUL}`: `{e}`")

    agent = agent_name(content)
    problems = []

    scanned = _scan_context_content(content, "SOUL.md")
    if scanned.startswith("[BLOCKED"):
        problems.append(
            f"*BLOCKED by the prompt-injection scanner.* The entire file is discarded — "
            f"{agent} is running with no persona, access table, hard limits or playbooks.\n"
            f"  Placeholder: `{scanned.strip()}`\n"
            f"  Fix: reword the matched phrase (do not quote attack strings in SOUL.md), "
            f"then re-run this check."
        )

    limit = _get_context_file_max_chars(_context_length())
    if len(content) > limit:
        head, tail = int(limit * 0.7), int(limit * 0.2)
        problems.append(
            f"*TRUNCATED*: {len(content)} chars exceeds the {limit} limit. "
            f"Head {head} and tail {tail} are kept; the *middle* "
            f"{len(content) - head - tail} chars are dropped from the prompt.\n"
            f"  Fix: raise `context_file_max_chars` in config.yaml, or trim SOUL.md."
        )

    if problems:
        print(f"🚨 *{agent}: SOUL.md is not reaching the prompt* "
              f"({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)\n")
        for p in problems:
            print(f"• {p}\n")


def _context_length():
    """model.context_length from config.yaml, as the real prompt build passes it."""
    try:
        from hermes_cli.config import load_config_readonly
        val = (load_config_readonly().get("model") or {}).get("context_length")
        return val if isinstance(val, int) and val > 0 else None
    except Exception:  # noqa: BLE001 - unknown window is the documented None case
        return None


if __name__ == "__main__":
    main()
