"""Forgot-password tells the client when the server cannot send mail, for every address alike."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.config import Settings


def _svc(monkeypatch: pytest.MonkeyPatch, **env):
    from app.modules.users import service as users_service

    class _Email:
        async def send_password_reset(self, **kwargs):
            return SimpleNamespace(ok=True)

    monkeypatch.setattr(users_service, "get_email_service", lambda: _Email())
    user = SimpleNamespace(id=uuid.uuid4(), email="known@example.com", full_name="K", is_active=True)

    class _Repo:
        async def get_by_email(self, email):
            return user if email == user.email else None

    base = Settings(_env_file=None, jwt_secret="s" * 40, **env)
    svc = users_service.UserService.__new__(users_service.UserService)
    svc.settings = base
    svc.user_repo = _Repo()
    return svc


@pytest.mark.asyncio
@pytest.mark.parametrize("email", ["known@example.com", "nobody@example.com"])
async def test_unconfigured_mail_is_reported_identically_for_known_and_unknown(monkeypatch, email) -> None:
    from app.modules.users.schemas import ForgotPasswordRequest

    svc = _svc(monkeypatch, email_backend="noop")
    res = await svc.forgot_password(ForgotPasswordRequest(email=email))
    assert res.email_configured is False


@pytest.mark.asyncio
async def test_configured_smtp_reports_true(monkeypatch) -> None:
    from app.modules.users.schemas import ForgotPasswordRequest

    svc = _svc(monkeypatch, email_backend="smtp", smtp_host="mail.example.invalid")
    res = await svc.forgot_password(ForgotPasswordRequest(email="nobody@example.com"))
    assert res.email_configured is True


@pytest.mark.asyncio
async def test_admin_email_status_reports_unconfigured(monkeypatch) -> None:
    from app.modules.users import router as users_router

    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None, email_backend="noop"))
    res = await users_router.email_status()
    assert res["configured"] is False and res["backend"] == "noop"
