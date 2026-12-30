"""Authority submissions: the generated rows."""

from dataclasses import replace

from generated.authority_submission import CASES as WRITTEN
from generated.authority_submission import ROWS
from kit import Case, World, put

ROOT = "/api/v1/authority-submission/"
PROFILE = ROWS["oe_authority_submission_profile"][0]["id"]
SUBMISSIONS = ROOT + "submissions/?project_id={shared}"

TABLES = ["oe_authority_submission_submission", "oe_authority_submission_profile"]


async def seed(world: World) -> None:
    await put(world, ROWS)


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [
    Case("submissions, no rows", SUBMISSIONS),
    Case("a profile, no rows", f"{ROOT}profiles/{PROFILE}/", expect=404, by="python"),
]

CASES = [
    *map(ours, WRITTEN),
    Case("of a profile", f"{SUBMISSIONS}&profile_id={PROFILE}"),
    Case("of a status nobody has", f"{SUBMISSIONS}&status=no_such", check=lambda b: b == []),
    Case("of an empty status", f"{SUBMISSIONS}&status=", check=lambda b: b == []),
]
