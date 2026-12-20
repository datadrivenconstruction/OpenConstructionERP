"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Unit tests for :mod:`app.core.db_types` — MoneyType + SafeDate.

The app is PostgreSQL-only: binds always normalise to the strict Python
type (``Decimal`` / ``date``) and the columns store native ``NUMERIC`` /
``DATE``. A simple stub dialect lets us exercise the bind/result logic
without a live PG instance; the storage is additionally covered
end-to-end in ``tests/integration`` against the per-session server.

The result-readers stay string-tolerant: rows migrated in from the old
string-storage era hand back a stored string, and the reader must coerce
it back to the strict Python type. A second stub dialect (``_LEGACY``)
stands in for that "string handed back from the driver" case.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.core.db_types import ExactMinorUnits, MoneyType, SafeDate


class _PGDialect:
    name = "postgresql"

    def type_descriptor(self, t: object) -> object:  # noqa: ANN401
        return t


_PG = _PGDialect()
# The reader has to survive a string handed back for a legacy/migrated row;
# the dialect identity is irrelevant to that path, so reuse the PG stub.
_LEGACY = _PGDialect()


# ── MoneyType ──────────────────────────────────────────────────────────────


def test_money_bind_always_returns_decimal() -> None:
    m = MoneyType()
    # Every input form binds to a Decimal for NUMERIC storage, never a string.
    out = m.process_bind_param("1000.50", _PG)
    assert isinstance(out, Decimal)
    assert out == Decimal("1000.50")
    assert m.process_bind_param(Decimal("1000.50"), _PG) == Decimal("1000.50")
    assert m.process_bind_param(1000.5, _PG) == Decimal("1000.5")
    # Negatives round-trip cleanly.
    assert m.process_bind_param("-250.00", _PG) == Decimal("-250.00")


def test_money_bind_none_is_none() -> None:
    m = MoneyType()
    assert m.process_bind_param(None, _PG) is None


def test_money_bind_garbage_raises() -> None:
    m = MoneyType()
    with pytest.raises(ValueError, match="cannot coerce"):
        m.process_bind_param("not a number", _PG)
    with pytest.raises(ValueError, match="cannot coerce"):
        m.process_bind_param("abc", _PG)


def test_money_result_always_returns_decimal() -> None:
    m = MoneyType()
    assert m.process_result_value(Decimal("99.99"), _PG) == Decimal("99.99")
    # A legacy/migrated row may hand back a string → still recoverable.
    assert m.process_result_value("1250.75", _LEGACY) == Decimal("1250.75")
    assert m.process_result_value("42.00", _PG) == Decimal("42.00")


def test_money_result_none_stays_none() -> None:
    m = MoneyType()
    assert m.process_result_value(None, _PG) is None


def test_money_precision_scale_reach_postgres_type() -> None:
    """Non-default precision must propagate into the PG type_descriptor."""
    m = MoneyType(precision=20, scale=4)
    pg_type = m.load_dialect_impl(_PG)
    # Numeric exposes precision/scale as attributes.
    assert getattr(pg_type, "precision", None) == 20
    assert getattr(pg_type, "scale", None) == 4


def test_bare_money_column_is_numeric_20_4() -> None:
    """A bare MoneyType() widens to scale 4 so three-decimal currencies fit; explicit shapes stay."""
    pg_type = MoneyType().load_dialect_impl(_PG)
    assert (pg_type.precision, pg_type.scale) == (20, 4)
    assert MoneyType().currency_scaled
    explicit = MoneyType(18, 2)
    assert (explicit.precision, explicit.scale, explicit.currency_scaled) == (18, 2, False)
    assert (MoneyType(scale=4).precision, MoneyType(scale=4).scale) == (18, 4)


@pytest.mark.parametrize(
    ("stored", "read"),
    [
        ("100.0000", "100.00"),
        ("100.5000", "100.50"),
        ("0.0000", "0.00"),
        ("-250.0000", "-250.00"),
        ("1250.1250", "1250.125"),
        ("0.0010", "0.001"),
        ("12.3456", "12.3456"),
    ],
)
def test_money_reads_back_with_its_own_decimals_never_under_two(stored: str, read: str) -> None:
    """Two-decimal amounts read back byte-identical to NUMERIC(18, 2); a fils survives."""
    out = MoneyType().process_result_value(Decimal(stored), _PG)
    assert format(out, "f") == read


def test_explicit_scale_money_reads_back_unchanged() -> None:
    assert format(MoneyType(18, 4).process_result_value(Decimal("12.5000"), _PG), "f") == "12.5000"


def test_money_without_a_currency_still_rounds_to_two_decimals() -> None:
    """What NUMERIC(18, 2) did to 1.125 and 1.124, the bind now does."""
    m = MoneyType()
    assert format(m.process_bind_param(Decimal("1.125"), _PG), "f") == "1.13"
    assert format(m.process_bind_param("-1.125", _PG), "f") == "-1.13"
    assert format(m.process_bind_param("1.124", _PG), "f") == "1.12"
    assert format(m.process_bind_param("100", _PG), "f") == "100"


def test_money_rounded_to_its_currency_binds_exactly() -> None:
    out = MoneyType().process_bind_param(ExactMinorUnits("1250.125"), _PG)
    assert format(out, "f") == "1250.125"
    assert type(out) is Decimal


def test_each_row_keeps_the_decimals_of_its_currency() -> None:
    """KWD keeps the fils, EUR/JPY/no currency round to two decimals as before."""
    from sqlalchemy import Integer, String, create_engine
    from sqlalchemy.orm import DeclarativeBase, Session, mapped_column

    class _Base(DeclarativeBase):
        pass

    class _Row(_Base):
        __tablename__ = "money_scale_probe"
        id = mapped_column(Integer, primary_key=True)
        currency = mapped_column(String(3), nullable=True)
        amount = mapped_column(MoneyType())
        rate = mapped_column(MoneyType(18, 4))

    engine = create_engine("sqlite://")
    _Base.metadata.create_all(engine)
    cases = [
        ("KWD", "1250.125", "1250.125"),
        ("KWD", "1250.1254", "1250.125"),
        ("BHD", "0.0005", "0.001"),
        ("EUR", "1.125", "1.13"),
        ("USD", "100", "100.00"),
        ("JPY", "100.5", "100.50"),
        (None, "1.125", "1.13"),
    ]
    with Session(engine) as session:
        session.add_all(
            _Row(id=i, currency=cur, amount=Decimal(v), rate=Decimal("1.2345")) for i, (cur, v, _) in enumerate(cases)
        )
        session.commit()
        session.expire_all()
        for i, (cur, _, expected) in enumerate(cases):
            row = session.get(_Row, i)
            assert format(row.amount, "f") == expected, cur
            assert format(row.rate, "f") == "1.2345"
        # A later change to a KWD amount keeps its fils too.
        row = session.get(_Row, 0)
        row.amount = Decimal("7.0005")
        session.commit()
        session.expire_all()
        assert format(session.get(_Row, 0).amount, "f") == "7.001"
    engine.dispose()


# ── SafeDate ───────────────────────────────────────────────────────────────


def test_safedate_bind_accepts_iso_string() -> None:
    d = SafeDate()
    # Bind always returns a date object for native DATE storage.
    out = d.process_bind_param("2026-04-19", _PG)
    assert isinstance(out, date)
    assert out == date(2026, 4, 19)


def test_safedate_bind_accepts_datetime_and_strips_time() -> None:
    d = SafeDate()
    now = datetime(2026, 4, 19, 15, 30, 45)
    assert d.process_bind_param(now, _PG) == date(2026, 4, 19)


def test_safedate_bind_accepts_datetime_iso_string() -> None:
    d = SafeDate()
    assert d.process_bind_param("2026-04-19T10:00:00", _PG) == date(2026, 4, 19)
    assert d.process_bind_param("2026-04-19 10:00:00", _PG) == date(2026, 4, 19)


def test_safedate_bind_none_is_none() -> None:
    d = SafeDate()
    assert d.process_bind_param(None, _PG) is None


def test_safedate_bind_garbage_raises() -> None:
    d = SafeDate()
    with pytest.raises(ValueError):
        d.process_bind_param("not-a-date", _PG)
    with pytest.raises(ValueError):
        d.process_bind_param(123, _PG)  # ints are explicitly rejected


def test_safedate_result_always_returns_date() -> None:
    d = SafeDate()
    assert d.process_result_value(date(2026, 4, 19), _PG) == date(2026, 4, 19)
    # A legacy/migrated row may hand back an ISO string → still coerced.
    assert d.process_result_value("2026-04-19", _LEGACY) == date(2026, 4, 19)
    # datetime returned by driver → coerced to pure date
    assert d.process_result_value(datetime(2026, 4, 19, 12, 0), _PG) == date(2026, 4, 19)


def test_safedate_result_none_stays_none() -> None:
    d = SafeDate()
    assert d.process_result_value(None, _PG) is None
