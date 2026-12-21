"""A backup round trip must restore date, time and numeric columns, not skip their rows.

``serialize_row`` writes ``date``/``time``/``Decimal`` through ``json.dumps(default=str)``,
so the archive holds strings. Restore has to turn them back into Python values, or the
driver refuses the row and it is dropped with a "skipped a row" warning.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, Time, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.database import GUID
from app.modules.backup.service import deserialize_row, serialize_row


class _Base(DeclarativeBase):
    pass


class _Row(_Base):
    __tablename__ = "t_backup_roundtrip"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True)
    label: Mapped[str] = mapped_column(String(20))
    due: Mapped[date | None] = mapped_column(Date, nullable=True)
    starts_at: Mapped[time | None] = mapped_column(Time, nullable=True)
    stamped: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)


def _through_archive(row: _Row) -> dict:
    return json.loads(json.dumps(serialize_row(row), default=str))


def test_restored_values_have_column_types():
    src = _Row(
        id=uuid.uuid4(),
        label="x",
        due=date(2026, 3, 31),
        starts_at=time(7, 30),
        stamped=datetime(2026, 3, 31, 12, 0),
        amount=Decimal("1234567.89"),
    )
    restored = deserialize_row(_Row, _through_archive(src))
    assert restored.due == date(2026, 3, 31)
    assert type(restored.due) is date
    assert restored.starts_at == time(7, 30)
    assert restored.amount == Decimal("1234567.89")
    assert isinstance(restored.amount, Decimal)


def test_restored_row_inserts_and_reads_back_exactly():
    engine = create_engine("sqlite://")
    _Base.metadata.create_all(engine)
    src = _Row(id=uuid.uuid4(), label="y", due=date(2027, 1, 2), amount=Decimal("0.10"))
    record = _through_archive(src)
    with Session(engine) as s:
        s.add(deserialize_row(_Row, record))
        s.commit()
        back = s.execute(select(_Row)).scalar_one()
    assert back.due == date(2027, 1, 2)
    assert back.amount == Decimal("0.10")


def test_nulls_and_unparseable_strings_pass_through_unchanged():
    restored = deserialize_row(_Row, {"id": str(uuid.uuid4()), "label": "z", "due": None, "amount": None})
    assert restored.due is None
    assert restored.amount is None
    odd = deserialize_row(_Row, {"id": str(uuid.uuid4()), "label": "z", "due": "not-a-date"})
    assert odd.due == "not-a-date"
