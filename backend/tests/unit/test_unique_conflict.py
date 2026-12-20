"""A unique-constraint violation becomes a translated 409, not a 500.

A second record where the schema allows one (a second index value for one month,
a duplicate number) used to fall through to the catch-all handler and answer
"Internal server error". The body names neither the constraint nor the table.
"""

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.fk_conflict import foreign_key_conflict, unique_conflict
from app.core.i18n import t


def _integrity(message: str) -> IntegrityError:
    return IntegrityError("INSERT INTO oe_price_index_point", {}, Exception(message))


@pytest.mark.parametrize(
    "message",
    [
        'duplicate key value violates unique constraint "uq_price_index_point_series_period"\n'
        "DETAIL:  Key (series_id, period)=(1, 2026-11) already exists.",
        "UNIQUE constraint failed: oe_price_index_point.series_id, oe_price_index_point.period",
    ],
)
def test_unique_violation_is_a_conflict_without_internals(message: str) -> None:
    body = unique_conflict(_integrity(message))
    assert body is not None
    assert body["code"] == "unique_conflict"
    assert body["detail"] == t("api_errors.duplicate_record", locale="en")
    assert "uq_" not in body["detail"] and "oe_" not in body["detail"] and "period" not in body["detail"]


def test_detail_follows_the_request_locale() -> None:
    body = unique_conflict(_integrity('duplicate key value violates unique constraint "uq_x"'), locale="de")
    assert body is not None
    assert body["detail"] == t("api_errors.duplicate_record", locale="de")
    assert body["detail"] != t("api_errors.duplicate_record", locale="en")


def test_wrapped_violation_is_found_through_the_cause_chain() -> None:
    try:
        try:
            raise _integrity('duplicate key value violates unique constraint "uq_x"')
        except IntegrityError as inner:
            raise RuntimeError("service failed") from inner
    except RuntimeError as outer:
        assert unique_conflict(outer) is not None


def test_other_errors_are_not_unique_conflicts() -> None:
    assert unique_conflict(_integrity('null value in column "name" violates not-null constraint')) is None
    assert unique_conflict(_integrity("FOREIGN KEY constraint failed")) is None
    assert unique_conflict(ValueError("duplicate key value violates unique constraint")) is None
    assert foreign_key_conflict(_integrity('duplicate key value violates unique constraint "uq_x"')) is None


@pytest.mark.asyncio
async def test_the_global_handler_answers_409() -> None:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.main import create_app

    app: FastAPI = create_app()

    @app.get("/__test_unique_conflict")
    async def _boom() -> None:
        raise _integrity('duplicate key value violates unique constraint "uq_secret_name"')

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as client:
        response = await client.get("/__test_unique_conflict")
    assert response.status_code == 409
    assert response.json()["code"] == "unique_conflict"
    assert "uq_secret_name" not in response.text
