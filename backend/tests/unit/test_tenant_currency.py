"""Default currency resolution: explicit, project, then the tenant's market."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.core import market_scope as ms
from app.core import tenant_currency as tc


def _meta(country: str) -> dict:
    return ms.save_profile({}, {"primary": {"country": country}})


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _Session:
    def __init__(self, project_currency=None):
        self._project_currency = project_currency

    async def execute(self, _stmt):
        return _Result(self._project_currency)


@pytest.fixture
def tenant(monkeypatch):
    def _set(country: str | None):
        async def fake(_session, _payload, _user_id):
            return tc.profile_currency(_meta(country)) if country else None

        monkeypatch.setattr(tc, "tenant_currency", fake)

    return _set


def _resolve(session, **kw):
    kw.setdefault("payload", {})
    kw.setdefault("user_id", uuid.uuid4())
    return asyncio.run(tc.resolve_default_currency(session, **kw))


def test_profile_country_maps_to_its_currency():
    assert tc.profile_currency(_meta("JP")) == "JPY"
    assert tc.profile_currency(_meta("US")) == "USD"
    assert tc.profile_currency({}) is None
    assert tc.profile_currency(None) is None


def test_tenant_market_used_when_nothing_else_given(tenant):
    tenant("JP")
    assert _resolve(_Session()) == "JPY"
    tenant("US")
    assert _resolve(_Session()) == "USD"


def test_explicit_wins(tenant):
    tenant("JP")
    assert _resolve(_Session("USD"), explicit="chf", project_id=uuid.uuid4()) == "CHF"


def test_project_wins_over_tenant(tenant):
    tenant("JP")
    assert _resolve(_Session("USD"), project_id=uuid.uuid4()) == "USD"


def test_none_when_nothing_resolves(tenant):
    tenant(None)
    assert _resolve(_Session()) is None
