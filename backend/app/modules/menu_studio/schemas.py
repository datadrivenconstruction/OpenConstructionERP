# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio request and response schemas.

The menu payload is the portable ``oe.menu/1`` document: the same JSON is
published, exported, imported and shipped by a country pack as a template.
Shape is enforced here; meaning (core rows present, known modules, roles that
only narrow) is checked by the rules in :mod:`validators`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MENU_SCHEMA = "oe.menu/1"
# Menu rows may point at a tab of a page (``/takeoff?tab=measurements``).
ROUTE_PATTERN = r"^/[A-Za-z0-9/_\-:.?=&]{0,160}$"
GROUP_PATTERN = r"^[a-z][a-z0-9_\-]{0,60}$"
LOCALE_PATTERN = r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$"

Density = Literal["compact", "normal", "descriptions"]
#: Job roles a company menu can be narrowed for (defaults come from presets).
MENU_ROLES: tuple[str, ...] = ("estimator", "project_manager", "site", "procurement", "finance")


class MenuItem(BaseModel):
    """One sidebar row: a route, the module behind it, its section and place."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    route: str = Field(..., pattern=ROUTE_PATTERN)
    module: str | None = Field(default=None, max_length=60)
    group: str = Field(..., pattern=GROUP_PATTERN)
    order: int = Field(..., ge=0, le=10_000)


class MenuGroup(BaseModel):
    """A sidebar section with its place and optional local names."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(..., pattern=GROUP_PATTERN)
    order: int = Field(..., ge=0, le=10_000)
    labels: dict[str, str] = Field(default_factory=dict)


class RoleOverride(BaseModel):
    """How one job role narrows the company menu."""

    model_config = ConfigDict(extra="forbid")

    add: list[str] = Field(default_factory=list, max_length=400)
    remove: list[str] = Field(default_factory=list, max_length=400)


class MenuPayload(BaseModel):
    """The ``oe.menu/1`` document."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_: str = Field(default=MENU_SCHEMA, alias="schema", max_length=20)
    areas: list[str] = Field(default_factory=list, max_length=40)
    items: list[MenuItem] = Field(default_factory=list, max_length=400)
    groups: list[MenuGroup] = Field(default_factory=list, max_length=80)
    labels: dict[str, dict[str, str]] = Field(default_factory=dict)
    density: Density = "normal"
    roles: dict[str, RoleOverride] = Field(default_factory=dict)

    def to_doc(self) -> dict[str, Any]:
        """JSON document with the public ``schema`` key."""
        return self.model_dump(by_alias=True)


class Finding(BaseModel):
    """One failing validation result, as the UI lists it."""

    rule_id: str
    severity: str
    message: str
    suggestion: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class PublishRequest(BaseModel):
    """Publish a new company menu version."""

    payload: MenuPayload
    note: str = Field(default="", max_length=200)


class MenuVersionResponse(BaseModel):
    """One version in the history list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    note: str
    restored_from: int | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    added: int = 0
    removed: int = 0


class PersonalMenu(BaseModel):
    """The caller's own menu settings ("My menu"). Pins and hidden rows keep
    their existing homes (local pins, ``/users/me/sidebar-preferences/``)."""

    model_config = ConfigDict(extra="forbid")

    density: Density | None = None
    role: str | None = Field(default=None, max_length=40)
    seen_version: int | None = Field(default=None, ge=0)


class CompanyMenuResponse(BaseModel):
    """The live company menu plus what the caller effectively sees."""

    version: int | None
    published_at: datetime | None
    payload: dict[str, Any] | None
    effective: dict[str, Any] | None
    personal: PersonalMenu
    can_publish: bool


class MenuDiff(BaseModel):
    """What applying one menu over another changes."""

    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    renamed: list[str] = Field(default_factory=list)
    reordered: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class PublishResponse(BaseModel):
    """A published version, its warnings and what changed against the previous one."""

    version: MenuVersionResponse
    findings: list[Finding]
    diff: MenuDiff


class ImportResponse(BaseModel):
    """Result of an import: dry-run returns the diff and the cleaned payload only."""

    dry_run: bool
    valid: bool
    findings: list[Finding]
    diff: MenuDiff
    payload: dict[str, Any] | None
    version: MenuVersionResponse | None = None


class TemplateCreate(BaseModel):
    """Save a menu as a named template."""

    name: str = Field(..., min_length=1, max_length=120)
    payload: MenuPayload


class TemplateResponse(BaseModel):
    """An own template or one a country pack ships."""

    id: str
    name: str
    name_key: str | None = None
    source: Literal["own", "pack"]
    pack_slug: str | None = None
    for_presets: list[str] = Field(default_factory=list)
    payload: dict[str, Any] | None = None
    modules: list[str] = Field(default_factory=list)


class PackMenuData(BaseModel):
    """Menu data a country pack declares (recommendations only, never the menu itself)."""

    slug: str | None
    country: str | None
    menu_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    menu_templates: list[dict[str, Any]] = Field(default_factory=list)
    menu_labels: dict[str, dict[str, str]] = Field(default_factory=dict)


class MenuVersionListResponse(BaseModel):
    """Page of menu versions, newest first."""

    items: list[MenuVersionResponse]
    total: int
    offset: int = 0
    limit: int = 50


class TemplateListResponse(BaseModel):
    """Own templates followed by the ones the active country pack ships."""

    items: list[TemplateResponse]
    total: int
    offset: int = 0
    limit: int = 50
