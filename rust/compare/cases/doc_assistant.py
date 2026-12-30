"""Document assistant: saved answers are read by the person who saved them."""

from generated.doc_assistant import CASES as WRITTEN
from generated.doc_assistant import ROWS
from kit import Case, World, put

TABLES = ["oe_doc_assistant_answer"]
SAVED = "/api/v1/doc-assistant/saved?project_id={shared}"


async def seed(world: World) -> None:
    rows = ROWS["oe_doc_assistant_answer"]
    for at, row in enumerate(rows):
        row["user_id"] = "{ben}" if at % 4 == 3 else "{ann}"
    await put(world, ROWS)


EMPTY = []
CASES = [
    *WRITTEN,
    Case("another person's answers", SAVED, who="ben", check=lambda body: body["total"] < 20),
    Case("no answers of one's own", SAVED, who="admin", check=lambda body: body["total"] == 0),
    Case("answers, foreign", "/api/v1/doc-assistant/saved?project_id={foreign}", who="stranger", expect=404, by="python"),
]
