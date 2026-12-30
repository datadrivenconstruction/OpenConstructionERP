"""Cases for the words of earned value management."""

from kit import Case, World

GLOSSARY = "/api/v1/full-evm/glossary/"

TABLES: list[str] = []


async def seed(world: World) -> None:
    """The words need no rows."""


EMPTY: list[Case] = []

CASES = [
    Case("the glossary", GLOSSARY, check=lambda body: body["metrics"][0]["code"] == "AC"),
    Case("the glossary for somebody without projects", GLOSSARY, who="stranger"),
]
