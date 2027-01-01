"""Requests for quotation: deleting a draft and its lines."""

from __future__ import annotations

from typing import Any

from kit import Case, Reader, World

RFQ, LINE = "oe_rfq_rfq", "oe_rfq_line"
TABLES = [LINE, RFQ]
ROOT = "/api/v1/rfq-bidding/"
ID = "4f900000-0000-4000-8000-0000000000{:02}"
DRAFT, SENT, THEIRS, FIRST, SENT_LINE, THEIR_LINE, UNKNOWN = (ID.format(i) for i in (1, 2, 3, 10, 11, 12, 99))


async def seed(world: World) -> None:
    for id, project, status in ((DRAFT, "mine", "draft"), (SENT, "mine", "issued"), (THEIRS, "foreign", "draft")):
        await world.fill(
            RFQ, id=id, project_id=world.projects[project], rfq_number=f"R-{id[-2:]}", title="W", status=status,
            metadata="{}",
        )  # fmt: skip
    for id, rfq in ((FIRST, DRAFT), (SENT_LINE, SENT), (THEIR_LINE, THEIRS)):
        await world.fill(LINE, id=id, rfq_id=rfq)


ONE = ROOT + "{rfq_id}"
ONE_LINE = ROOT + "{rfq_id}/lines/{line_id}"
BASE = {"DELETE " + ONE: ROOT + DRAFT, "DELETE " + ONE_LINE: f"{ROOT}{DRAFT}/lines/{FIRST}"}


# The draft is in a project of one person.
READERS = {"DELETE " + ONE: Reader(("ann",), refused=404, by="rust")}


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    if expect not in (204, 0):
        how.setdefault("leaves", {})
    return Case(name, ROOT + path, method="DELETE", expect=expect, **how)


#: After the change of a line Python copies the request.
LINE_GONE = {f"DELETE {LINE}": 1, "INSERT oe_bid_management_package": 1, "INSERT oe_tender_legacy_map": 1}
BOTH = {f"DELETE {RFQ}": 1, f"DELETE {LINE}": 1}
EMPTY: list[Case] = []
CASES = [
    delete("a draft deleted", DRAFT, leaves=BOTH),
    delete("an issued one deleted", SENT, 409, by="python"),
    delete("a foreign one deleted", THEIRS, 404),
    delete("an unknown one deleted", UNKNOWN, 404, by="python"),
    delete("deleted twice", DRAFT, again=404),
    delete("deleted at once", DRAFT, 0, together=4, statuses=(204, 404), leaves=BOTH),
    delete("a line deleted", f"{DRAFT}/lines/{FIRST}", leaves={
        "DELETE oe_rfq_line": 1,
        "INSERT oe_bid_management_package": 1,
        "INSERT oe_tender_legacy_map": 1,
    }, by="python"),
    delete("a line once issued", f"{SENT}/lines/{SENT_LINE}", 409, by="python"),
    delete("a line of another one", f"{DRAFT}/lines/{SENT_LINE}", 404, by="python"),
    delete("a line of a foreign one", f"{THEIRS}/lines/{THEIR_LINE}", 404, by="python"),
    delete("a line deleted twice", f"{DRAFT}/lines/{FIRST}", again=404, by="python"),
    delete(
        "a line deleted at once",
        f"{DRAFT}/lines/{FIRST}",
        0,
        together=4,
        statuses=(204, 404),
        leaves=LINE_GONE,
        by="python",
    ),
]
