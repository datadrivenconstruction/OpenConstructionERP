"""An expired access token is routine; only other rejections warn."""

import logging

import jwt
import pytest
from fastapi import HTTPException

from app import dependencies


@pytest.mark.parametrize(
    ("error", "level"),
    [(jwt.ExpiredSignatureError("Signature has expired"), "DEBUG"), (jwt.InvalidSignatureError("bad"), "WARNING")],
)
def test_jwt_rejection_level(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error, level) -> None:
    def boom(*_a: object, **_k: object) -> dict:
        raise error

    monkeypatch.setattr(dependencies, "decode_jwt", boom)
    with caplog.at_level(logging.DEBUG, logger=dependencies.logger.name), pytest.raises(HTTPException) as info:
        dependencies.decode_access_token("t", None)  # type: ignore[arg-type]
    assert info.value.status_code == 401
    assert [r.levelname for r in caplog.records if "JWT decode rejected" in r.getMessage()] == [level]
