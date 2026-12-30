"""Risk amounts keep every digit, and a stored text does not break the numeric sort."""

from decimal import Decimal

from sqlalchemy.dialects import postgresql

from app.modules.risk.repository import _order_clause
from app.modules.risk.router import _as_amount


def test_long_amount_is_not_rounded_through_float() -> None:
    assert str(_as_amount("12345678901234567.89")) == "12345678901234567.89"
    assert str(_as_amount("1250.50")) == "1250.5"
    assert _as_amount("n/a") == Decimal("0")


def test_numeric_sort_casts_only_numbers() -> None:
    sql = str(_order_clause("impact_cost", "desc").compile(dialect=postgresql.dialect()))

    assert "~" in sql
