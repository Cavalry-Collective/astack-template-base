"""Send Codex /responses request bodies as plain JSON instead of zstd.

Since Hermes added zstd request compression for the official Codex backend (upstream #136916),
the backend rejects some compressed bodies with HTTP 400 {"detail":"Bad Request"}. Whether a body
fails depends on its exact compressed bytes, so it looks random. Hermes classifies the 400 as
format_error (non-retryable), so the turn ends with an error in Slack, or a cron run fails.

Seen in production on 2026-11-10: one agent failed its final reply in a team channel after
creating a ticket, and another failed three times in one minute. Replaying the failed body: with
the zstd hook, 400; as plain JSON, 200.

Upstream: NousResearch/hermes-agent#148898 (open). The issue's workaround is this one: make
agent.codex_headers.codex_request_compression_hooks return None. agent/process_bootstrap.py
imports that function at call time, inside the client builder, so replacing the module attribute
here takes effect for every Codex client built after the plugin loads. Remove this plugin once
Hermes ships an opt-out or a fix, and re-check the call site after every version bump.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

_logged = False


def _no_compression(base_url, *, async_mode=False):
    global _logged
    if not _logged:
        _logged = True
        logger.info("codex-plain-requests: zstd request compression disabled (%s)", base_url)
    return None


def register(ctx) -> None:
    try:
        from agent import codex_headers
    except Exception as exc:  # module moved: leave Hermes' default behaviour
        logger.warning("codex-plain-requests: agent.codex_headers not importable, not patched: %s", exc)
        return
    if not hasattr(codex_headers, "codex_request_compression_hooks"):
        logger.warning("codex-plain-requests: codex_request_compression_hooks missing, not patched")
        return
    codex_headers.codex_request_compression_hooks = _no_compression
    logger.info("codex-plain-requests: patched agent.codex_headers.codex_request_compression_hooks")
