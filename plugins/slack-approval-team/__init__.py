"""Make Slack approval buttons work in channels shared between workspaces.

The adapter stores each approval prompt in `_approval_resolved` under
`(team id from the inbound message metadata, message ts)`. A button click is looked up under
`(team id from the click payload, message ts)`. In a channel shared between workspaces the two
differ: in production on 2026-11-16 a user from the partner workspace clicked Allow Once in a
shared channel, the prompt was stored under the agent's own team id, and the click payload
carried the partner workspace's `team.id`. The double-click guard (`_approval_resolved.pop(key, True)`) then found no
entry, treated the click as already handled and returned without logging. The agent waited
until the approval timed out or the user typed, which counts as a deny.

This plugin wraps `SlackAdapter._begin_interaction`. For an approval click whose team-scoped
key is missing, when exactly one stored key has the same message ts, it substitutes that
key's team id. The session key comes from the button value, so the approval resolves for the
right session, and the card update uses the posting workspace's client.

No upstream issue yet. Remove once the adapter matches approvals by message ts alone or by
the posting workspace.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

_PATCHED = False


def register(ctx) -> None:
    # The Slack adapter class is loaded after plugins register, so patch on first dispatch too.
    # An approval prompt always follows an inbound message, so the patch precedes any click.
    ctx.register_hook("pre_gateway_dispatch", _on_dispatch)
    _patch()


def _on_dispatch(**_):
    _patch()
    return None


def _patch() -> None:
    global _PATCHED
    if _PATCHED:
        return
    try:
        import gc
        classes = [o for o in gc.get_objects()
                   if isinstance(o, type) and o.__name__ == "SlackAdapter"
                   and "_begin_interaction" in o.__dict__]
        for cls in classes:
            original = cls._begin_interaction

            async def begin(self, ack, body, action, kind, *a, _orig=original, **kw):
                started = await _orig(self, ack, body, action, kind, *a, **kw)
                if started is None or kind != "approval":
                    return started
                try:
                    team_id, msg_ts = started[0], started[4]
                    resolved = getattr(self, "_approval_resolved", {})
                    if not team_id or (team_id, msg_ts) in resolved or msg_ts in resolved:
                        return started
                    matches = [k for k in resolved if isinstance(k, tuple) and k[1] == msg_ts]
                    if len(matches) != 1:
                        return started
                    logger.info(
                        "slack-approval-team: click team %s, prompt stored under %s for %s; "
                        "using the stored team", team_id, matches[0][0], msg_ts)
                    return (matches[0][0],) + tuple(started[1:])
                except Exception:  # noqa: BLE001 - never break a click on a fix failure
                    logger.warning("slack-approval-team: remap failed", exc_info=True)
                    return started

            cls._begin_interaction = begin
            _PATCHED = True
            logger.info("slack-approval-team: patched SlackAdapter._begin_interaction")
    except Exception:  # noqa: BLE001
        logger.warning("slack-approval-team: patch failed", exc_info=True)
