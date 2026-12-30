"""Chats: each person reads their own, the newest first, with the number of messages."""

import json
from datetime import UTC, datetime

from kit import Case, World

TABLES = [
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
    world.objects["chat"] = sessions[0]
    world.objects["other_chat"] = sessions[2]


EMPTY = [Case("no chats yet", SESSIONS, check=lambda body: body == {"items": [], "total": 0})]
CASES = [
    Case("chats", SESSIONS, check=lambda body: body["total"] == 2),
    Case("chats of a document", SESSIONS + "?document_kind=pdf&document_id=doc-1", check=lambda b: b["total"] == 1),
    Case("chats of half a document", SESSIONS + "?document_kind=pdf", check=lambda body: body["total"] == 2),
    Case("chats of a long kind", SESSIONS + "?document_kind=" + "a" * 33, expect=422, by="python"),
    Case("messages", SESSIONS + "{chat}/messages/", check=lambda body: len(body) == 3),
    Case("messages of another person", SESSIONS + "{other_chat}/messages/", check=lambda body: body == []),
]
