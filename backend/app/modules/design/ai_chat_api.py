"""AI chat for the design editor: one ``ddc-web-bridge/1`` envelope in, one reply envelope out.

The editor never holds a key or a provider address. It hands its conversation (messages with text,
image, tool_call and tool_result parts, plus its tool schema) to the ERP, which runs it with the
person's own AI settings and answers in the shape the editor's ``host_bridge.decode_chat`` reads.
Provider failures come back as ``{bridge, error: {kind, message}}`` with HTTP 200, so the editor
sees the provider's verdict and not a transport error; the ERP's own refusals keep their status.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.core.rate_limiter import RateLimiter
from app.dependencies import SessionDep

from .auth import PrincipalDep, require_project

logger = logging.getLogger(__name__)
router = APIRouter()

BRIDGE = "ddc-web-bridge/1"
MAX_BODY_BYTES = 2 * 1024 * 1024
#: The editor refuses a reply with more calls than this or larger arguments (crates/ai limits.rs).
MAX_CALLS_PER_STEP = 256
MAX_TOOL_ARGS_BYTES = 1024 * 1024
MAX_OUTPUT_TOKENS = 32_000
# In-memory, per process: the effective limit is this times the worker count (no shared limiter in core).
chat_limiter = RateLimiter(max_requests=20, window_seconds=60)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
_CONTEXT_WORDS = ("context length", "context window", "maximum context", "too many tokens", "prompt is too long")


def _say(key: str) -> str:
    """A user-facing chat message in the request's language."""
    from app.core.i18n import get_locale
    from app.core.validation.messages import translate

    return translate(f"design_ai_chat.{key}", locale=get_locale())


def mask_secret(text: str, secret: str) -> str:
    """Replace the key and any prefix of it (8+ chars) that a provider may have echoed or cut."""
    if not secret:
        return text
    for n in range(len(secret), 7, -1):
        text = text.replace(secret[:n], "***")
    return text


class ChatError(Exception):
    """A provider outcome the editor knows by ``kind`` (host_bridge.rs ``error_of``)."""

    def __init__(self, kind: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.kind = kind
        self.extra = extra

    def envelope(self, secret: str = "") -> dict[str, Any]:
        # Some providers echo the key they refused; mask before truncating so a cut cannot leave a prefix.
        message = mask_secret(str(self), secret)
        return {"bridge": BRIDGE, "error": {"kind": self.kind, "message": message[:500], **self.extra}}


# ── Translation: bridge envelope -> provider request ────────────────────────


def _text(parts: list[dict]) -> str:
    return "\n".join(str(p.get("text") or "") for p in parts if p.get("type") == "text")


def _data_url(img: dict) -> str:
    return f"data:{img.get('mime') or 'image/png'};base64,{img.get('data_b64') or ''}"


def to_openai(envelope: dict) -> tuple[list[dict], list[dict]]:
    """Messages and tools in the OpenAI chat-completions shape."""
    out: list[dict] = []
    for m in envelope.get("messages") or []:
        role = m.get("role")
        parts = [p for p in m.get("parts") or [] if isinstance(p, dict)]
        if role == "system":
            out.append({"role": "system", "content": _text(parts)})
            continue
        result_images: list[dict] = []
        for p in parts:
            if p.get("type") == "tool_result":
                content = str(p.get("content") or "")
                out.append({"role": "tool", "tool_call_id": str(p.get("id")), "content": content or "(empty)"})
                result_images += [i for i in p.get("images") or [] if isinstance(i, dict)]
        if role == "assistant":
            calls = [
                {
                    "id": str(p.get("id")),
                    "type": "function",
                    "function": {"name": str(p.get("name")), "arguments": json.dumps(p.get("args") or {})},
                }
                for p in parts
                if p.get("type") == "tool_call"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": _text(parts) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        elif role != "tool" or any(p.get("type") in ("text", "image") for p in parts):
            content: list[dict] = []
            for p in parts:
                if p.get("type") == "text":
                    content.append({"type": "text", "text": str(p.get("text") or "")})
                elif p.get("type") == "image":
                    content.append({"type": "image_url", "image_url": {"url": _data_url(p)}})
            if content:
                only_text = all(c["type"] == "text" for c in content)
                out.append({"role": "user", "content": _text(parts) if only_text else content})
        if result_images:
            # Tool messages carry text only; their images follow as the person's turn.
            out.append(
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": _data_url(i)}} for i in result_images],
                }
            )
    tools = [
        {
            "type": "function",
            "function": {
                "name": str(t.get("name")),
                "description": str(t.get("description") or ""),
                "parameters": t.get("input_schema") or {"type": "object"},
            },
        }
        for t in envelope.get("tools") or []
        if isinstance(t, dict) and t.get("name")
    ]
    return out, tools


def _anthropic_image(img: dict) -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": img.get("mime") or "image/png", "data": img.get("data_b64") or ""},
    }


def to_anthropic(envelope: dict) -> tuple[str, list[dict], list[dict]]:
    """System prompt, messages and tools in the Anthropic Messages shape (consecutive turns merged)."""
    system: list[str] = []
    out: list[dict] = []
    for m in envelope.get("messages") or []:
        parts = [p for p in m.get("parts") or [] if isinstance(p, dict)]
        if m.get("role") == "system":
            system.append(_text(parts))
            continue
        role = "assistant" if m.get("role") == "assistant" else "user"
        blocks: list[dict] = []
        for p in parts:
            kind = p.get("type")
            if kind == "text" and p.get("text"):
                blocks.append({"type": "text", "text": str(p["text"])})
            elif kind == "image":
                blocks.append(_anthropic_image(p))
            elif kind == "tool_call":
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(p.get("id")),
                        "name": str(p.get("name")),
                        "input": p.get("args") or {},
                    }
                )
            elif kind == "tool_result":
                inner: list[dict] = [{"type": "text", "text": str(p.get("content") or "(empty)")}]
                inner += [_anthropic_image(i) for i in p.get("images") or [] if isinstance(i, dict)]
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": str(p.get("id")),
                        "content": inner,
                        "is_error": bool(p.get("is_error")),
                    }
                )
        if not blocks:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += blocks
        else:
            out.append({"role": role, "content": blocks})
    tools = [
        {
            "name": str(t.get("name")),
            "description": str(t.get("description") or ""),
            "input_schema": t.get("input_schema") or {"type": "object"},
        }
        for t in envelope.get("tools") or []
        if isinstance(t, dict) and t.get("name")
    ]
    return "\n\n".join(s for s in system if s), out, tools


# ── Provider reply -> bridge reply ──────────────────────────────────────────


def _calls(raw: list[tuple[str, str, Any]]) -> list[dict]:
    calls: list[dict] = []
    seen: set[str] = set()
    for cid, name, args in raw:
        if not cid or not name or cid in seen or len(calls) >= MAX_CALLS_PER_STEP:
            continue
        if len(json.dumps(args)) > MAX_TOOL_ARGS_BYTES:
            logger.warning("design ai chat: dropped a tool call over the argument size limit")
            continue
        seen.add(cid)
        calls.append({"id": cid, "name": name, "args": args})
    return calls


def from_openai(data: dict) -> dict:
    choice = (data.get("choices") or [{}])[0] or {}
    msg = choice.get("message") or {}
    raw = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except (TypeError, ValueError):
            args = {}
        raw.append((str(c.get("id") or uuid.uuid4().hex), str(fn.get("name") or ""), args))
    calls = _calls(raw)
    content = msg.get("content")
    text = content if isinstance(content, str) else _text([p for p in content or [] if isinstance(p, dict)])
    usage = data.get("usage") or {}
    finish = "tool_calls" if calls else "length" if choice.get("finish_reason") == "length" else "stop"
    return {
        "bridge": BRIDGE,
        "text": text or "",
        "tool_calls": calls,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        },
        "finish": finish,
    }


def from_anthropic(data: dict) -> dict:
    blocks = [b for b in data.get("content") or [] if isinstance(b, dict)]
    calls = _calls(
        [
            (str(b.get("id") or ""), str(b.get("name") or ""), b.get("input") or {})
            for b in blocks
            if b.get("type") == "tool_use"
        ]
    )
    usage = data.get("usage") or {}
    finish = "tool_calls" if calls else "length" if data.get("stop_reason") == "max_tokens" else "stop"
    return {
        "bridge": BRIDGE,
        "text": "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text"),
        "tool_calls": calls,
        "usage": {
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
        },
        "finish": finish,
    }


# ── Provider call ───────────────────────────────────────────────────────────


def _error_from_status(exc: httpx.HTTPStatusError, provider: str, model: str, secret: str = "") -> ChatError:
    from app.modules.ai.ai_client import _http_error_detail, _is_tools_rejection

    code = exc.response.status_code
    detail = mask_secret(_http_error_detail(exc.response), secret)[:300]
    low = detail.lower()
    if code in (401, 403):
        return ChatError("auth", f"{provider} refused the key saved in the ERP AI settings: {detail}")
    if code == 429:
        try:
            retry = int(float(exc.response.headers.get("retry-after", "")))
        except ValueError:
            retry = None
        return ChatError(
            "rate_limited", f"{provider} rate limit reached", **({"retry_after_s": retry} if retry is not None else {})
        )
    if code == 413 or any(w in low for w in _CONTEXT_WORDS):
        return ChatError("context_too_long", detail or "the conversation is too long for this model")
    if _is_tools_rejection(code, detail):
        return ChatError("no_tools", f'model "{model}" at {provider} does not take tools')
    if code == 404:
        return ChatError(
            "blocked", f'Model "{model}" is not available at {provider}; choose another one in the ERP AI settings.'
        )
    return ChatError("http", detail or f"{provider} answered HTTP {code}", status=code)


async def call_provider(provider: str, api_key: str, model: str | None, envelope: dict) -> tuple[dict, str]:
    """Run one envelope; returns (reply envelope, model id used). Raises :class:`ChatError`."""
    from app.core.url_safety import UnsafeUrlError
    from app.modules.ai.ai_client import (
        _OPENAI_COMPAT_CONFIG,
        _post_openai_compat,
        default_model_for,
        effective_ai_timeout,
        resolve_anthropic_model,
    )

    max_tokens = max(1, min(int(envelope.get("max_output_tokens") or 4096), MAX_OUTPUT_TOKENS))
    temperature = envelope.get("temperature")
    temperature = (
        float(temperature) if isinstance(temperature, int | float) and not isinstance(temperature, bool) else None
    )
    timeout = effective_ai_timeout()
    used = resolve_anthropic_model(model) if provider == "anthropic" else (model or default_model_for(provider))
    try:
        if provider == "anthropic":
            system, messages, tools = to_anthropic(envelope)
            payload: dict[str, Any] = {"model": used, "max_tokens": max_tokens, "messages": messages}
            if system:
                payload["system"] = system
            if tools:
                payload["tools"] = tools
            if temperature is not None:
                payload["temperature"] = temperature
            headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
            async with httpx.AsyncClient() as client:
                resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload, timeout=timeout)
                resp.raise_for_status()
                return from_anthropic(resp.json()), used
        messages, tools = to_openai(envelope)
        if provider == "openai":
            payload = {"model": used, "max_tokens": max_tokens, "messages": messages}
            if tools:
                payload["tools"] = tools
            if temperature is not None:
                payload["temperature"] = temperature
            async with httpx.AsyncClient() as client:
                resp = await client.post(
                    OPENAI_URL, headers={"Authorization": f"Bearer {api_key}"}, json=payload, timeout=timeout
                )
                resp.raise_for_status()
                return from_openai(resp.json()), used
        if provider in _OPENAI_COMPAT_CONFIG:
            data = await _post_openai_compat(
                provider,
                api_key,
                messages,
                model=used,
                max_tokens=max_tokens,
                tools=tools or None,
                timeout=timeout,
                temperature=temperature,
            )
            return from_openai(data), used
    except httpx.HTTPStatusError as exc:
        raise _error_from_status(exc, provider, used, api_key) from None
    except httpx.TimeoutException:
        raise ChatError("network", f"{provider} did not answer within {int(timeout)} s") from None
    except httpx.TransportError as exc:
        raise ChatError("network", f"{provider} is unreachable ({type(exc).__name__})") from None
    except UnsafeUrlError as exc:
        raise ChatError("blocked", str(exc)) from None
    raise ChatError(
        "no_tools", f"{provider} has no tool calling in the ERP; choose another provider in the AI settings"
    )


async def available_models(provider: str, api_key: str, model: str | None) -> list[str]:
    """What the person can pick: the ERP's model first, then the provider's list when it has one."""
    from app.modules.ai.ai_client import default_model_for, list_provider_models

    current = model or default_model_for(provider)
    try:
        listed = await list_provider_models(provider, api_key)
    except (httpx.HTTPError, ValueError):
        listed = []
    return [current, *[m for m in listed if m != current]] if current else listed


# ── Endpoint ────────────────────────────────────────────────────────────────


@router.post("/projects/{project_id}/ai/chat", response_model=None)
async def ai_chat(
    project_id: uuid.UUID, request: Request, principal: PrincipalDep, session: SessionDep
) -> JSONResponse:
    """Answer one editor envelope (``op`` chat or models) with the person's ERP AI settings."""
    await require_project(principal, project_id, session)
    if principal.via_link:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The AI chat runs only for people signed in to the ERP")
    too_big = JSONResponse(ChatError("http", "request over 2 MB", status=413).envelope(), status_code=413)
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return too_big
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            return too_big
    allowed, _ = chat_limiter.is_allowed(f"design-ai:{principal.user_id}")
    if not allowed:
        err = ChatError("rate_limited", _say("rate_limited"), retry_after_s=60)
        return JSONResponse(err.envelope(), status_code=429, headers={"Retry-After": "60"})
    try:
        envelope = json.loads(raw)
    except ValueError:
        envelope = None
    if (
        not isinstance(envelope, dict)
        or envelope.get("bridge") != BRIDGE
        or envelope.get("op") not in ("chat", "models")
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"expected a {BRIDGE} envelope with op chat or models"
        )
    limit = envelope.get("max_output_tokens")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"max_output_tokens must be a whole number from 1 to {MAX_OUTPUT_TOKENS} (larger values are capped)",
        )

    from .brief_api import resolve_ai

    resolved = await resolve_ai(session, principal.user_id, editor=True)
    if resolved is None:
        return JSONResponse(ChatError("blocked", _say("not_configured")).envelope())
    provider, api_key, model = resolved
    if envelope["op"] == "models":
        return JSONResponse({"bridge": BRIDGE, "models": await available_models(provider, api_key, model)})

    started = time.monotonic()
    outcome, usage, used = "ok", {"input_tokens": 0, "output_tokens": 0}, model or ""
    try:
        reply, used = await call_provider(provider, api_key, model, envelope)
        usage = reply["usage"]
    except ChatError as exc:
        if exc.kind == "auth":
            # The provider's wording (key masked) stays in the log; the person reads their own language.
            logger.info("design ai chat: provider refused the saved key: %s", mask_secret(str(exc), api_key)[:300])
            exc = ChatError(exc.kind, _say("key_refused"))
        if exc.kind == "rate_limited":
            # The provider's quota (the server key's, for most people): say what to do, in their language.
            exc = ChatError(exc.kind, _say("provider_limit"), **exc.extra)
        reply, outcome = exc.envelope(api_key), exc.kind
    duration_ms = int((time.monotonic() - started) * 1000)
    # Who, where, which model and how much: never the conversation or the key.
    details = {"provider": provider, "model": used, "outcome": outcome, "duration_ms": duration_ms, **usage}
    logger.info(
        "design ai chat user=%s project=%s provider=%s model=%s outcome=%s in=%s out=%s ms=%s",
        principal.user_id,
        project_id,
        provider,
        used,
        outcome,
        usage["input_tokens"],
        usage["output_tokens"],
        duration_ms,
    )
    try:
        from app.core.audit import audit_log

        await audit_log(
            session,
            action="ai_chat",
            entity_type="design_project",
            entity_id=str(project_id),
            user_id=str(principal.user_id),
            details=details,
        )
    except Exception:
        logger.warning("design ai chat: audit entry not written", exc_info=True)
    return JSONResponse(reply)
