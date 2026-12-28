# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges business logic: versions, review, calculation and saved results."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import t
from app.core.regional_packs import packs_for_country
from app.core.validation.engine import Severity, ValidationReport, validation_engine
from app.modules.local_charges.charge_math import (
    Bracket,
    ChargeRule,
    Place,
    calculate_place,
    group_chains,
    in_force,
    normalise,
    open_versions,
    plain,
)
from app.modules.local_charges.models import LocalChargeCalculation, LocalChargeRule
from app.modules.local_charges.repository import LocalChargeRepository
from app.modules.local_charges.schemas import (
    CalculateRequest,
    CalculationCreate,
    CalculationResponse,
    ChargeName,
    ChargeNames,
    ChargeResponse,
    RuleContent,
    RuleCreate,
    RuleResponse,
)
from app.modules.local_charges.validators import LOCAL_CHARGES_RULE_SET


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _closed() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=t("local_charges.errors.closed"))


def _today() -> date:
    return datetime.now(UTC).date()


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def to_charge_rule(row: LocalChargeRule) -> ChargeRule:
    """The calculation view of a stored version."""
    return ChargeRule(
        id=str(row.id),
        chain_id=str(row.chain_id),
        version=row.version,
        place=Place(row.country, row.region, row.municipality),
        charge_code=row.charge_code,
        charge_name=row.charge_name,
        base=row.base,
        currency=row.currency,
        method=row.method,
        valid_from=row.valid_from,
        valid_until=row.valid_until,
        rate_pct=row.rate_pct,
        fixed_amount=row.fixed_amount,
        brackets=tuple(Bracket(_dec(b.get("up_to")), _dec(b.get("rate_pct"))) for b in row.brackets or []),
        exempt_amount=row.exempt_amount,
        minimum=row.minimum,
        maximum=row.maximum,
        exemptions=tuple(row.exemptions or []),
        source_title=row.source_title,
        source_article=row.source_article,
        source_url=row.source_url,
        notes=row.notes,
        reviewed=row.reviewed_at is not None,
        withdrawn=row.withdrawn_at is not None,
        entered_by=row.entered_by,
        reviewed_by=row.reviewed_by,
    )


def rule_state(rule: ChargeRule, chain: Iterable[ChargeRule], today: date) -> str:
    """What a version is today, in one word for the list."""
    chain = list(chain)
    if rule.withdrawn:
        return "withdrawn"
    if rule not in open_versions(chain):
        return "replaced"
    if not rule.reviewed:
        return "unreviewed"
    if rule.valid_from > today:
        return "upcoming"
    current, _ = in_force(chain, today)
    if current is not None and current.id == rule.id:
        return "in_force"
    return "expired" if rule.valid_until is not None and rule.valid_until < today else "replaced"


class LocalChargeService:
    """Rules are company-wide; saved calculations belong to a project."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = LocalChargeRepository(session)

    # ── Rules ────────────────────────────────────────────────────────────────

    async def charge_rules(self, country: str | None = None) -> list[ChargeRule]:
        """Every stored version as the calculation reads it; packs use this too."""
        return [to_charge_rule(row) for row in await self.repo.rules(country)]

    async def _report(self, rules: list[ChargeRule], today: date | None = None) -> ValidationReport:
        return await validation_engine.validate(
            {"rules": rules, "today": today or _today()}, [LOCAL_CHARGES_RULE_SET], target_type="local_charges"
        )

    async def list_charges(
        self, country: str | None, search: str | None, offset: int, limit: int, today: date | None = None
    ) -> tuple[list[ChargeResponse], int]:
        """Charges with their versions, by place and name. Paged by charge, so a history is never cut.

        ``today`` is the date where the user is; without it the states are those of the UTC day.
        """
        today = today or _today()
        rows = {str(row.id): row for row in await self.repo.rules(country)}
        rules = [to_charge_rule(row) for row in rows.values()]
        report = await self._report(rules, today)
        issues: dict[str, list[str]] = {}
        for result in report.results:
            if not result.passed and result.element_ref:
                found = issues.setdefault(result.element_ref, [])
                if result.rule_id not in found:
                    found.append(result.rule_id)
        needle = normalise(search)
        chains = [
            chain
            for chain in group_chains(rules).values()
            if needle in normalise(f"{chain[0].place.label} {chain[0].charge_name} {chain[0].charge_code}")
        ]
        chains.sort(key=lambda c: (c[0].place.key, normalise(c[0].charge_name), c[0].chain_id))
        page = chains[offset : offset + limit]
        shown = [rows[r.id] for chain in page for r in chain]
        names = await self.repo.user_names(v for row in shown for v in (row.entered_by, row.reviewed_by))
        items: list[ChargeResponse] = []
        for chain in page:
            versions = [
                RuleResponse.model_validate(rows[r.id]).model_copy(
                    update={
                        "state": rule_state(r, chain, today),
                        "issues": issues.get(r.id, []),
                        "entered_by_name": names.get(r.entered_by or ""),
                        "reviewed_by_name": names.get(r.reviewed_by or ""),
                    }
                )
                for r in sorted(chain, key=lambda r: -r.version)
            ]
            current, _ = in_force(chain, today)
            first = next((v for v in versions if current is not None and str(v.id) == current.id), None)
            first = first or next((v for v in versions if v.state != "withdrawn"), versions[0])
            items.append(ChargeResponse(chain_id=first.chain_id, current=first, versions=versions))
        return items, len(chains)

    @staticmethod
    def _columns(content: RuleContent) -> dict[str, Any]:
        columns = content.model_dump(
            include=set(RuleContent.model_fields) - {"brackets"},
        )
        columns["brackets"] = [
            {
                "up_to": None if b.up_to is None else plain(b.up_to),
                "rate_pct": None if b.rate_pct is None else plain(b.rate_pct),
            }
            for b in content.brackets
        ]
        return columns

    async def create_rule(self, data: RuleCreate, user_id: str | None) -> LocalChargeRule:
        rule_id = uuid.uuid4()
        row = LocalChargeRule(
            id=rule_id,
            chain_id=rule_id,
            version=1,
            country=data.country,
            region=data.region,
            municipality=data.municipality,
            charge_code=data.charge_code,
            charge_name=data.charge_name,
            entered_by=user_id,
            **self._columns(data),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def _row(self, rule_id: uuid.UUID) -> LocalChargeRule:
        row = await self.repo.rule(rule_id)
        if row is None:
            raise _not_found("Local charge")
        return row

    async def add_version(self, rule_id: uuid.UUID, data: RuleContent, user_id: str | None) -> LocalChargeRule:
        """Store a changed rule as the next version. Place and charge stay those of the chain.

        Only the newest version that is not withdrawn can be changed: whoever opened an older one
        has not seen what replaced it.
        """
        old = await self._row(rule_id)
        chain = await self.repo.chain(old.chain_id)
        if any(r.version > old.version and r.withdrawn_at is None for r in chain):
            raise _closed()
        row = LocalChargeRule(
            chain_id=old.chain_id,
            version=chain[-1].version + 1,
            supersedes_id=old.id,
            country=old.country,
            region=old.region,
            municipality=old.municipality,
            charge_code=old.charge_code,
            charge_name=old.charge_name,
            entered_by=user_id,
            **self._columns(data),
        )
        try:
            async with self.session.begin_nested():
                self.session.add(row)
        except IntegrityError as exc:  # someone stored the same version number a moment earlier
            raise _closed() from exc
        return row

    async def review(self, rule_id: uuid.UUID, user_id: str | None) -> LocalChargeRule:
        """Mark a version as compared with its source, by someone other than the person who entered it.

        Refused while one of its errors is open.
        """
        row = await self._row(rule_id)
        if row.reviewed_at is not None or row.withdrawn_at is not None:
            raise _closed()
        if row.entered_by is not None and row.entered_by == user_id:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("local_charges.errors.self_review"))
        rules = await self.charge_rules(row.country)
        # Judge the table as it would stand after this review: a waiting version only then takes over.
        after = [replace(r, reviewed=True, reviewed_by=user_id) if r.id == str(row.id) else r for r in rules]
        chain = [r for r in after if r.chain_id == str(row.chain_id)]
        if not any(r.id == str(row.id) for r in open_versions(chain)):
            raise _closed()
        report = await self._report(after)
        blocking = [
            r.rule_id
            for r in report.results
            if not r.passed and r.severity == Severity.ERROR and r.element_ref == str(row.id)
        ]
        if blocking:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=t("local_charges.errors.not_ready"))
        row.reviewed_by = user_id
        row.reviewed_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def withdraw(self, rule_id: uuid.UUID, reason: str, user_id: str | None) -> LocalChargeRule:
        """Take a version out of use. It stays in the history with the reason."""
        row = await self._row(rule_id)
        if row.withdrawn_at is not None:
            raise _closed()
        row.withdrawn_by = user_id
        row.withdrawn_at = datetime.now(UTC)
        row.withdrawn_reason = reason
        await self.session.flush()
        return row

    async def validate(self, country: str | None) -> dict[str, Any]:
        """Run the rule set over the table, or over one country of it."""
        report = await self._report(await self.charge_rules(country))
        return {
            **report.summary(),
            "results": [
                {
                    "rule_id": r.rule_id,
                    "severity": r.severity.value,
                    "passed": r.passed,
                    "message": r.message,
                    "suggestion": r.suggestion,
                    "element_ref": r.element_ref,
                }
                for r in report.results
            ],
        }

    async def charge_names(self, country: str) -> ChargeNames:
        """Charge names to offer: those the country's market pack declares, then those already entered."""
        rules = [r for r in await self.charge_rules(country) if not r.withdrawn]
        names: dict[str, ChargeName] = {}
        for pack in packs_for_country(country):
            for kind in pack.get("local_charge_kinds") or []:
                names[kind["code"]] = ChargeName(code=kind["code"], name=kind["name"], base=kind.get("default_base"))
        for rule in rules:
            names.setdefault(rule.charge_code, ChargeName(code=rule.charge_code, name=rule.charge_name, base=rule.base))
        return ChargeNames(names=list(names.values()), bases=sorted({r.base for r in rules}))

    # ── Calculation ──────────────────────────────────────────────────────────

    async def calculate(self, data: CalculateRequest) -> dict[str, Any]:
        """The charges for a site and a day. A charge the country's pack names and nobody entered is "missing"."""
        expected = [
            (kind["code"], kind["name"])
            for pack in packs_for_country(data.country)
            for kind in pack.get("local_charge_kinds") or []
        ]
        return calculate_place(
            await self.charge_rules(data.country),
            Place(data.country, data.region, data.municipality),
            data.on,
            dict(data.bases),
            data.currency,
            exemptions=data.exemptions,
            expected=expected,
        )

    async def save_calculation(self, data: CalculationCreate, user_id: str | None) -> LocalChargeCalculation:
        """Calculate on the server and keep the result with the versions it used."""
        result = await self.calculate(data)
        row = LocalChargeCalculation(
            project_id=data.project_id,
            country=data.country,
            region=data.region,
            municipality=data.municipality,
            on_date=data.on,
            currency=data.currency,
            bases={code: plain(amount) for code, amount in data.bases.items()},
            exemptions=list(data.exemptions),
            charges=result["charges"],
            total=Decimal(result["total"]),
            provisional_total=Decimal(result["provisional_total"]),
            complete=result["complete"],
            created_by=user_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_calculation(self, calculation_id: uuid.UUID) -> LocalChargeCalculation:
        row = await self.repo.calculation(calculation_id)
        if row is None:
            raise _not_found("Calculation")
        return row

    async def list_calculations(
        self, project_id: uuid.UUID, offset: int, limit: int
    ) -> tuple[list[CalculationResponse], int]:
        """Saved results, newest first, each compared with what the rules say now."""
        rows, total = await self.repo.calculations(project_id, offset, limit)
        items: list[CalculationResponse] = []
        for row in rows:
            now = await self.calculate(
                CalculateRequest(
                    country=row.country,
                    region=row.region,
                    municipality=row.municipality,
                    on=row.on_date,
                    currency=row.currency,
                    bases=row.bases,
                    exemptions=row.exemptions,
                )
            )
            items.append(
                CalculationResponse.model_validate(row).model_copy(
                    update={"outdated": _fingerprint(now["charges"]) != _fingerprint(row.charges)}
                )
            )
        return items, total

    async def delete_calculation(self, row: LocalChargeCalculation) -> None:
        await self.session.delete(row)
        await self.session.flush()


def _fingerprint(charges: Iterable[dict[str, Any]]) -> set[tuple[Any, ...]]:
    """What decides a result: the status of each charge and the version behind it."""
    return {(c["charge_code"], c["status"], c.get("rule_id"), c.get("amount")) for c in charges}
