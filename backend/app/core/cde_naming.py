# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Container code check hook: CDE asks, a numbering module answers, neither imports the other.

``cde`` calls :func:`check_container_code` whenever a container is created or
its code or ISO parts change. A module that holds a numbering scheme for the
project (design management) registers ONE checker at startup. With no checker
registered, or a checker that says the project pins no scheme, nothing
changes: CDE keeps accepting what it accepted before.

A checker returns a list of violations (``{"code", "field", "value"}``); an
empty list or ``None`` means the code is acceptable. Any violation refuses the
write with 422 and every violation listed, so the client can show each failing
field at once.
"""

from __future__ import annotations

import contextlib
import contextvars
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

from fastapi import HTTPException, status

ContainerCodeChecker = Callable[[Any, uuid.UUID, str, dict[str, Any]], Awaitable[list[dict[str, Any]] | None]]

ContainerCodeGoverns = Callable[[Any, uuid.UUID], Awaitable[bool]]

_CHECKERS: dict[str, ContainerCodeChecker] = {}
#: Checkers that own the project's container codes when their predicate says so.
_GOVERNS: dict[str, ContainerCodeGoverns] = {}
#: Checkers that stand aside while another checker governs the project.
_DEFERS: set[str] = set()


def register_container_code_checker(
    name: str,
    checker: ContainerCodeChecker,
    *,
    governs: ContainerCodeGoverns | None = None,
    defers: bool = False,
) -> None:
    """Register (or replace, by name) a checker.

    ``governs`` says whether this checker owns a project's codes (a pinned drawing
    numbering scheme). A ``defers`` checker (the document naming mask) is skipped
    for a project another checker governs, so two schemes never both bind one code.
    """
    _CHECKERS[name] = checker
    _GOVERNS.pop(name, None)
    _DEFERS.discard(name)
    if governs is not None:
        _GOVERNS[name] = governs
    if defers:
        _DEFERS.add(name)


def unregister_container_code_checker(name: str) -> None:
    _CHECKERS.pop(name, None)
    _GOVERNS.pop(name, None)
    _DEFERS.discard(name)


#: Metadata keys only server code may set on a container (a module marking a
#: container as its own). A client that sends one has it dropped.
_SERVER_KEYS: set[str] = set()
_SERVER_WRITE: contextvars.ContextVar[bool] = contextvars.ContextVar("cde_server_write", default=False)


def register_server_metadata_key(key: str) -> None:
    """Reserve a container metadata key for server code."""
    _SERVER_KEYS.add(key)


@contextlib.contextmanager
def server_write() -> Iterator[None]:
    """A module writing a container it owns: its code is not a drawing number and reserved keys are kept.

    Entered by server code only; nothing in a request can turn it on.
    """
    token = _SERVER_WRITE.set(True)
    try:
        yield
    finally:
        _SERVER_WRITE.reset(token)


def client_metadata(metadata: Any) -> Any:
    """``metadata`` as a client may set it: reserved keys dropped unless a module is writing."""
    if _SERVER_WRITE.get() or not isinstance(metadata, dict) or not (_SERVER_KEYS & metadata.keys()):
        return metadata
    return {k: v for k, v in metadata.items() if k not in _SERVER_KEYS}


async def check_container_code(session: Any, project_id: uuid.UUID, code: str, parts: dict[str, Any]) -> None:
    """Refuse a container code a registered checker rejects; raise 422 with every violation."""
    if _SERVER_WRITE.get():
        return
    violations: list[dict[str, Any]] = []
    governed: bool | None = None
    for name, checker in list(_CHECKERS.items()):
        if name in _DEFERS:
            if governed is None:
                governed = await _governed(session, project_id, exclude=name)
            if governed:
                continue
        found = await checker(session, project_id, code, parts)
        if found:
            violations.extend(found)
    if violations:
        detail: dict[str, Any] = {
            "code": "numbering_invalid",
            "message_key": "design.errors.numbering_invalid",
            "message": f"Container code {code!r} does not match the project's numbering scheme",
            "violations": violations,
        }
        suggestion = next((v["suggestion"] for v in violations if v.get("suggestion")), None)
        if suggestion:
            detail["suggestion"] = suggestion
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


async def _governed(session: Any, project_id: uuid.UUID, *, exclude: str) -> bool:
    for name, predicate in list(_GOVERNS.items()):
        if name != exclude and name in _CHECKERS and await predicate(session, project_id):
            return True
    return False


# ── document file names ──────────────────────────────────────────────────
#
# Upload, revision, sheet split, resumable completion and rename all ask the same two
# questions here: may this name be stored, and what to record once it is. ``documents``
# and ``resumable_uploads`` sit below ``cde`` in the dependency order, so they call core
# and the CDE registers the one evaluator that answers.

#: ``(session, project_id, filename, folder_id, file_kind) -> verdict | None``. A verdict is
#: ``{"valid", "mode", "violations", "parts", "suggestion", "source"}``; ``None``: no mask applies.
DocumentNameEvaluator = Callable[[Any, uuid.UUID, str, uuid.UUID | None, str], Awaitable[dict[str, Any] | None]]
#: ``(session, project_id, file_kind, file_id, filename, verdict) -> None``.
DocumentNameRecorder = Callable[[Any, uuid.UUID, str, str, str, dict[str, Any]], Awaitable[None]]

_NAME_EVALUATORS: dict[str, tuple[DocumentNameEvaluator, DocumentNameRecorder]] = {}


def register_document_name_checker(name: str, evaluate: DocumentNameEvaluator, record: DocumentNameRecorder) -> None:
    """Register (or replace, by name) the evaluator of document file names."""
    _NAME_EVALUATORS[name] = (evaluate, record)


def unregister_document_name_checker(name: str) -> None:
    _NAME_EVALUATORS.pop(name, None)


async def evaluate_document_name(
    session: Any,
    project_id: uuid.UUID,
    filename: str,
    *,
    folder_id: uuid.UUID | None = None,
    file_kind: str = "document",
) -> dict[str, Any] | None:
    """The verdict on a file name without acting on it; ``None`` when no mask applies."""
    for evaluate, _record in list(_NAME_EVALUATORS.values()):
        verdict = await evaluate(session, project_id, filename, folder_id, file_kind)
        if verdict is not None:
            return verdict
    return None


def naming_refusal(filename: str, verdict: dict[str, Any]) -> HTTPException:
    """The 422 a blocked name gets: every failing field and a suggested name."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "code": "naming_mask_invalid",
            "message_key": "cde.naming.errors.invalid",
            "message": f"File name {filename!r} does not match the naming mask",
            "params": {"filename": filename},
            "filename": filename,
            "violations": verdict.get("violations") or [],
            "parts": verdict.get("parts") or [],
            "suggestion": verdict.get("suggestion"),
            "source": verdict.get("source"),
        },
    )


async def check_document_name(
    session: Any,
    project_id: uuid.UUID,
    filename: str,
    *,
    folder_id: uuid.UUID | None = None,
    file_kind: str = "document",
) -> dict[str, Any] | None:
    """Refuse a file name the project's mask blocks; call before the bytes are stored.

    Returns the verdict (``None`` when no mask applies) for :func:`record_document_name`
    once the record exists.
    """
    verdict = await evaluate_document_name(session, project_id, filename, folder_id=folder_id, file_kind=file_kind)
    if verdict is not None and not verdict.get("valid") and verdict.get("mode") == "block":
        raise naming_refusal(filename, verdict)
    return verdict


async def record_document_name(
    session: Any,
    project_id: uuid.UUID,
    file_kind: str,
    file_id: Any,
    filename: str,
    verdict: dict[str, Any] | None,
) -> None:
    """Record a let-through name the mask flagged (warn mode), or clear an old flag once it fits."""
    if verdict is None:
        return
    for _evaluate, record in list(_NAME_EVALUATORS.values()):
        await record(session, project_id, file_kind, str(file_id), filename, verdict)


__all__ = [
    "ContainerCodeChecker",
    "ContainerCodeGoverns",
    "DocumentNameEvaluator",
    "DocumentNameRecorder",
    "check_container_code",
    "check_document_name",
    "evaluate_document_name",
    "naming_refusal",
    "record_document_name",
    "register_document_name_checker",
    "unregister_document_name_checker",
    "client_metadata",
    "register_server_metadata_key",
    "server_write",
    "register_container_code_checker",
    "unregister_container_code_checker",
]
