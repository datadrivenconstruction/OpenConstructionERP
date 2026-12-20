# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Custom column types (PostgreSQL-only).

The app runs on PostgreSQL exclusively, so money and dates are stored in
their native SQL types (``NUMERIC`` / ``DATE``) and aggregation, range
queries and indexes work at the SQL layer.

Goals:

* **Native storage** - money is ``NUMERIC(precision, scale)`` and a
  calendar date is ``DATE``.
* **Python-side strictness** - callers always see :class:`decimal.Decimal`
  or :class:`datetime.date`, never strings. This removes a whole class of
  ``float("abc")`` / ``ValueError`` bugs that used to surface deep inside
  services.
* **Read tolerance for migrated rows** - the result-readers still accept a
  stored string and coerce it back to the strict Python type. Older rows
  migrated in from the previous string-storage SQLite era (``String(50)``
  / ``String(20)``) keep round-tripping without a data fixup.

Usage:

    from app.core.db_types import MoneyType, SafeDate

    class Invoice(Base):
        amount_total: Mapped[Decimal] = mapped_column(MoneyType(), default=Decimal("0"))
        invoice_date: Mapped[date]    = mapped_column(SafeDate(), nullable=False)

BOTH types normalise inputs - pass a string, a ``Decimal``, an ``int``
or a ``float`` and you always read back a ``Decimal``. Invalid input
raises at bind time, not in downstream code.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import cache
from itertools import chain
from typing import Any

from sqlalchemy import Date, DateTime, Numeric, String, TypeDecorator, event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Mapper, Session

from app.core.calendar_day import calendar_day_utc
from app.core.currency_registry import STORED_MONEY_SCALE, stored_quantum

#: What a money column held before three-decimal currencies: amounts that do not
#: name their currency still round here, exactly as NUMERIC(18, 2) rounded them.
_LEGACY_QUANTUM = Decimal("0.01")
_CURRENCY_ATTRS = ("currency", "currency_code")


class ExactMinorUnits(Decimal):
    """An amount already rounded to its own currency's minor units.

    Only a marker: :class:`MoneyType` stores it as is instead of rounding it to two
    decimals. Arithmetic on it returns a plain :class:`~decimal.Decimal`.
    """

    __slots__ = ()


class MoneyType(TypeDecorator):
    """Money / signed-decimal column.

    ``MoneyType()`` with no arguments is a currency amount, stored as
    ``NUMERIC(20, 4)``. An amount keeps the decimals its row's ``currency`` /
    ``currency_code`` has (three for KWD, BHD, OMR, JOD, TND, LYD, IQD), never
    fewer than two, so EUR and USD amounts store and read back as ``100.00``
    exactly as they did in ``NUMERIC(18, 2)``. A row without a currency keeps two.

    An explicit ``MoneyType(p, s)`` is a plain ``NUMERIC(p, s)`` (rates, factors,
    hours) and is stored and read back unchanged.

    Always binds and returns :class:`decimal.Decimal`. Unparseable
    values raise :class:`ValueError` at bind time so bad writes never
    reach the DB. The result-reader also tolerates a stored string for
    rows migrated in from the old string-storage era.
    """

    impl = String(50)
    cache_ok = True

    def __init__(
        self,
        precision: int | None = None,
        scale: int | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self.currency_scaled = precision is None and scale is None
        if self.currency_scaled:
            self.precision, self.scale = 20, STORED_MONEY_SCALE
        else:
            self.precision = 18 if precision is None else precision
            self.scale = 2 if scale is None else scale
        super().__init__(*args, **kwargs)

    def load_dialect_impl(self, dialect: Any) -> Any:
        return dialect.type_descriptor(Numeric(self.precision, self.scale))

    def process_bind_param(self, value: Decimal | str | int | float | None, dialect: Any) -> Decimal | None:
        if value is None:
            return None
        try:
            dec = value if isinstance(value, Decimal) else Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"MoneyType: cannot coerce {value!r} to Decimal") from exc
        if isinstance(dec, ExactMinorUnits):
            return Decimal(dec)
        if self.currency_scaled and dec.is_finite() and dec.as_tuple().exponent < -2:  # type: ignore[operator]
            return dec.quantize(_LEGACY_QUANTUM, rounding=ROUND_HALF_UP)
        return dec

    def process_result_value(self, value: Decimal | str | None, dialect: Any) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            dec = value
        else:
            try:
                dec = Decimal(str(value))
            except (InvalidOperation, ValueError) as exc:
                raise ValueError(f"MoneyType: corrupt DB value {value!r}") from exc
        if not self.currency_scaled or not dec.is_finite():
            return dec
        return _shortest_money(dec)


def _shortest_money(dec: Decimal) -> Decimal:
    """``100.0000`` -> ``100.00``, ``1250.1250`` -> ``1250.125``: the fewest decimals, never under two."""
    for places in range(2, STORED_MONEY_SCALE + 1):
        step = Decimal(1).scaleb(-places)
        rounded = dec.quantize(step)
        if rounded == dec:
            return rounded if places == 2 else ExactMinorUnits(rounded)
    return ExactMinorUnits(dec)


@cache
def _currency_scaled_keys(mapper: Mapper) -> tuple[tuple[str, ...], tuple[str, ...]]:
    money = tuple(
        prop.key
        for prop in mapper.column_attrs
        if len(prop.columns) == 1 and getattr(prop.columns[0].type, "currency_scaled", False)
    )
    currency = tuple(a for a in _CURRENCY_ATTRS if a in mapper.attrs) if money else ()
    return money, currency


@event.listens_for(Session, "before_flush")
def _round_money_to_its_currency(session: Session, _flush_context: Any, _instances: Any) -> None:
    """Round each new or changed amount to its row's currency before it is written.

    Only rows that name a currency with more than two minor units are touched; every
    other amount is rounded to two decimals at bind time, as the column did before.
    """
    for obj in chain(session.new, session.dirty):
        state = sa_inspect(obj)
        money, currency_keys = _currency_scaled_keys(state.mapper)
        if not currency_keys:
            continue
        values = state.dict
        code = next((values[k] for k in currency_keys if isinstance(values.get(k), str) and values[k]), None)
        quantum = stored_quantum(code)
        if quantum >= _LEGACY_QUANTUM:
            continue
        for key in money:
            amount = values.get(key)
            if (
                isinstance(amount, Decimal)
                and not isinstance(amount, ExactMinorUnits)
                and amount.is_finite()
                and amount.as_tuple().exponent < -2  # type: ignore[operator]
            ):
                setattr(obj, key, ExactMinorUnits(amount.quantize(quantum, rounding=ROUND_HALF_UP)))


class SafeDate(TypeDecorator):
    """Calendar-date column (no time component, no timezone).

    Stored as ``DATE`` on PostgreSQL.

    Always returns :class:`datetime.date`. Accepts ``date``, ``datetime``,
    or ISO-8601 strings (``"2026-04-19"`` / ``"2026-04-19T10:00:00"``). The
    result-reader also tolerates a stored ISO string for rows migrated in
    from the old string-storage era.
    """

    impl = String(20)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        return dialect.type_descriptor(Date())

    @staticmethod
    def _to_date(value: date | datetime | str) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            # ``date.fromisoformat`` accepts "YYYY-MM-DD" directly and
            # tolerates the "YYYY-MM-DDTHH:MM:SS" form by stripping the
            # time component before parsing.
            head = value.split("T", 1)[0].split(" ", 1)[0]
            return date.fromisoformat(head)
        raise ValueError(f"SafeDate: cannot coerce {value!r} to date")

    def process_bind_param(self, value: date | datetime | str | None, dialect: Any) -> date | None:
        if value is None:
            return None
        return self._to_date(value)

    def process_result_value(self, value: date | str | None, dialect: Any) -> date | None:
        if value is None:
            return None
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        return self._to_date(value)


class AwareDateTime(TypeDecorator):
    """Timezone-aware timestamp column that tolerates loose inputs.

    Stores ``TIMESTAMP WITH TIME ZONE`` (``DateTime(timezone=True)``) on both
    backends, but coerces the bound value to a timezone-aware ``datetime`` first:

    * an ISO-8601 *string* (``"2026-05-30T00:00:00Z"`` / ``"...+05:30"`` / a bare
      ``"2026-05-30T00:00:00"``) is parsed;
    * a *naive* ``datetime`` is assumed UTC.

    This matters on PostgreSQL: asyncpg refuses to bind a naive ``datetime`` - or
    any ``str`` - to a ``TIMESTAMPTZ`` parameter and raises ``DataError``. SQLite
    silently stored whatever it was given, so loose callers (weather auto-fetch
    writing ISO strings, API payloads with offset-less timestamps) only broke on
    PG. Normalising at bind time keeps those call sites working on both dialects.

    Always reads back a timezone-aware ``datetime`` (or ``None``).
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    @staticmethod
    def _to_aware(value: datetime | str) -> datetime:
        if isinstance(value, str):
            text = value.strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            value = datetime.fromisoformat(text)
        if not isinstance(value, datetime):
            raise ValueError(f"AwareDateTime: cannot coerce {value!r} to datetime")
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value

    def process_bind_param(self, value: datetime | str | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return self._to_aware(value)

    def process_result_value(self, value: datetime | str | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        # SQLite may hand back a stored ISO string for legacy rows.
        return self._to_aware(value)


class CalendarDayDateTime(TypeDecorator):
    """A calendar day kept in a ``TIMESTAMP WITH TIME ZONE`` column.

    For date-only fields whose column is a timestamp. The column type is
    unchanged; only what is bound and read back is normalised, through
    :mod:`app.core.calendar_day`:

    * **bind**: any date, ``YYYY-MM-DD`` string or datetime becomes midnight
      UTC of its calendar day, so asyncpg never reads a naive value in the
      server's local zone (which stored a day typed at UTC+2 as 22:00 UTC of
      the day before);
    * **read**: a row written before that, at local midnight of the server
      zone, comes back as midnight UTC of the day that was meant.

    Also used on the comparison side of a query: binding ``now`` through this
    type yields midnight UTC of today, which is what a due-date comparison wants.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> datetime | None:
        return calendar_day_utc(value)

    def process_result_value(self, value: Any, dialect: Any) -> datetime | None:
        return calendar_day_utc(value)
