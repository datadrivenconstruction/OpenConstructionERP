# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Heavy features (3D, CAD/model conversion, tiling) are off on the public demo.

The hosted demo is a small shared box: one visitor opening a model or starting
a conversion stalls it for everyone. With ``OE_DEMO_MODE`` set these features
are refused unless ``OE_DEMO_HEAVY=1`` turns them back on. Self-hosted installs
leave ``OE_DEMO_MODE`` unset and nothing changes.
"""

from __future__ import annotations

import os

from fastapi import HTTPException, status

from app.core.demo_privacy import demo_mode_enabled

DEMO_HEAVY_ERROR = "demo_heavy_disabled"
DEMO_HEAVY_MESSAGE = (
    "3D, model and CAD conversion features are switched off on the public demo. "
    "Install OpenConstructionERP locally (pip, Docker or the desktop installer) to use them: "
    "https://openconstructionerp.com/download"
)


def demo_heavy_disabled() -> bool:
    """True on the hosted demo unless ``OE_DEMO_HEAVY`` re-enables heavy features."""
    if not demo_mode_enabled():
        return False
    return os.environ.get("OE_DEMO_HEAVY", "").lower() not in ("1", "true", "yes")


def require_heavy_allowed() -> None:
    """Route dependency: 403 with ``demo_heavy_disabled`` on the hosted demo."""
    if demo_heavy_disabled():
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            {"error": DEMO_HEAVY_ERROR, "message": DEMO_HEAVY_MESSAGE},
        )
