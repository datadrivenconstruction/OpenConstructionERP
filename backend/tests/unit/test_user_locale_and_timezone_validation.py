"""A profile accepts only a language the platform ships and a real IANA time zone.

Both fields were free strings up to 10 and 50 characters, so "xx" or
"Mars/Olympus" was stored and every later reader had to cope with it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.core.i18n import load_translations, set_locale
from app.modules.users.router import _check_locale_and_timezone, update_me, update_my_preferences
from app.modules.users.schemas import UserPreferencesUpdate, UserUpdate


@pytest.fixture(autouse=True)
def _english():
    load_translations()
    set_locale("en")
    yield
    set_locale("en")


@pytest.mark.parametrize("code", ["en", "de", "en-US", "pt-BR", "zh-HK", "es-MX", "fil", "he", "ur"])
def test_offered_languages_pass(code: str) -> None:
    _check_locale_and_timezone(locale=code)


@pytest.mark.parametrize("zone", ["UTC", "Europe/Berlin", "America/Toronto", "Asia/Dubai"])
def test_iana_zones_pass(zone: str) -> None:
    _check_locale_and_timezone(timezone=zone)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["xx", "EN", "de_DE!", "", "klingon"])
async def test_profile_refuses_a_language_that_is_not_shipped(code: str) -> None:
    with pytest.raises(HTTPException) as exc:
        await update_me(data=UserUpdate(locale=code), user_id=str(uuid.uuid4()), service=None)
    assert exc.value.status_code == 422
    assert "is not available" in exc.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", ["Mars/Olympus", "", "../etc/passwd", "GMT+25"])
async def test_preferences_refuse_an_unknown_zone(zone: str) -> None:
    with pytest.raises(HTTPException) as exc:
        await update_my_preferences(data=UserPreferencesUpdate(timezone=zone), user_id=str(uuid.uuid4()), service=None)
    assert exc.value.status_code == 422
    assert zone in exc.value.detail


def test_the_refusal_is_in_the_readers_language() -> None:
    set_locale("de")
    with pytest.raises(HTTPException) as exc:
        _check_locale_and_timezone(timezone="Mars/Olympus")
    assert "Zeitzone" in exc.value.detail
