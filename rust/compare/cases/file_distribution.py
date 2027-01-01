"""Distribution lists and subscriptions: each caller sees their own, and what a project shares."""

from datetime import UTC, datetime, timedelta

from kit import Case, Reader, World

TABLES = ["oe_file_distribution_member", "oe_file_distribution_list", "oe_file_distribution_subscription"]
ROOT = "/api/v1/file-distribution/"
LISTS, SUBSCRIPTIONS = ROOT + "lists/", ROOT + "subscriptions/"
SHARED = "?project_id={shared}"


async def seed(world: World) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    lists = (
        ("ann", None, False, "Zeta own"),
        ("ann", "shared", False, "alpha in the project"),
        ("ben", "shared", True, "Mitte shared by another"),
        ("ben", "shared", False, "private of another"),
        ("ben", None, False, "of another, no project"),
    )
    for i, (who, project, shared, name) in enumerate(lists):
        found = await world.add(
            "oe_file_distribution_list",
            owner_id=world.people[who],
            project_id=None if project is None else world.projects[project],
            name=name,
            description=None if i else "Über",
            is_shared=shared,
            created_at=start + timedelta(days=i),
        )
        world.objects[f"fd_list{i}"] = found
        for j in range(i % 3):
            world.objects[f"fd_member{i}_{j}"] = await world.add(
                "oe_file_distribution_member",
                list_id=found,
                email=f"m{j}@example.com",
                display_name=None if j else "Jö",
                role="cc" if j else None,
                created_at=start + timedelta(days=i, seconds=j),
            )
    for i, (who, kind) in enumerate((("ann", "drawing"), ("ann", "bim"), ("ben", "drawing"))):
        world.objects[f"fd_sub{i}"] = await world.add(
            "oe_file_distribution_subscription",
            project_id=world.projects["shared"],
            file_kind=kind,
            subscriber_email=f"{who}@example.com",
            subscriber_user_id=world.people[who],
            notify_on='["upload", "version"]' if i else "[]",
            active=bool(i % 2),
            created_at=start + timedelta(days=i),
        )
    world.objects["fd_sub_external"] = await world.add(
        "oe_file_distribution_subscription",
        project_id=world.projects["shared"],
        file_kind="report",
        subscriber_email="outside@example.com",
        subscriber_user_id=None,
        notify_on="[]",
        active=True,
        created_at=start,
    )


def total(wanted: int) -> object:
    return lambda body: body["total"] == wanted and len(body["items"]) == wanted


EMPTY = [Case("no lists", LISTS, check=total(0)), Case("no subscriptions", SUBSCRIPTIONS, check=total(0))]
CASES = [
    Case("own lists of no project", LISTS, check=total(1)),
    Case("lists of a project", LISTS + SHARED, check=total(3)),
    Case("lists of another caller", LISTS + SHARED, who="ben", check=total(3)),
    Case("lists, foreign", LISTS + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("subscriptions", SUBSCRIPTIONS, check=total(2)),
    Case("subscriptions of a project", SUBSCRIPTIONS + SHARED, check=total(2)),
    Case("subscriptions of nobody", SUBSCRIPTIONS, who="admin", check=total(0)),
]

L, M, S = TABLES[1], TABLES[0], TABLES[2]
NOBODY = "00000000-0000-4000-8000-000000000000"


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


ONE, TWO = LISTS + "{fd_list1}/", LISTS + "{fd_list2}/"
MEMBERS_OF_ONE = ONE + "members/"
NEW = {"email": "New.Person@Example.COM", "display_name": " Ü ", "role": "fyi"}
CHANGED = {f"UPDATE {L}": 1}
# A list and a subscription are changed by their owner alone, an administrator too is refused.
READERS = dict.fromkeys(
    (
        "PATCH " + LISTS + "{list_id}/",
        "DELETE " + LISTS + "{list_id}/",
        "POST " + LISTS + "{list_id}/members/",
        "DELETE " + LISTS + "{list_id}/members/{member_id}/",
        "DELETE " + SUBSCRIPTIONS + "{subscription_id}/",
    ),
    Reader(("ann",), refused=404, admin=False),
)
ADDED = {f"INSERT {M}": 1}

CASES += [
    write("PATCH", "rename a list", ONE, {"name": "Neu"}, leaves=CHANGED),
    write("PATCH", "share and describe", ONE, {"is_shared": True, "description": "Für alle"}, leaves=CHANGED),
    write("PATCH", "clear a description", LISTS + "{fd_list0}/", {"description": None}, leaves=CHANGED),
    write("PATCH", "change nothing", ONE, {}),
    write("PATCH", "the same name", ONE, {"name": "alpha in the project"}),
    write("PATCH", "the owner renames a shared list", TWO, {"name": "x"}, leaves=CHANGED, who="ben"),
    refused("PATCH", "rename a list of another", TWO, {"name": "x"}, 404),
    refused("PATCH", "rename as viewer", ONE, {"name": "x"}, 403, who="viewer"),
    refused("PATCH", "rename from outside", ONE, {"name": "x"}, 404, who="stranger"),
    refused("PATCH", "no name", ONE, {"name": None}, 500),
    refused("PATCH", "empty name", ONE, {"name": ""}, 422),
    refused("PATCH", "rename nothing", LISTS + NOBODY + "/", {"name": "x"}, 404),
    write("POST", "add a member", MEMBERS_OF_ONE, NEW, 201, leaves=ADDED),
    write("POST", "add a bare member", MEMBERS_OF_ONE, {"email": "a_b+c@sub.example.org"}, 201, leaves=ADDED),
    write("POST", "add a member twice", MEMBERS_OF_ONE, NEW, 201, again=409, leaves=ADDED),
    write("POST", "add a member at once", MEMBERS_OF_ONE, NEW, 201, together=3, statuses=(201, 409), leaves=ADDED),
    refused("POST", "a member of the list already", MEMBERS_OF_ONE, {"email": "M0@example.com"}, 409),
    refused("POST", "no address", MEMBERS_OF_ONE, {"email": "nobody"}, 422),
    refused("POST", "a reserved address", MEMBERS_OF_ONE, {"email": "a@host.local"}, 422),
    write(
        "POST",
        "an address of other letters",
        MEMBERS_OF_ONE,
        {"email": "jö@example.com"},
        201,
        by="python",
        leaves=ADDED,
    ),
    refused("POST", "add to a list of another", TWO + "members/", NEW, 404),
    refused("POST", "add as viewer", MEMBERS_OF_ONE, NEW, 403, who="viewer"),
    write(
        "DELETE",
        "remove a member",
        MEMBERS_OF_ONE + "{fd_member1_0}/",
        expect=204,
        again=404,
        leaves={f"DELETE {M}": 1},
    ),
    refused("DELETE", "remove a member of another list", MEMBERS_OF_ONE + "{fd_member2_0}/", None, 404),
    refused("DELETE", "remove from a list of another", TWO + "members/{fd_member2_0}/", None, 404),
    refused("DELETE", "remove as viewer", MEMBERS_OF_ONE + "{fd_member1_0}/", None, 403, who="viewer"),
    write("DELETE", "delete a list", ONE, expect=204, again=404, leaves={f"DELETE {L}": 1, f"DELETE {M}": 1}),
    refused("DELETE", "delete a list of another", TWO, None, 404),
    refused("DELETE", "delete a list as viewer", ONE, None, 403, who="viewer"),
    refused("DELETE", "delete a list from outside", ONE, None, 404, who="stranger"),
    write("DELETE", "unsubscribe", SUBSCRIPTIONS + "{fd_sub0}/", expect=204, again=404, leaves={f"DELETE {S}": 1}),
    write(
        "DELETE", "drop an outside address", SUBSCRIPTIONS + "{fd_sub_external}/", expect=204, leaves={f"DELETE {S}": 1}
    ),
    refused("DELETE", "unsubscribe another", SUBSCRIPTIONS + "{fd_sub2}/", None, 404),
    refused("DELETE", "unsubscribe from outside", SUBSCRIPTIONS + "{fd_sub_external}/", None, 404, who="stranger"),
    refused("DELETE", "unsubscribe nothing", SUBSCRIPTIONS + NOBODY + "/", None, 404),
]
