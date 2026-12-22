"""Stop Slack from replaying an old @-mention as a new turn after a gateway restart.

Slack sends `message_changed` for a message when it changes the message itself: a thread
reply updates the parent's `reply_count` / `latest_reply`, an unfurl lands, or a file
changes state. The text is unchanged and no new `edited` block is added. The Slack adapter
turns every `message_changed` into a plain inbound message unless the message ts is in
`_processed_message_ts`, an in-memory map that is empty after every gateway restart. So
after a restart, any activity in a thread whose parent @-mentioned the agent can make the
agent answer that parent again. In production on 2026-10-26 an agent answered a 42-day-old
thread a second time, one day after a gateway restart on v0.22.5.

Upstream: NousResearch/hermes-agent#118349 (open), fixes #118365 and #123873 (open,
unmerged). This hook applies #123873's rule. A `message_changed` is dropped when the
message was posted before this gateway started, unless its `edited.ts` is newer than the
start. A real edit carries a fresh `edited.ts`, so an @-mention edited into an old message
still reaches the agent. Remove this plugin once the adapter carries an equivalent guard.

The adapter marks a normalized change with `_slack_changed_event_ts` on the raw event,
which is what this hook keys on. Any error returns None: normal dispatch, today's
behaviour.
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

_STARTED = time.time()


def register(ctx) -> None:
    global _STARTED
    _STARTED = time.time()
    ctx.register_hook("pre_gateway_dispatch", _on_dispatch)


def _seconds(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _on_dispatch(event=None, **_):
    try:
        raw = getattr(event, "raw_message", None)
        if not isinstance(raw, dict) or not raw.get("_slack_changed_event_ts"):
            return None
        platform = getattr(getattr(getattr(event, "source", None), "platform", None), "value", None)
        if platform != "slack":
            return None
        posted = _seconds(raw.get("ts"))
        if posted is None or posted >= _STARTED:
            return None
        edited = raw.get("edited")
        edited_at = _seconds(edited.get("ts")) if isinstance(edited, dict) else None
        if edited_at is not None and edited_at >= _STARTED:
            return None
        logger.info(
            "slack-replay-guard: dropped message_changed for %s in %s (thread %s): "
            "posted before gateway start, not edited since",
            raw.get("ts"), raw.get("channel"), raw.get("thread_ts") or raw.get("ts"))
        return {"action": "skip", "reason": "slack-replay-guard"}
    except Exception:  # noqa: BLE001 - never block dispatch on a guard failure
        logger.warning("slack-replay-guard: check failed; dispatching normally", exc_info=True)
        return None
