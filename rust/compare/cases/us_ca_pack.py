"""The data of the California pack."""

from kit import Case, World

TABLES: list[str] = []
ROOT = "/api/v1/us-ca-pack/"
TOPIC = ROOT + "rules/{topic}/"
BASE = {TOPIC: ROOT + "rules/sales_tax/"}


async def seed(world: World) -> None:
    """Nothing is stored, the data is part of the module."""


EMPTY: list[Case] = []
CASES = [
    Case("the settings", ROOT + "config/", check=lambda body: len(body) > 3),
    Case("the rules", ROOT + "rules/", check=lambda body: body["topics"] == sorted(body["rules"])),
    Case("one topic", ROOT + "rules/sales_tax/", check=lambda body: body["topic"] == "sales_tax"),
    Case("an unknown topic", ROOT + "rules/nothing/", expect=404, by="python"),
    Case("a topic with a space", ROOT + "rules/sales%20tax/", expect=404, by="python"),
]
