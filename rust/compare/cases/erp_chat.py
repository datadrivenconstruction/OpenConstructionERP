"""Chats: each person reads their own, the newest first, with the number of messages."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_erp_chat_turn_feedback",
    "oe_erp_chat_message",
    "oe_erp_chat_session",
]
SESSIONS = "/api/v1/erp-chat/sessions/"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    sessions = []
    for day, who, title, kind in ((1, "ann", "Beton", None), (2, "ann", "Pläne", "pdf"), (3, "lead", "Fremd", None)):
        sessions.append(
            await world.add(
                "oe_erp_chat_session",
                user_id=world.people[who],
                project_id=world.projects["shared"] if day == 1 else None,
                title=title,
                document_kind=kind,
                document_id="doc-1" if kind else None,
                document_version="v2" if kind else None,
                created_at=at(day),
                updated_at=at(day + 3),
                metadata="{}",
            )
        )
    calls = [{"name": "sum", "input": {"b": 1, "a": [1.5, None, "ü"]}}]
    for minute, role, content in ((1, "user", "Wie viel?"), (2, "assistant", None), (3, "tool", "{}")):
        await world.add(
            "oe_erp_chat_message",
            session_id=sessions[0],
            role=role,
            content=content,
            tool_calls=json.dumps(calls) if role == "assistant" else None,
            tool_results=json.dumps(calls[0]) if role == "tool" else None,
            renderer="table" if role == "tool" else None,
            renderer_data="[1, 2.5]" if role == "tool" else "null",
            tokens_used=minute * 10,
            created_at=at(minute),
        )
    await rated(world, sessions)
    world.objects["chat"] = sessions[0]
    world.objects["other_chat"] = sessions[2]


STATS = "/api/v1/erp-chat/admin/stats/"


async def rated(world: World, sessions: list[str]) -> None:
    """Answers of the last days with their tokens and ratings, in chats of two people."""
    now = datetime.now(UTC) - timedelta(minutes=30)
    for days, chat, prompt, hit, downs, ups in (
        (1, 2, "  Was kostet der Beton für die Decke? " + "Ä" * 120, True, 2, 0),
        (2, 2, "   ", False, 1, 1),
        (3, 1, None, None, 0, 1),
        (40, 1, "alt", True, 1, 0),
    ):
        moment = now - timedelta(days=days)
        if prompt is not None:
            await world.fill(
                "oe_erp_chat_message",
                session_id=sessions[chat],
                role="user",
                content=prompt,
                renderer_data="null",
                created_at=moment - timedelta(seconds=5),
            )
        answer = await world.fill(
            "oe_erp_chat_message",
            session_id=sessions[chat],
            role="assistant",
            renderer_data="null",
            tokens_input=100 * days,
            tokens_output=7,
            cache_hit=hit,
            created_at=moment,
        )
        for rating in [-1] * downs + [1] * ups:
            await world.fill("oe_erp_chat_turn_feedback", message_id=answer, rating=rating, user_id=str(uuid.uuid4()))


EMPTY = [Case("no chats yet", SESSIONS, check=lambda body: body == {"items": [], "total": 0})]
CASES = [
    Case("chats", SESSIONS, check=lambda body: body["total"] == 2),
    Case("chats of a document", SESSIONS + "?document_kind=pdf&document_id=doc-1", check=lambda b: b["total"] == 1),
    Case("chats of half a document", SESSIONS + "?document_kind=pdf", check=lambda body: body["total"] == 2),
    Case("chats of a long kind", SESSIONS + "?document_kind=" + "a" * 33, expect=422, by="python"),
    Case("messages", SESSIONS + "{chat}/messages/", check=lambda body: len(body) == 5),
    Case("messages of another person", SESSIONS + "{other_chat}/messages/", check=lambda body: body == []),
    Case("statistics", STATS, who="admin", check=lambda body: body["total_thumbs_down"] == 3),
    Case("statistics of two days", STATS + "?window_days=2", who="admin", check=lambda b: b["total_messages"] == 1),
    Case(
        "statistics of a year",
        STATS + "?window_days=365",
        who="admin",
        check=lambda b: len(b["daily_breakdown"]) >= 365,
    ),
    Case("statistics, no window", STATS + "?window_days=0", who="admin", expect=422, by="python"),
    Case("statistics, no sign-in", STATS, who=None, expect=401),
    Case("statistics, a manager", STATS, who="lead"),
    Case("statistics, not a manager", STATS, expect=403),
]

CHAT, SAID, RATED = "oe_erp_chat_session", "oe_erp_chat_message", "oe_erp_chat_turn_feedback"
ONE_CHAT = SESSIONS + "{}/"
RATE = "/api/v1/erp-chat/messages/{}/feedback/"
NO_CHAT = "aaaaaaaa-0000-4000-8000-000000000999"
BODY = {"POST " + SESSIONS: {"title": "x"}, RATE.format("{message_id}"): {"rating": 1}}
BASE = {
    "DELETE " + ONE_CHAT.format("{session_id}"): ONE_CHAT.format("{chat}"),
    "POST " + RATE.format("{message_id}"): RATE.format("{answer}"),
}

rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    said = (("answer", "chat", "assistant"), ("question", "chat", "user"), ("far", "other_chat", "assistant"))
    for name, chat, role in said:
        world.objects[name] = await world.add(
            SAID, session_id=world.objects[chat], role=role, content=name, tokens_used=0, created_at=at(9)
        )


def start(name: str, body: dict, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {CHAT}": 1} if expect == 201 else {})
    return Case(name, SESSIONS, method="POST", body=body, expect=expect, **how)


def end(name: str, chat: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, ONE_CHAT.format(chat), method="DELETE", expect=expect, **how)


def rate(name: str, said: str, body: dict, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {RATED}": 1} if expect == 201 else {})
    return Case(name, RATE.format(said), method="POST", body=body, expect=expect, **how)


ALL_OF_CHAT = {f"DELETE {CHAT}": 1, f"DELETE {SAID}": 5}
# Each message that goes is an event the webhook hears.
ALL_OF_CHAT |= {"INSERT oe_integrations_delivery": 5, "UPDATE oe_integrations_delivery": 5}

CASES += [
    start("a chat", {}),
    start("a chat of a project", {"project_id": "{shared}", "title": "Ü", "document_id": "d"}),
    start("a chat of a foreign project", {"project_id": "{foreign}"}, 404),
    start("a chat about a document", {"document_kind": "pdf", "document_id": "d"}, by="python"),
    start("a title that is null", {"title": None}, 422, by="python"),
    end("end a chat", "{chat}", leaves=ALL_OF_CHAT),
    end("end a chat of another person", "{other_chat}", 404),
    end("end an unknown chat", NO_CHAT, 404),
    end("end an unknown chat, German", NO_CHAT, 404, headers={"Accept-Language": "de"}),
    end("ended twice", "{chat}", again=404, leaves=ALL_OF_CHAT),
    rate("thumbs up", "{answer}", {"rating": 1, "comment": " gut "}),
    rate("thumbs down", "{answer}", {"rating": -1}),
    rate("rated twice", "{answer}", {"rating": 1}, again=201),
    rate("rated at once", "{answer}", {"rating": 1}, 0, together=4, statuses=(201,), leaves={f"INSERT {RATED}": 1}),
    rate("rate a question", "{question}", {"rating": 1}, 400),
    rate("rate the answer of another person", "{far}", {"rating": 1}, 404),
    rate("rate nothing", NO_CHAT, {"rating": 1}, 404),
    rate("no rating of zero", "{answer}", {"rating": 0}, 422, by="python"),
]
