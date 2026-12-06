"""UI presenter separating Flask template rendering from API routing."""

from __future__ import annotations

from flask import render_template

from core.container import AppContainer


def render_home(container: AppContainer) -> str:
    """Render Ace's main workspace template with runtime metadata."""
    return render_template(
        "index.html",
        default_model=container.settings.default_model,
        vision_model=container.settings.vision_model,
        tools_count=len(container.workers),
    )
