# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Widget type registry - which widget types exist and what config each accepts.

``DashboardWidget.widget_type`` is a free string column, and before this
registry any string was stored and rendered as a bare number card. A module
that wants to contribute a widget (a breakdown chart, a holders list) now
registers it here with a pydantic model for its ``config_json``; the create
and update paths validate against it, and ``GET /widget-types`` serves the
same list (with JSON schemas) so the frontend registry can offer it.

Validation happens on write only. Rows stored before a type was registered,
or whose module was later uninstalled, still read and render through the
frontend fallback card instead of failing the dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class WidgetValidationError(ValueError):
    """A widget was rejected; ``path`` names the offending input."""

    def __init__(self, path: str, message: str, *, allowed: list[str] | None = None) -> None:
        self.path = path
        self.allowed = allowed or []
        super().__init__(f"{path}: {message}")

    def as_dict(self) -> dict[str, Any]:
        return {"error": "invalid_widget", "path": self.path, "allowed": self.allowed, "message": str(self)}


def _internal_route(value: str | None) -> str | None:
    """Accept only an in-app route, never an external or protocol-relative URL."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if not text.startswith("/") or text.startswith("//") or "\\" in text or len(text) > 500:
        raise ValueError("must be an in-app route starting with a single '/'")
    return text


class BaseWidgetConfig(BaseModel):
    """Keys every widget type understands.

    ``extra="allow"`` keeps the keys existing rows already carry
    (``project_id``, ``boq_id``, ``threshold``) valid without listing every one.
    """

    model_config = ConfigDict(extra="allow")

    title: str | None = Field(default=None, max_length=120)
    project_id: str | None = None
    boq_id: str | None = None
    #: Where a click on the widget leads: a filtered register in the owning module.
    drill_link: str | None = None

    @field_validator("drill_link")
    @classmethod
    def _drill_link_is_internal(cls, value: str | None) -> str | None:
        return _internal_route(value)


class GaugeConfig(BaseWidgetConfig):
    threshold: float | None = None


class BreakdownBarConfig(BaseWidgetConfig):
    """A KPI breakdown drawn as one bar per group (discipline, role, company)."""

    #: Which breakdown key holds the groups, e.g. ``by_discipline``. Empty = the
    #: first mapping in the breakdown.
    group_key: str | None = Field(default=None, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    #: Inside a group value that is itself a mapping, which number to draw.
    value_key: str | None = Field(default=None, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    max_bars: int = Field(default=12, ge=1, le=50)
    #: Query parameter the clicked group is appended under (``discipline``).
    drill_param: str | None = Field(default=None, max_length=40, pattern=r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True)
class WidgetType:
    """One registered widget type."""

    code: str
    label: str
    config_model: type[BaseWidgetConfig]
    requires_kpi: bool = True
    span_full: bool = False
    source_module: str = "oe_bi_dashboards"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "label": self.label,
            "requires_kpi": self.requires_kpi,
            "span_full": self.span_full,
            "source_module": self.source_module,
            "config_schema": self.config_model.model_json_schema(),
        }


WIDGET_TYPES: dict[str, WidgetType] = {}


def register_widget_type(
    code: str,
    *,
    label: str,
    config_model: type[BaseWidgetConfig] = BaseWidgetConfig,
    requires_kpi: bool = True,
    span_full: bool = False,
    source_module: str = "oe_bi_dashboards",
) -> WidgetType:
    """Register (or re-register, idempotently) a widget type.

    Raises:
        ValueError: The code is not a lower-case identifier.
    """
    if not code or not code.replace("_", "").isalnum() or not code[0].isalpha() or code.lower() != code:
        raise ValueError(f"widget type code must be a lower-case identifier, got {code!r}")
    entry = WidgetType(
        code=code,
        label=label,
        config_model=config_model,
        requires_kpi=requires_kpi,
        span_full=span_full,
        source_module=source_module,
    )
    WIDGET_TYPES[code] = entry
    return entry


def list_widget_types() -> list[dict[str, Any]]:
    return [WIDGET_TYPES[c].as_dict() for c in sorted(WIDGET_TYPES)]


def validate_widget(widget_type: str, kpi_code: str | None, config: dict[str, Any] | None) -> dict[str, Any]:
    """Check a widget against its registered type and return the normalised config.

    Raises:
        WidgetValidationError: Unknown type, a missing KPI the type needs, or a
            config the type's model refuses.
    """
    entry = WIDGET_TYPES.get(widget_type)
    if entry is None:
        raise WidgetValidationError("widget_type", f"unknown widget type {widget_type!r}", allowed=sorted(WIDGET_TYPES))
    if entry.requires_kpi and not kpi_code:
        raise WidgetValidationError("kpi_code", f"widget type {widget_type!r} needs a KPI")
    try:
        model = entry.config_model.model_validate(config or {})
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise WidgetValidationError(
            f"config_json.{loc}" if loc else "config_json", first.get("msg", "invalid")
        ) from exc
    return model.model_dump(exclude_none=True)


# Built-in types: every value the frontend union has ever offered, so existing
# rows and the seeded dashboards stay valid.
register_widget_type("kpi_card", label="KPI card")
register_widget_type("line_chart", label="Line chart")
register_widget_type("bar_chart", label="Bar chart")
register_widget_type("pie", label="Pie")
register_widget_type("table", label="Table", span_full=True)
register_widget_type("heatmap", label="Heatmap")
register_widget_type("gauge", label="Gauge", config_model=GaugeConfig)
register_widget_type("timeline", label="Timeline")
register_widget_type("breakdown_bar", label="Breakdown bars", config_model=BreakdownBarConfig)


__all__ = [
    "WIDGET_TYPES",
    "BaseWidgetConfig",
    "BreakdownBarConfig",
    "WidgetType",
    "WidgetValidationError",
    "list_widget_types",
    "register_widget_type",
    "validate_widget",
]
