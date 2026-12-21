"""Report currency: override, project, tenant market, then the final EUR fallback."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.core import tenant_currency as tc
from app.modules.reporting.currency_resolver import resolve_template_currency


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
def market(monkeypatch):
    def _set(code: str | None):
        async def fake(_session, _payload, _user_id):
            return code

        monkeypatch.setattr(tc, "tenant_currency", fake)

    return _set


def _run(session=None, **kw):
    kw.setdefault("payload", {"sub": "u"})
    kw.setdefault("user_id", uuid.uuid4())
    return asyncio.run(resolve_template_currency(session=session or _Session(), **kw))


@pytest.mark.parametrize(("code", "expected"), [("JPY", "JPY"), ("USD", "USD")])
def test_tenant_market_currency_without_project(market, code, expected):
    market(code)
    assert _run() == expected


def test_project_currency_wins_over_tenant(market):
    market("JPY")
    assert _run(_Session("chf"), project_id=uuid.uuid4()) == "CHF"


def test_override_wins(market):
    market("JPY")
    assert _run(override_currency="gbp") == "GBP"


def test_eur_only_as_final_fallback(market):
    market(None)
    assert _run() == "EUR"
    assert asyncio.run(resolve_template_currency(session=_Session())) == "EUR"
