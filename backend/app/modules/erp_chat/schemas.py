# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠ERP Chat Pydantic schemas - request/response models."""

import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: A BCP-47-like language tag as the UI sends it: "de", "pt-BR", "fil", "zh-Hant-TW".
_LOCALE_TAG = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*")
MAX_LOCALE_LENGTH = 16
MAX_ROUTE_LENGTH = 200
#: Palette action ids the browser can run, e.g. "boq.new" or "nav./finance".
_ACTION_ID = re.compile(r"[a-z0-9][a-z0-9._/:-]{0,63}")
MAX_CLIENT_ACTIONS = 120
#: Module slug a page registers with the chat, e.g. "pdf_takeoff".
_MODULE_SLUG = re.compile(r"[a-z][a-z0-9_]{0,39}")
#: Live page state: key count, list length and text length are capped, nested values dropped.
MAX_STATE_KEYS = 16
MAX_STATE_LIST = 25
MAX_STATE_TEXT = 200

#: The kinds of document a chat can be bound to; each has a context provider.
DOCUMENT_KINDS: tuple[str, ...] = ("pdf", "dwg", "bim", "boq", "document", "bid_package", "change_order")
MAX_DOCUMENT_ID_LENGTH = 64
MAX_SELECTION = 50


class ChatDocumentContext(BaseModel):
    """The document open next to the chat: what it is, where the person is in it, what is selected.

    Like the rest of the client context this is a hint, never a reason to refuse a
    message: an unknown kind or a malformed value drops the whole block. The server
    checks the person's access to the document before the model sees any of it.
    """

    kind: str
    id: str = Field(..., min_length=1, max_length=MAX_DOCUMENT_ID_LENGTH)
    version: str | None = Field(default=None, max_length=32)
    page: int | None = Field(default=None, ge=1, le=100000)
    selection: list[str] = Field(default_factory=list, description="Ids of the selected elements, shapes or rows.")
    calibration: dict[str, Any] | None = Field(
        default=None, description="Scale state of the drawing: {scale, unit, source, calibrated}."
    )

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        if value not in DOCUMENT_KINDS:
            raise ValueError("unknown document kind")
        return value

    @field_validator("selection", mode="before")
    @classmethod
    def _cut_selection(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        ids = [str(v)[:MAX_DOCUMENT_ID_LENGTH] for v in value if isinstance(v, str | int) and not isinstance(v, bool)]
        return ids[:MAX_SELECTION]

    @field_validator("calibration", mode="before")
    @classmethod
    def _small_calibration(cls, value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        keep = {k: v for k, v in value.items() if k in {"scale", "unit", "source", "calibrated"}}
        return {k: v for k, v in keep.items() if isinstance(v, str | int | float | bool)} or None


#: A selected region: kinds, coordinate spaces and caps (polygon points, snapshot size, text).
REGION_KINDS: tuple[str, ...] = ("pdf", "dwg", "bim", "screen")
#: A BIM region is drawn on the screen; what it means is the element set picked in the viewer.
REGION_SPACES: dict[str, str] = {"pdf": "pdf_pt", "dwg": "dwg_world", "bim": "css_px", "screen": "css_px"}
MAX_REGION_POINTS = 200
MAX_REGION_ELEMENTS = 5000
MAX_SNAPSHOT_B64 = 820_000  # about 600 KB of image
MAX_REGION_TEXT = 4000
_B64 = re.compile(r"[A-Za-z0-9+/=]+")


class ChatRegion(BaseModel):
    """The part of a drawing or screen the person selected; the turn's answer is about it only.

    Coordinates are in the space of ``kind``: PDF points of one page, DWG world units, or CSS
    pixels of the screen. A malformed region drops, it never refuses the message.
    """

    kind: str
    doc_id: str | None = Field(default=None, max_length=MAX_DOCUMENT_ID_LENGTH)
    page: int | None = Field(default=None, ge=1, le=100000)
    space: str
    bbox: tuple[float, float, float, float]
    polygon: list[tuple[float, float]] | None = None
    snapshot_png: str | None = None
    snapshot_mime: Literal["image/png", "image/jpeg"] = "image/png"
    text: str | None = None
    #: BIM elements inside the region, as the viewer picked them; capped, duplicates dropped.
    element_ids: list[str] | None = None

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        if value not in REGION_KINDS:
            raise ValueError("unknown region kind")
        return value

    @field_validator("bbox", mode="after")
    @classmethod
    def _ordered_bbox(cls, value: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = value
        if not all(v == v and abs(v) < 1e12 for v in value):
            raise ValueError("bbox must be finite")
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            raise ValueError("empty bbox")
        return value

    @field_validator("polygon", mode="before")
    @classmethod
    def _cap_polygon(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return None
        pts = []
        for p in value:
            if isinstance(p, dict):
                p = (p.get("x"), p.get("y"))
            if isinstance(p, list | tuple) and len(p) == 2 and all(isinstance(v, int | float) for v in p):
                pts.append((float(p[0]), float(p[1])))
        if len(pts) < 3:
            return None
        if len(pts) > MAX_REGION_POINTS:
            step = len(pts) / MAX_REGION_POINTS
            pts = [pts[int(i * step)] for i in range(MAX_REGION_POINTS)]
        return pts

    @field_validator("snapshot_png", mode="before")
    @classmethod
    def _small_snapshot(cls, value: Any) -> str | None:
        if not isinstance(value, str) or not value:
            return None
        data = value.split(",", 1)[1] if value.startswith("data:") else value
        if len(data) > MAX_SNAPSHOT_B64 or not _B64.fullmatch(data):
            return None
        return data

    @field_validator("text", mode="before")
    @classmethod
    def _cut_text(cls, value: Any) -> str | None:
        return value.strip()[:MAX_REGION_TEXT] or None if isinstance(value, str) else None

    @field_validator("element_ids", mode="before")
    @classmethod
    def _cap_elements(cls, value: Any) -> list[str] | None:
        if not isinstance(value, list):
            return None
        ids = [v.strip() for v in value if isinstance(v, str) and 0 < len(v.strip()) <= MAX_DOCUMENT_ID_LENGTH]
        return list(dict.fromkeys(ids))[:MAX_REGION_ELEMENTS] or None

    def model_post_init(self, _ctx: Any) -> None:
        # The space follows the kind; a mismatch would make every coordinate wrong.
        if REGION_SPACES[self.kind] != self.space:
            raise ValueError("region space does not match its kind")
        # A BIM region is its element set; without one there is nothing to answer about.
        if self.kind == "bim" and not self.element_ids:
            raise ValueError("a model region needs its elements")


def page_state(value: Any) -> dict[str, Any]:
    """A page's live state cut to small scalars and short string lists; anything else is dropped."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    for key, item in value.items():
        if len(out) >= MAX_STATE_KEYS:
            break
        if not isinstance(key, str) or not _MODULE_SLUG.fullmatch(key):
            continue
        if isinstance(item, bool) or (isinstance(item, int | float) and item == item and abs(item) != float("inf")):
            out[key] = item
        elif isinstance(item, str) and item.strip():
            out[key] = item.strip()[:MAX_STATE_TEXT]
        elif isinstance(item, list):
            items = [
                str(v)[:MAX_STATE_TEXT] for v in item if isinstance(v, str | int | float) and not isinstance(v, bool)
            ][:MAX_STATE_LIST]
            if items:
                out[key] = items
    return out


class ChatClientContext(BaseModel):
    """Where the person is in the app when they send a message.

    A hint for the prompt and never a reason to refuse the message, so a value
    that does not fit is dropped or cut rather than rejected with a 422. The
    server checks ``project_id`` against the person's access before the model
    sees anything about that project.
    """

    route: str | None = Field(default=None, description="Current path in the app; cut to 200 characters.")
    project_id: UUID | None = Field(default=None, description="Project open in the app, if any.")
    actions: list[str] = Field(
        default_factory=list,
        description="Ids of the palette actions this browser can run; the assistant may propose one.",
    )

    document: ChatDocumentContext | None = Field(
        default=None, description="The document open beside the chat, when there is one."
    )
    module: str | None = Field(default=None, description="Module page the chat is open on, e.g. 'pdf_takeoff'.")
    state: dict[str, Any] = Field(
        default_factory=dict,
        description="What the page shows now (layers, selection, totals): scalars and short lists only.",
    )
    region: ChatRegion | None = Field(
        default=None, description="The selected part of a drawing or the screen; this turn only."
    )

    @field_validator("region", mode="before")
    @classmethod
    def _drop_malformed_region(cls, value: Any) -> Any:
        if isinstance(value, ChatRegion):
            return value
        if not isinstance(value, dict):
            return None
        try:
            return ChatRegion.model_validate(value)
        except ValueError:
            return None

    @field_validator("module", mode="before")
    @classmethod
    def _module_slug(cls, value: Any) -> str | None:
        if not isinstance(value, str) or not _MODULE_SLUG.fullmatch(value.strip()):
            return None
        return value.strip()

    @field_validator("state", mode="before")
    @classmethod
    def _small_state(cls, value: Any) -> dict[str, Any]:
        return page_state(value)

    @field_validator("document", mode="before")
    @classmethod
    def _drop_malformed_document(cls, value: Any) -> Any:
        if isinstance(value, ChatDocumentContext):
            return value
        if not isinstance(value, dict):
            return None
        try:
            return ChatDocumentContext.model_validate(value)
        except ValueError:
            return None

    @field_validator("actions", mode="before")
    @classmethod
    def _keep_action_ids(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        ids = [v for v in value if isinstance(v, str) and _ACTION_ID.fullmatch(v)]
        return list(dict.fromkeys(ids))[:MAX_CLIENT_ACTIONS]

    @field_validator("route", mode="before")
    @classmethod
    def _cut_route(cls, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        return value.strip()[:MAX_ROUTE_LENGTH] or None

    @field_validator("project_id", mode="before")
    @classmethod
    def _drop_malformed_project_id(cls, value: Any) -> UUID | None:
        if isinstance(value, UUID):
            return value
        try:
            return UUID(str(value)) if value else None
        except ValueError:
            return None


class StreamChatRequest(BaseModel):
    """Request body for the streaming chat endpoint.

    ``locale`` and ``client_context`` describe the person's screen (UI language,
    current route, open project). Like the context itself they are hints: a
    malformed locale is ignored instead of failing the request.
    """

    model_config = ConfigDict(from_attributes=True)

    session_id: UUID | None = None
    message: str = Field(..., min_length=1, max_length=5000)
    project_id: UUID | None = None
    conversation_history: list[dict] | None = None
    locale: str | None = Field(default=None, description="UI language as a BCP-47 tag, e.g. 'de' or 'pt-BR'.")
    client_context: ChatClientContext | None = None

    @field_validator("locale", mode="before")
    @classmethod
    def _normalise_locale(cls, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        tag = value.strip().replace("_", "-")
        if len(tag) > MAX_LOCALE_LENGTH or not _LOCALE_TAG.fullmatch(tag):
            return None
        return tag

    @field_validator("client_context", mode="before")
    @classmethod
    def _drop_malformed_context(cls, value: Any) -> Any:
        return value if isinstance(value, dict | ChatClientContext) else None


class ChatSessionResponse(BaseModel):
    """Chat session returned from the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    project_id: UUID | None = None
    title: str
    document_kind: str | None = None
    document_id: str | None = None
    document_version: str | None = None
    message_count: int | None = None
    created_at: datetime
    updated_at: datetime


class ChatSessionCreate(BaseModel):
    """Create a new chat session."""

    model_config = ConfigDict(from_attributes=True)

    project_id: UUID | None = None
    title: str = "New Chat"
    document_kind: str | None = Field(default=None, max_length=32)
    document_id: str | None = Field(default=None, max_length=MAX_DOCUMENT_ID_LENGTH)
    document_version: str | None = Field(default=None, max_length=32)


class ChatMessageResponse(BaseModel):
    """Chat message returned from the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    role: str
    content: str | None = None
    # The stream stores one entry per tool call, so these are lists; a dict is
    # still accepted for a row written in the single-object shape.
    tool_calls: list[dict[str, Any]] | dict[str, Any] | None = None
    tool_results: list[dict[str, Any]] | dict[str, Any] | None = None
    renderer: str | None = None
    # The primary tool result's ``data``: a list for table-like tools.
    renderer_data: dict[str, Any] | list[Any] | None = None
    tokens_used: int = 0
    created_at: datetime


class SessionListResponse(BaseModel):
    """Paginated list of chat sessions."""

    model_config = ConfigDict(from_attributes=True)

    items: list[ChatSessionResponse]
    total: int


# ── T8: feedback + admin observability ─────────────────────────────────────


class FeedbackRequest(BaseModel):
    """Body for ``POST /v1/erp_chat/messages/{id}/feedback``."""

    model_config = ConfigDict(from_attributes=True)

    # +1 = thumbs up, -1 = thumbs down. We deliberately do *not* accept 0 -
    # to clear feedback the frontend should DELETE (future) or just leave
    # the row in place; "no rating" is the absence of a row.
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackResponse(BaseModel):
    """Echo of the persisted feedback row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    message_id: UUID
    user_id: UUID | None = None
    rating: int
    comment: str | None = None
    created_at: datetime
    updated_at: datetime


class DailyChatStat(BaseModel):
    """One row of the admin-stats daily breakdown."""

    model_config = ConfigDict(from_attributes=True)

    date: str  # ISO date "YYYY-MM-DD"
    messages: int
    thumbs_up: int
    thumbs_down: int
    tokens: int


class NegativePromptSnippet(BaseModel):
    """One of the top user-prompts that received a thumbs-down."""

    model_config = ConfigDict(from_attributes=True)

    snippet: str  # First 120 chars of the user-prompt
    thumbs_down: int  # How many distinct downvotes the linked turn drew
    message_id: UUID | None = None


class AdminStatsResponse(BaseModel):
    """Admin observability rollup over a ``window_days`` window."""

    model_config = ConfigDict(from_attributes=True)

    window_days: int
    total_messages: int
    total_thumbs_up: int
    total_thumbs_down: int
    feedback_rate_pct: float  # % of assistant messages with any rating
    total_tokens_input: int
    total_tokens_output: int
    cache_hit_rate_pct: float  # % of turns where provider reported cache_hit=True
    top_negative_prompts: list[NegativePromptSnippet]
    daily_breakdown: list[DailyChatStat]


# ── AI actions: proposals a person applies, rejects or undoes ─────────────
#
# The contract the dock renders. Values in ``ActionField.value`` / ``before``
# are raw data, never pre-formatted: numbers and money are JSON numbers, dates
# are ISO ``YYYY-MM-DD`` strings, enums carry their stored value and the option
# list carries the labels. The frontend formats them in the reader's locale.

ActionStatus = Literal["proposed", "applied", "rejected", "failed", "reverted"]
ActionFieldKind = Literal["text", "longtext", "number", "money", "date", "enum", "percent", "ref"]


class ActionFieldOption(BaseModel):
    """One choice of an ``enum`` field.

    A fixed choice (a priority, a task type) has an i18n ``label_key``. A data
    choice (a project member) has none, and its ``label`` is shown as it is.
    """

    value: str
    label_key: str | None = None
    label: str


class ActionField(BaseModel):
    """One row of a proposal's field table.

    ``key`` is the payload key a PATCH writes to. ``before`` is set only for an
    edit of an existing record and holds the value the proposal was based on.
    """

    key: str
    label_key: str
    label: str
    kind: ActionFieldKind
    value: Any = None
    before: Any = None
    currency: str | None = None
    unit: str | None = None
    options: list[ActionFieldOption] | None = None
    editable: bool = False
    required: bool = False


class ActionNote(BaseModel):
    """Something the person should know before applying, shown under the fields.

    ``key`` is an i18n key; ``text`` is its English rendering with ``params``
    already filled in, and ``params`` are passed to the translation as-is.
    ``field`` names the field the note is about, when there is one.
    """

    key: str
    text: str
    params: dict[str, Any] = Field(default_factory=dict)
    field: str | None = None
    tone: Literal["info", "warning"] = "info"


class ActionEntityRef(BaseModel):
    """A record an action points at (its target) or produced (its result)."""

    entity_type: str
    entity_id: str
    label: str | None = None
    url: str | None = None


class ActionUserRef(BaseModel):
    """A person in an action's story, with the name to show."""

    id: UUID
    name: str


class ChatActionCounts(BaseModel):
    """How many visible actions sit in each status (under the same filters)."""

    proposed: int = 0
    applied: int = 0
    rejected: int = 0
    failed: int = 0
    reverted: int = 0


class ChatActionResponse(BaseModel):
    """A proposal and its lifecycle, as the dock renders it.

    ``can_*`` are computed for the caller: they are what the caller may do
    now, under the same gates the record's REST route would run for them.
    ``blocked_reason_key`` explains a pending action the caller cannot apply.
    """

    id: UUID
    session_id: UUID | None = None
    message_id: UUID | None = None
    project_id: UUID | None = None
    project_name: str | None = None
    action_type: str
    status: ActionStatus
    title: str
    title_key: str
    summary: str | None = None
    subtitle: str | None = None
    fields: list[ActionField] = Field(default_factory=list)
    notes: list[ActionNote] = Field(default_factory=list)
    # "shapes" when the proposal carries geometry to draw on the document before it is accepted.
    preview_kind: str = "fields"
    shapes: list[dict[str, Any]] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)
    original_payload: dict[str, Any] = Field(default_factory=dict)
    edited: bool = False
    confidence: float | None = None
    rationale: str | None = None
    target: ActionEntityRef | None = None
    result: ActionEntityRef | None = None
    requested_by: ActionUserRef | None = None
    decided_by: ActionUserRef | None = None
    decided_at: datetime | None = None
    reverted_by: ActionUserRef | None = None
    reverted_at: datetime | None = None
    decision_note: str | None = None
    revert_note: str | None = None
    error: str | None = None
    error_code: str | None = None
    can_apply: bool = False
    can_edit: bool = False
    can_reject: bool = False
    can_revert: bool = False
    blocked_reason_key: str | None = None
    blocked_reason: str | None = None
    revert_hint_key: str | None = None
    revert_hint: str | None = None
    batch_id: str | None = None
    source: str = "chat"
    # Origin record of an agent proposal (actor, method, evidence with links, grounding, review); None for chat.
    provenance: dict[str, Any] | None = None
    idempotency_key: str | None = None
    ai_provider: str | None = None
    ai_model: str | None = None
    prompt_message_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ChatActionListResponse(BaseModel):
    """A page of visible actions plus per-status counts for the filter pills."""

    items: list[ChatActionResponse]
    total: int
    counts: ChatActionCounts


class ChatActionPatchRequest(BaseModel):
    """Human edits to a pending proposal: a partial payload, merged and re-validated."""

    payload: dict[str, Any] = Field(..., description="Partial payload; keys must be editable fields.")


class ChatActionDecisionRequest(BaseModel):
    """Optional note for a reject or an undo."""

    note: str | None = Field(default=None, max_length=2000)


class ChatActionBatchRequest(BaseModel):
    """Apply several proposals; each one succeeds or fails on its own."""

    ids: list[UUID] = Field(..., min_length=1, max_length=50)


class ChatActionBatchRejectRequest(BaseModel):
    """Decline several pending proposals with one shared note."""

    ids: list[UUID] = Field(..., min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=2000)


class ChatActionBatchError(BaseModel):
    """Why one id of a batch was not applied (the others are unaffected)."""

    id: UUID
    status_code: int
    code: str
    message: str
    message_key: str


class ChatActionBatchResponse(BaseModel):
    """Result of an apply-all: every visible action in its new state, plus refusals."""

    items: list[ChatActionResponse]
    errors: list[ChatActionBatchError] = Field(default_factory=list)


# ── Document chat: citations, undo of a whole turn, export ──────────────────

CitationKind = Literal["page", "element", "cell", "layer", "shape"]


class Citation(BaseModel):
    """Where an answer comes from: one page, element or cell of one document.

    ``ref`` names the source document (id or ``kind:id``); exactly one of ``page``,
    ``element_id`` or ``cell`` locates the place in it, and ``quote`` is the
    passage the answer rests on, so the person can check it and the viewer can highlight it.
    """

    kind: CitationKind
    ref: str
    page: int | None = None
    element_id: str | None = None
    cell: str | None = None
    quote: str = ""
    title: str | None = None
    deep_link: str | None = None


class BatchRevertRequest(BaseModel):
    """Undo every applied action of one assistant turn, each on its own."""

    batch_id: str | None = Field(default=None, max_length=64)
    ids: list[UUID] = Field(default_factory=list, max_length=100)
    note: str | None = Field(default=None, max_length=2000)


class BatchRevertError(BaseModel):
    """One action the undo refused, with the reason."""

    id: UUID
    status_code: int
    code: str
    message: str
    message_key: str | None = None


class DocumentChatExport(BaseModel):
    """A document chat as one portable record: session, messages and the changes it made."""

    session: ChatSessionResponse
    messages: list[ChatMessageResponse]
    actions: list[dict[str, Any]]
    exported_at: datetime
