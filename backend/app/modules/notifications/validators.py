# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rule set ``notification_digest``: a digest points somewhere it can be delivered.

* a project digest posts only to active connectors scoped to that project, and
  at least one is chosen when the digest is on;
* a person's digest names at least one channel, and each messenger channel has
  an active connector of its own.

Payload built by :func:`build_digest_payload`::

    {"project": {"enabled", "connector_count", "foreign_connector_ids"} | None,
     "user": {"enabled", "channels", "missing_connectors"} | None}
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.notifications.digest_content import MESSENGER_CHANNELS

DIGEST_RULE_SET = "notification_digest"


async def build_digest_payload(
    session: AsyncSession, *, project_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Resolve the digest settings of one project and/or one person against their connectors."""
    from app.modules.integrations.models import IntegrationConfig
    from app.modules.notifications.models import NotificationDigestSetting, ProjectDigestSetting

    payload: dict[str, Any] = {"project": None, "user": None}
    if project_id is not None:
        row = (
            await session.execute(select(ProjectDigestSetting).where(ProjectDigestSetting.project_id == project_id))
        ).scalar_one_or_none()
        if row is not None:
            wanted = [uuid.UUID(str(i)) for i in (row.integration_ids or [])]
            configs = (
                (await session.execute(select(IntegrationConfig).where(IntegrationConfig.id.in_(wanted))))
                .scalars()
                .all()
                if wanted
                else []
            )
            payload["project"] = {
                "enabled": row.enabled,
                "connector_count": sum(1 for c in configs if c.is_active and c.project_id == project_id),
                "foreign_connector_ids": [str(c.id) for c in configs if c.project_id != project_id],
            }
    if user_id is not None:
        setting = (
            await session.execute(select(NotificationDigestSetting).where(NotificationDigestSetting.user_id == user_id))
        ).scalar_one_or_none()
        if setting is not None:
            have = set(
                (
                    await session.execute(
                        select(IntegrationConfig.integration_type).where(
                            IntegrationConfig.user_id == user_id, IntegrationConfig.is_active.is_(True)
                        )
                    )
                )
                .scalars()
                .all()
            )
            channels = list(setting.channels or [])
            payload["user"] = {
                "enabled": setting.enabled,
                "channels": channels,
                "missing_connectors": [c for c in channels if c in MESSENGER_CHANNELS and c not in have],
            }
    return payload


def _result(rule: ValidationRule, passed: bool, message: str, key: str, ref: str = "") -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message="OK" if passed else message,
        element_ref=ref,
        details={"message_key": key},
    )


class ProjectDigestHasConnectors(ValidationRule):
    """An enabled project digest has at least one connector of its own project."""

    rule_id = "notifications.project_digest_connectors"
    name = "Project Digest Connectors"
    description = "A project digest that is on posts to at least one active connector scoped to the project."
    standard = "notifications"
    category = RuleCategory.CONSISTENCY
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data if isinstance(context.data, dict) else {}
        project = data.get("project")
        if not project or not project.get("enabled"):
            return []
        ok = project.get("connector_count", 0) > 0
        return [
            _result(
                self,
                ok,
                "Project digest is on but has no active team-chat connector",
                "notifications.rules.project_digest_no_connector",
            )
        ]


class ProjectDigestConnectorsAreOwn(ValidationRule):
    """A project digest never posts to a connector that belongs to another project."""

    rule_id = "notifications.project_digest_connector_scope"
    name = "Project Digest Connector Scope"
    description = "Every connector named by a project digest is scoped to that project."
    standard = "notifications"
    category = RuleCategory.CONSISTENCY
    severity = Severity.ERROR

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data if isinstance(context.data, dict) else {}
        project = data.get("project")
        if not project:
            return []
        foreign = project.get("foreign_connector_ids") or []
        return [
            _result(
                self,
                not foreign,
                f"Connector outside the project: {', '.join(foreign)}",
                "notifications.rules.project_digest_foreign_connector",
            )
        ]


class UserDigestChannelsReachable(ValidationRule):
    """A person's digest has a channel, and each messenger channel has a connector."""

    rule_id = "notifications.user_digest_channels"
    name = "User Digest Channels"
    description = "An enabled digest names at least one channel and every messenger channel has an active connector."
    standard = "notifications"
    category = RuleCategory.CONSISTENCY
    severity = Severity.WARNING

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data if isinstance(context.data, dict) else {}
        user = data.get("user")
        if not user or not user.get("enabled"):
            return []
        if not user.get("channels"):
            return [
                _result(
                    self, False, "Digest is on but no channel is chosen", "notifications.rules.user_digest_no_channel"
                )
            ]
        missing = user.get("missing_connectors") or []
        return [
            _result(
                self,
                not missing,
                f"No active connector for: {', '.join(missing)}",
                "notifications.rules.user_digest_no_connector",
            )
        ]


def register_digest_rules() -> None:
    for rule in (ProjectDigestHasConnectors(), ProjectDigestConnectorsAreOwn(), UserDigestChannelsReachable()):
        rule_registry.register(rule, rule_sets=[DIGEST_RULE_SET, "notifications"])


register_digest_rules()
