# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Fixtures for the parcel suite: the survey register's booted app, users and fresh projects."""

import pytest

from tests.modules.survey_core.conftest import (  # noqa: F401
    app_instance,
    client,
    header,
    login,
    project_id,
    stranger,
    viewer,
)


@pytest.fixture
def neutral_markets(app_instance):
    """Pin the active markets to none: a company with projects in other countries would otherwise activate their profiles."""
    from app.core.active_markets import resolve_active_markets

    app_instance.dependency_overrides[resolve_active_markets] = lambda: ["*"]
    yield
    app_instance.dependency_overrides.pop(resolve_active_markets, None)
