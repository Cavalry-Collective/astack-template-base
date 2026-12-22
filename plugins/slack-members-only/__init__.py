"""Answer only full members of the agent's own Slack workspace.

Hermes can allow everyone in Slack (SLACK_ALLOW_ALL_USERS) or a named list, but it cannot tell a
full member from a single- or multi-channel guest, or from a person in another organisation who
reaches the bot through a shared (Slack Connect) channel. This hook runs before Hermes' own
access check and drops any Slack message whose sender is not a full, active member of the
workspace the bot token belongs to.

It fails closed: if Slack cannot be asked, or the answer is unclear, the message is dropped and
the reason is logged. Needs the `users:read` bot scope.
"""
from __future__ import annotations

import logging
import os
import time

logger = logging.getLogger(__name__)

_CACHE_SECONDS = 3600
_members: dict[str, tuple[float, bool, str]] = {}  # user id -> (checked at, allowed, reason)
_own_team: str | None = None


def register(ctx) -> None:
    ctx.register_hook("pre_gateway_dispatch", _on_dispatch)


def _client():
    from slack_sdk.web.async_client import AsyncWebClient
    return AsyncWebClient(token=os.environ["SLACK_BOT_TOKEN"])


async def _team_of_bot(client) -> str:
    global _own_team
    if _own_team is None:
        _own_team = (await client.auth_test())["team_id"]
    return _own_team


async def _check(user_id: str) -> tuple[bool, str]:
    cached = _members.get(user_id)
    if cached and time.time() - cached[0] < _CACHE_SECONDS:
        return cached[1], cached[2]
    client = _client()
    team = await _team_of_bot(client)
    user = (await client.users_info(user=user_id))["user"]
    if user.get("deleted"):
        verdict = (False, "deactivated account")
    elif user.get("is_bot") or user.get("is_app_user"):
        # Only the other agents named in slack.peers may hand this one work; Hermes then
        # applies allow_bots and its loop guard. With no peers, no bot gets through.
        peers = {x.strip() for x in os.environ.get("SLACK_PEER_BOTS", "").split(",") if x.strip()}
        verdict = (True, "peer agent") if user_id in peers else (False, "bot that is not a peer agent")
    elif user.get("is_restricted") or user.get("is_ultra_restricted"):
        verdict = (False, "guest account")
    elif user.get("is_stranger") or user.get("team_id") != team:
        verdict = (False, "outside this workspace")
    else:
        verdict = (True, "member")
    _members[user_id] = (time.time(), *verdict)
    return verdict


async def _on_dispatch(event=None, **_):
    source = getattr(event, "source", None)
    if getattr(getattr(source, "platform", None), "value", None) != "slack":
        return None
    try:
        raw = getattr(event, "raw_message", None)
        raw = raw if isinstance(raw, dict) else {}
        # A shared channel names the sender's own workspace; anyone from elsewhere is out at once.
        if raw.get("user_team") and raw.get("team") and raw["user_team"] != raw["team"]:
            allowed, reason = False, "outside this workspace"
        else:
            user_id = str(getattr(source, "user_id", "") or raw.get("user") or "")
            if not user_id:
                allowed, reason = False, "no sender"
            else:
                allowed, reason = await _check(user_id)
    except Exception:  # noqa: BLE001 - fail closed: an unchecked sender is not answered
        logger.warning("slack-members-only: could not check the sender; dropping the message", exc_info=True)
        return {"action": "skip", "reason": "slack-members-only: check failed"}
    if allowed:
        return None
    logger.info("slack-members-only: dropped a message from %s (%s)", getattr(source, "user_id", "?"), reason)
    return {"action": "skip", "reason": f"slack-members-only: {reason}"}
