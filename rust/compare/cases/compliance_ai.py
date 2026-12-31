"""Rules in plain language: whether the module is there."""

from kit import Case, World

TABLES: list[str] = []


async def seed(world: World) -> None:
    """There is nothing to seed."""


EMPTY: list[Case] = []
CASES = [
    Case(
        "the module is there",
        "/api/v1/compliance-ai/_health",
        check=lambda body: body["module"] == "oe_compliance_ai" and body["status"] == "healthy",
    ),
    Case("the module is there, for a guest", "/api/v1/compliance-ai/_health", who=None, by="python"),
]
