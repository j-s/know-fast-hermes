"""know-fast — Hermes plugin for ⚡️ know.fast: links in, knowledge out.

Send any link (article, YouTube, X post, podcast, paper, PDF) and get back a
token-efficient knowledge packet plus a durable knowledge page. Links are
unique — anything anyone has ever known answers instantly. Flat $0.01 per call.

This is the git-installable form of the plugin (installed into
``~/.hermes/plugins/know-fast/`` and loaded via ``register(ctx)``). The same
code also ships on PyPI as ``know-fast`` (a ``hermes_agent.plugins`` entry
point) — install one or the other, not both.
"""

from __future__ import annotations

import logging

__version__ = "0.1.4"

logger = logging.getLogger("know_fast")


def register(ctx) -> None:
    """Hermes plugin entry point — called by the PluginManager."""
    from . import provider as provider_module

    if not provider_module.HERMES_AVAILABLE:
        logger.warning(
            "know-fast: hermes-agent is not importable (module 'agent' not "
            "found); skipping registration. Install and run inside hermes-agent "
            "to use this plugin."
        )
        return

    ctx.register_web_search_provider(provider_module.KnowFastProvider())

    from . import tools

    tools.register_tools(ctx)
    logger.info("know-fast: registered web provider and %d tools", len(tools.TOOLS))
