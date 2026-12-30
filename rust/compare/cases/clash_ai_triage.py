"""The prompts of the clash triage."""

from kit import Case, World

TABLES: list[str] = []
PROMPTS = "/api/v1/clash-ai-triage/prompts/current"


async def seed(world: World) -> None:
    """Nothing is stored, the prompts are part of the module."""


EMPTY: list[Case] = []
CASES = [Case("the prompts", PROMPTS, check=lambda body: body["system_prompt"] != "")]
