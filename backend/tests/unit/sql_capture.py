"""A session stand-in that records the statements a repository builds."""

from __future__ import annotations

from typing import Any


class _Empty:
    def scalar_one(self) -> int:
        return 0

    def scalar_one_or_none(self) -> None:
        return None

    def scalars(self) -> _Empty:
        return self

    def all(self) -> list[Any]:
        return []

    def first(self) -> None:
        return None

    def __iter__(self) -> Any:
        return iter(())

    def one(self) -> tuple[int, int]:
        return (0, 0)


class CaptureSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> _Empty:
        self.statements.append(stmt)
        return _Empty()

    def order_of_last(self) -> str:
        """The ORDER BY clause of the last statement, on one line."""
        sql = " ".join(str(self.statements[-1]).split())
        return sql.rsplit("ORDER BY ", 1)[1].split(" LIMIT")[0] if "ORDER BY " in sql else ""
