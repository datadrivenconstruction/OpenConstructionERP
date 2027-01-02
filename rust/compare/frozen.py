"""A payment certificate that Python has certified: the rows `freeze_document` leaves."""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal
from types import MappingProxyType

from kit import World


async def freeze(world: World, kind: str, document: str, project: str, amount: str, on: date) -> None:
    """Certify a lump-sum certificate with one row of this amount, without taxes of its own."""
    from app.modules.contracts import certificate_taxes, hakedis, hakedis_document

    source = hakedis_document.CertificateSource(
        kind=kind,
        source_id=uuid.UUID(document),
        project_id=uuid.UUID(project),
        reference="frozen",
        status="certified",
        editable=False,
        settled=True,
        country_code="TR",
        subdivision_code=None,
        currency="TRY",
        flavour="lump_sum",
        position=1,
        period_start=on.replace(day=1),
        period_end=on,
        tax_date=on,
        project_name="Frozen project",
        contract_number="F-1",
        contract_title="Frozen contract",
        employer=hakedis.CertificateParty("Employer", "1", "Office", "Street 1"),
        contractor=hakedis.CertificateParty("Contractor"),
        lines=(
            hakedis.CertificateWorkLine(
                code="1",
                description="Work",
                unit="",
                contract_quantity=None,
                previous_quantity=None,
                period_quantity=None,
                unit_price=None,
                contract_amount=Decimal(amount) * 2,
                weight_pct=Decimal("100"),
                previous_pct=Decimal("0"),
                period_pct=Decimal("50"),
                stated_previous_amount=Decimal("0"),
                stated_period_amount=Decimal(amount),
            ),
        ),
        retention_percent=Decimal("5"),
        terms={},
        direction="withheld_by_us",
    )
    settings = hakedis_document.settings_for(source)
    figures = hakedis_document._input(
        source,
        settings,
        manual=hakedis.manual_lines_for(settings, {}),
        previous_total=Decimal("0"),
        previous_reason="",
        previous_params={},
        is_final=False,
        taxes=certificate_taxes.held_result("taxes_not_stored"),
        tax_status="confirmed",
        conditions={},
    )
    certificate = hakedis.compute_certificate(figures)
    shown = hakedis_document.HakedisDocument(
        source=source,
        cert=certificate,
        settings=settings,
        frozen=False,
        taxes=hakedis_document.TaxView(
            available=True,
            stored=True,
            status="confirmed",
            stale=False,
            expected_net_amount=Decimal(amount),
            expected_stamp_duty_base=Decimal(amount),
            vat_rate_pct=Decimal("20"),
            document_date=on,
            direction="withheld_by_us",
            choices=MappingProxyType(
                {name: hakedis_document.tax_choice(settings, name) for name in certificate_taxes.TAX_CHOICE_KINDS}
            ),
            buyer_is_designated=None,
            work_value_incl_vat=None,
            work_value_note="",
        ),
        issue_date=on,
        carried_total=Decimal(amount),
        conditions={"tr": {"vat_withholding": "Koşul"}, "en": {"vat_withholding": "Condition"}},
    )
    basis = hakedis_document.snapshot_of(shown, frozen_at="2026-02-01T10:00:00+00:00")
    rows = [("@document", "value", Decimal(amount), basis)]
    rows += [(line.key, line.status, line.amount, dict(line.basis)) for line in certificate.summary]
    for key, status, value, noted in rows:
        await world.fill(
            "oe_contracts_certificate_line",
            source_kind=kind,
            source_id=document,
            line_key=key,
            calc_status=status,
            amount=value,
            basis=json.dumps(noted),
            frozen=True,
        )
