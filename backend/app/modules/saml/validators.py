# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML IdP configuration rules (rule set ``saml``).

Rules read the snapshot built by :meth:`SamlService._validate_idp` (keys documented
per rule); they touch no database.

* ``saml.slug_format`` - ERROR. The slug is part of every SAML URL.
* ``saml.enabled_needs_certificate`` - ERROR. An enabled IdP needs a signing certificate
  and a single sign-on URL, or every login would fail.
* ``saml.default_role_not_admin`` - ERROR. A user nobody mapped never becomes admin.
* ``saml.no_admin_escalation`` - ERROR. A group maps to admin only with ``allow_admin_role``.
* ``saml.https_endpoints`` - WARNING. The IdP endpoint is not HTTPS.
* ``saml.certificate_expiry`` - WARNING. A signing certificate expires within 30 days.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

RULE_SET = "saml"
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _result(rule: ValidationRule, passed: bool, message: str, ref: str | None = None) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=passed,
        message=message,
        element_ref=ref,
    )


class SlugFormat(ValidationRule):
    """Snapshot key: ``slug``."""

    rule_id = "saml.slug_format"
    name = "IdP Slug Is URL Safe"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.STRUCTURE
    description = "Lowercase letters, digits and hyphens, 2 to 63 characters."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        slug = str(_data(context).get("slug") or "")
        ok = bool(_SLUG.match(slug))
        return [_result(self, ok, "OK" if ok else "Slug must be lowercase letters, digits and hyphens.", slug)]


class EnabledNeedsCertificate(ValidationRule):
    """Snapshot keys: ``enabled``, ``certificate_count``, ``sso_url``."""

    rule_id = "saml.enabled_needs_certificate"
    name = "Enabled IdP Has Certificate And Endpoint"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "An enabled IdP needs at least one signing certificate and a single sign-on URL."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        d = _data(context)
        if not d.get("enabled"):
            return []
        ok = int(d.get("certificate_count") or 0) > 0 and bool(d.get("sso_url"))
        return [_result(self, ok, "OK" if ok else "Enable the IdP only after its certificate and SSO URL are set.")]


class DefaultRoleNotAdmin(ValidationRule):
    """Snapshot key: ``default_role``."""

    rule_id = "saml.default_role_not_admin"
    name = "Unmapped Users Are Not Admins"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "The default role for users that match no mapped group cannot be admin."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        ok = _data(context).get("default_role") != "admin"
        return [_result(self, ok, "OK" if ok else "The default role cannot be admin.")]


class NoAdminEscalation(ValidationRule):
    """Snapshot keys: ``group_role_map``, ``allow_admin_role``."""

    rule_id = "saml.no_admin_escalation"
    name = "Admin Group Mapping Needs An Explicit Switch"
    standard = "universal"
    severity = Severity.ERROR
    category = RuleCategory.COMPLIANCE
    description = "A group can carry the admin role only when allow_admin_role is on for the IdP."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        d = _data(context)
        admin_groups = [g for g, r in (d.get("group_role_map") or {}).items() if r == "admin"]
        if not admin_groups:
            return []
        ok = bool(d.get("allow_admin_role"))
        msg = "OK" if ok else "Mapping a group to admin needs allow_admin_role."
        return [_result(self, ok, msg, ",".join(admin_groups)[:200])]


class HttpsEndpoints(ValidationRule):
    """Snapshot keys: ``sso_url``, ``slo_url``, ``metadata_url``."""

    rule_id = "saml.https_endpoints"
    name = "IdP Endpoints Use HTTPS"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "Single sign-on, logout and metadata URLs should use HTTPS."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        d = _data(context)
        plain = [
            u
            for u in (d.get("sso_url"), d.get("slo_url"), d.get("metadata_url"))
            if u and not str(u).lower().startswith("https://")
        ]
        if not plain:
            return []
        return [_result(self, False, "IdP endpoint is not HTTPS.", str(plain[0])[:200])]


class CertificateExpiry(ValidationRule):
    """Snapshot key: ``certificate_not_after`` (list of ISO timestamps)."""

    rule_id = "saml.certificate_expiry"
    name = "Signing Certificate Is Not About To Expire"
    standard = "universal"
    severity = Severity.WARNING
    category = RuleCategory.QUALITY
    description = "Warn 30 days before an IdP signing certificate expires."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        soon = datetime.now(UTC) + timedelta(days=30)
        out = []
        for iso in _data(context).get("certificate_not_after") or []:
            when = datetime.fromisoformat(iso)
            if when < soon:
                out.append(_result(self, False, f"Signing certificate expires {when.date().isoformat()}.", iso))
        return out


_RULES: tuple[ValidationRule, ...] = (
    SlugFormat(),
    EnabledNeedsCertificate(),
    DefaultRoleNotAdmin(),
    NoAdminEscalation(),
    HttpsEndpoints(),
    CertificateExpiry(),
)


def register_saml_rules() -> None:
    """Register the rules with the core registry (idempotent)."""
    for rule in _RULES:
        rule_registry.register(rule, [RULE_SET])
