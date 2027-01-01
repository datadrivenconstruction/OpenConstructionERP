"""Property development: one development with everything under it, and a few beside it."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import shipped
from kit import (
    UNKNOWN,
    Case,
    Reader,
    World,
    as_sent,
)

PREFIX = "oe_property_dev_"
#: Children first, so that the rows can be removed in this order.
#: Python reads the tenant of everybody but an administrator from the token.
READERS = {"/api/v1/property-dev/dashboards/broker-performance/": Reader((), refused=0)}

NAMES = [
    "price_list_entry",
    "buyer_selection_item",
    "instalment",
    "payment_schedule",
    "contract_party",
    "sales_contract",
    "reservation",
    "lead",
    "commission_accrual",
    "commission_agreement",
    "broker_licence",
    "broker",
    "escrow_transaction",
    "escrow_account",
    "pricing_rule",
    "price_list",
    "price_matrix",
    "house_type_catalogue",
    "warranty_claim",
    "snag",
    "handover_doc",
    "handover",
    "buyer_selection",
    "buyer",
    "buyer_option",
    "buyer_option_group",
    "plot",
    "block",
    "phase",
    "house_type_variant",
    "house_type",
    "development",
]
#: The quote says when it was made.
MOMENTS = {
    "/api/v1/property-dev/price-lists/{price_list}/quote/": "computed_at",
    "/api/v1/property-dev/price-lists/{own_list}/quote/": "computed_at",
}
#: Of a development everybody may open. The first cases are about one of ann alone.
BASE = {
    **{
        f"/api/v1/property-dev/dashboards/{board}": f"/api/v1/property-dev/dashboards/{board}?dev_id={{dev}}"
        for board in (
            "inventory-heatmap",
            "sales-velocity",
            "cashflow-waterfall",
            "inventory-ageing",
            "funnel-conversion",
        )
    },
    "/api/v1/property-dev/price-matrices/{matrix_id}/preview-on-plot/{plot_id}": (
        "/api/v1/property-dev/price-matrices/{matrix}/preview-on-plot/{p1}"
    ),
    "/api/v1/property-dev/price-lists/{price_list_id}/quote/": (
        "/api/v1/property-dev/price-lists/{price_list}/quote/?plot_id={p1}&quote_date=2026-01-01"
    ),
}
TABLES = ["oe_propdev_portal_token"] + [PREFIX + name for name in NAMES] + ["oe_contacts_contact"]
ROOT = "/api/v1/property-dev/"
ZERO = Decimal("0")
START = datetime(2026, 1, 1, 8, tzinfo=UTC)

#: What the models fill in by themselves and the database does not.
DEFAULTS: dict[str, dict[str, Any]] = {
    "development": {
        "name": "",
        "total_plots": 0,
        "sales_phase": "planning",
        "status": "active",
        "units": "metric",
    },
    "house_type": {
        "name": "",
        "bedrooms": 0,
        "bathrooms": 0,
        "total_area_m2": ZERO,
        "footprint_m2": ZERO,
        "levels": 1,
        "base_price": ZERO,
        "currency": "",
    },
    "house_type_variant": {"name": "", "modifier_pct": ZERO},
    "plot": {
        "area_m2": ZERO,
        "price_base": ZERO,
        "currency": "",
        "status": "planned",
        "construction_status_percent": ZERO,
    },
    "buyer_option_group": {
        "name": "",
        "group_type": "extras",
        "display_order": 0,
        "allow_multiple": False,
        "freeze_offset_days_before_handover": 60,
    },
    "buyer_option": {
        "name": "",
        "price_delta": ZERO,
        "currency": "",
        "lead_time_days": 0,
        "is_active": True,
    },
    "buyer": {
        "full_name": "",
        "email": "",
        "language": "en",
        "status": "lead",
        "contract_value": ZERO,
        "currency": "",
    },
    "buyer_selection": {"status": "draft", "total_options_value": ZERO},
    "handover": {"snag_count_at_handover": 0, "final_check_passed": False},
    "handover_doc": {"title": "", "is_required": False, "is_delivered": False},
    "snag": {"severity": "minor", "description": "", "status": "open"},
    "warranty_claim": {"category": "defect", "description": "", "status": "raised"},
    "lead": {
        "source": "other",
        "lead_score": ZERO,
        "status": "new",
        "full_name": "",
        "email": "",
        "language": "en",
        "currency": "",
    },
    "reservation": {
        "deposit_amount": ZERO,
        "currency": "",
        "cooling_off_days": 7,
        "status": "active",
    },
    "sales_contract": {
        "governing_law": "",
        "language": "en",
        "total_value": ZERO,
        "currency": "",
        "status": "draft",
        "revision_number": 1,
        "terms_version": "",
    },
    "payment_schedule": {
        "currency": "",
        "total_amount": ZERO,
        "late_fee_pct": ZERO,
        "grace_period_days": 0,
        "status": "active",
    },
    "instalment": {
        "milestone_label": "",
        "milestone_event": "",
        "amount": ZERO,
        "amount_paid": ZERO,
        "status": "pending",
        "late_fee_accrued": ZERO,
    },
    "contract_party": {
        "ownership_pct": ZERO,
        "party_role": "primary",
        "signing_order": 0,
    },
    "phase": {"name": "", "sequence": 0, "status": "planned"},
    "block": {"name": "", "levels_count": 1, "units_per_level": 1, "status": "planned"},
    "broker": {
        "name": "",
        "license_number": "",
        "jurisdiction": "",
        "contact_email": "",
        "default_commission_pct": ZERO,
        "kyc_status": "pending",
        "active": True,
    },
    "broker_licence": {"authority_code": "", "licence_number": "", "status": "active"},
    "commission_agreement": {
        "structure_type": "percent",
        "accrual_trigger": "spa_signed",
        "payout_terms": "net30",
        "withholding_tax_pct": ZERO,
        "currency": "",
        "effective_from": "",
        "status": "draft",
    },
    "commission_accrual": {
        "trigger_event": "",
        "trigger_entity_type": "",
        "base_amount": ZERO,
        "commission_amount": ZERO,
        "currency": "",
        "state": "accrued",
        "withholding_amount": ZERO,
        "net_payable": ZERO,
    },
    "escrow_account": {
        "regulator_ref": "other",
        "regulator_account_number": "",
        "bank_name": "",
        "iban": "",
        "swift_bic": "",
        "currency": "",
        "opened_at": "",
        "is_active": True,
    },
    "escrow_transaction": {
        "direction": "credit",
        "amount": ZERO,
        "currency": "",
        "source_type": "instalment",
        "source_reference": "",
        "transaction_date": "",
        "reconciliation_state": "unreconciled",
    },
    "price_matrix": {
        "name": "",
        "base_price_per_m2": ZERO,
        "currency": "",
        "effective_from": "",
        "status": "draft",
        "version": 1,
    },
    "house_type_catalogue": {"name": ""},
    "price_list": {"name": ""},
    "pricing_rule": {"name": ""},
    "price_list_entry": {},
    "buyer_selection_item": {"quantity": 1, "currency": "", "included_in_production": False},
}


async def seed(world: World) -> None:
    ids = world.objects
    made = 0

    async def add(table: str, key: str = "", **values: Any) -> str:
        nonlocal made
        made += 1
        at = START + timedelta(minutes=made)
        row = {**DEFAULTS[table], "created_at": at, "updated_at": at, **values}
        row_id = await world.add(PREFIX + table, **row)
        if key:
            ids[key] = row_id
        return row_id

    for name, project in (
        ("dev", "shared"),
        ("bare_plot", "shared"),
        ("own_dev", "mine"),
        ("far_dev", "foreign"),
        ("firm_dev", "company"),
        ("old_dev", "archived"),
    ):
        await add(
            "development",
            name,
            project_id=world.projects[project],
            code=name,
            name=f"Gärten {name}",
        )
    await world.db.execute(
        f"UPDATE {PREFIX}development SET currency = 'EUR', total_area_m2 = 1250.50, latitude = 48.1372,"
        ' start_date = \'2026-03-01\', metadata = \'{"note": "ü", "n": 3}\' WHERE id = $1',
        ids["dev"],
    )
    dev = ids["dev"]

    await add(
        "house_type",
        "ht",
        development_id=dev,
        code="B",
        bedrooms=3,
        total_area_m2=Decimal("120.50"),
        base_price=Decimal("450000.00"),
        currency="EUR",
    )
    await add("house_type", "spare_type", development_id=dev, code="A")
    await add(
        "house_type_variant",
        "variant",
        house_type_id=ids["ht"],
        code="V2",
        modifier_pct=Decimal("-2.50"),
    )
    await add("house_type_variant", "spare_variant", house_type_id=ids["ht"], code="V1")

    await add("phase", "phase", development_id=dev, code="P1", sequence=2)
    await add("phase", development_id=dev, code="P0", sequence=1)
    await add("block", "block", phase_id=ids["phase"], code="B2", name="Nord")
    await add("block", "block_a", phase_id=ids["phase"], code="A1", name="Süd", levels_count=4)

    plots = [
        (
            "p1",
            "01",
            "sold",
            "block",
            2,
            "04",
            "EUR",
            "350000.00",
            "85.25",
            "2026-05-10",
        ),
        (
            "p2",
            "02",
            "handed_over",
            "block",
            2,
            "02",
            "",
            "0.00",
            "0.00",
            "2026-05-09T23:00:00",
        ),
        ("p3", "03", "ready", "block", -1, None, "GBP", "199999.99", "40.00", None),
        ("p4", "04", "planned", "block_a", None, " ", "", "1.50", "1.00", ""),
        ("p5", "05", "reserved", None, 3, "1", "", "10.00", "2.00", "2027-01-01"),
        ("p6", "06", "held", None, None, None, "", "0.00", "0.00", None),
    ]
    for (
        name,
        number,
        status,
        block,
        level,
        position,
        currency,
        price,
        area,
        deadline,
    ) in plots:
        await add(
            "plot",
            name,
            development_id=dev,
            plot_number=number,
            status=status,
            block_id=ids[block] if block else None,
            level_in_block=level,
            position_on_floor=position,
            currency=currency,
            price_base=Decimal(price),
            area_m2=Decimal(area),
            bedrooms=2,
            reservation_deadline=deadline,
            house_type_id=ids["ht"],
            house_type_label="Typ B",
        )
    await add("plot", "far_plot", development_id=ids["far_dev"], plot_number="F1")

    await add("buyer_option_group", "group", development_id=dev, code="floor", display_order=2)
    await add("buyer_option_group", "spare_group", development_id=dev, code="bath", display_order=1)
    await add(
        "buyer_option",
        "option",
        group_id=ids["group"],
        code="oak",
        price_delta=Decimal("1500.00"),
        currency="EUR",
    )
    await add(
        "buyer_option",
        "spare_option",
        group_id=ids["group"],
        code="ash",
        price_delta=Decimal("-100.00"),
        is_active=False,
    )

    ids["person"] = await world.add(
        "oe_contacts_contact",
        contact_type="client",
        is_platform_user=False,
        is_active=True,
        first_name="Zoë",
        last_name="Muster",
        primary_email="z@example.com",
        country_code="DE",
        module_tags=json.dumps(["property_dev"]),
    )
    ids["firm"] = await world.add(
        "oe_contacts_contact",
        contact_type="client",
        is_platform_user=False,
        is_active=True,
        company_name="Muster",
    )
    buyers = [
        ("buyer", "p1", "contracted", "1234567.89", "EUR", "person", "2026-05-20"),
        ("buyer2", "p2", "completed", "0.11", " EUR ", "firm", None),
        ("buyer3", "p3", "contracted", "99.00", "GBP", None, None),
        ("buyer4", "p5", "reserved", "5.00", "", None, None),
    ]
    for name, plot, status, value, currency, contact, freeze in buyers:
        await add(
            "buyer",
            name,
            development_id=dev,
            plot_id=ids[plot],
            status=status,
            contract_value=Decimal(value),
            currency=currency,
            full_name=f"Käufer {name}",
            email=f"{name}@example.com",
            contact_id=ids[contact] if contact else None,
            freeze_deadline=freeze,
            contract_signed_at="2026-04-01T10:00:00" if name == "buyer3" else None,
        )
    await add(
        "buyer_selection",
        "selection",
        buyer_id=ids["buyer"],
        total_options_value=Decimal("1500.00"),
    )
    await add("buyer_selection", "locked_selection", buyer_id=ids["buyer"], status="locked")

    await add(
        "handover",
        "handover",
        plot_id=ids["p1"],
        completed_at="2024-02-29T10:00:00",
        scheduled_at="2024-02-28",
        final_check_passed=True,
    )
    await add("handover", "handover2", plot_id=ids["p2"], scheduled_at="2026-09-01")
    for doc_type, required, delivered in (
        ("warranty", True, False),
        ("manual", True, True),
        ("plan", False, False),
    ):
        await add(
            "handover_doc",
            "doc" if doc_type == "plan" else "",
            handover_id=ids["handover"],
            doc_type=doc_type,
            is_required=required,
            is_delivered=delivered,
            title=doc_type,
        )
    await add("snag", "snag", handover_id=ids["handover"], description="Kratzer")
    await add("snag", handover_id=ids["handover"], status="fixed", severity="major")
    for name, category, raised, status, severity in (
        ("claim", "defect", "2025-02-28T12:00:00", "raised", "minor"),
        ("claim2", "defect", "2025-03-01", "rejected", "major"),
        ("claim3", "structural", "2033-12-31", "accepted", "major"),
        ("claim4", "mep", None, "under_review", "minor"),
    ):
        await add(
            "warranty_claim",
            name,
            plot_id=ids["p1"],
            buyer_id=ids["buyer"],
            handover_id=ids["handover"],
            category=category,
            raised_at=raised,
            status=status,
            severity=severity,
        )

    await add(
        "lead",
        "lead",
        development_id=dev,
        full_name="Interessent",
        email="l@example.com",
        source="web",
        contact_id=ids["person"],
        lead_score=Decimal("7.50"),
        assigned_agent_user_id=world.people["ben"],
    )
    await add("lead", "spare_lead", development_id=dev, status="qualified")
    await add(
        "reservation",
        "reservation",
        plot_id=ids["p5"],
        reservation_number="R-1",
        deposit_amount=Decimal("5000.00"),
        currency="EUR",
        buyer_id=ids["buyer4"],
        lead_id=ids["lead"],
    )
    await add("reservation", plot_id=ids["p5"], reservation_number="R-0", status="expired")
    await add(
        "sales_contract",
        "contract",
        plot_id=ids["p1"],
        contract_number="C-1",
        reservation_id=ids["reservation"],
        total_value=Decimal("1234567.89"),
        currency="EUR",
    )
    await add(
        "sales_contract",
        "contract2",
        plot_id=ids["p2"],
        contract_number="C-2",
        status="signed",
    )
    await add(
        "payment_schedule",
        "schedule",
        sales_contract_id=ids["contract"],
        currency="EUR",
        total_amount=Decimal("1234567.89"),
        late_fee_pct=Decimal("1.25"),
    )
    await add("payment_schedule", sales_contract_id=ids["contract2"], status="draft")
    # Drafts: one with nothing under it, one with a schedule and no money paid.
    await add("sales_contract", "bare_contract", plot_id=ids["p6"], contract_number="C-3")
    await add("sales_contract", "planned_contract", plot_id=ids["p6"], contract_number="C-4")
    await add("payment_schedule", sales_contract_id=ids["planned_contract"], status="draft")
    await add(
        "instalment",
        "instalment",
        schedule_id=ids["schedule"],
        sequence=2,
        amount=Decimal("1000000.00"),
    )
    await add(
        "instalment",
        schedule_id=ids["schedule"],
        sequence=1,
        amount=Decimal("234567.89"),
        amount_paid=Decimal("234567.89"),
        status="paid",
    )
    await add(
        "contract_party",
        "party",
        sales_contract_id=ids["contract"],
        buyer_id=ids["buyer"],
        ownership_pct=Decimal("60.00"),
        signing_order=2,
    )
    await add(
        "contract_party",
        sales_contract_id=ids["contract"],
        buyer_id=ids["buyer2"],
        ownership_pct=Decimal("40.00"),
        signing_order=1,
    )

    await add(
        "broker",
        "broker",
        name="Makler",
        license_number="L1",
        default_commission_pct=Decimal("3.00"),
    )
    await add("broker", "idle_broker", name="Still", license_number="L2")
    await add("broker", "tenant_broker", name="Anderswo", license_number="L3", tenant_id=UNKNOWN)
    for number, until in (("B", "2027-01-01"), ("A", None), ("C", "2025-01-01")):
        await add(
            "broker_licence",
            f"licence_{number.lower()}",
            broker_id=ids["broker"],
            licence_number=number,
            valid_to=date.fromisoformat(until) if until else None,
        )
    await add(
        "commission_agreement",
        "agreement",
        broker_id=ids["broker"],
        development_id=dev,
        status="active",
        effective_from="2026-01-01",
        effective_to="2026-12-31",
        currency="EUR",
    )
    await add(
        "commission_agreement",
        broker_id=ids["broker"],
        status="active",
        effective_from="2026-06-01",
    )
    for state, amount in (("accrued", "300.00"), ("paid", "0.00")):
        await add(
            "commission_accrual",
            agreement_id=ids["agreement"],
            broker_id=ids["broker"],
            state=state,
            commission_amount=Decimal(amount),
            net_payable=Decimal(amount),
            currency="EUR",
        )

    await add(
        "escrow_account",
        "account",
        development_id=dev,
        currency="EUR",
        regulator_ref="rera",
    )
    await add("escrow_account", "empty_account", development_id=dev, currency="CHF")
    await add("escrow_account", "settled_account", development_id=dev, currency="EUR")
    await add(
        "escrow_transaction",
        "settled_transaction",
        escrow_account_id=ids["settled_account"],
        direction="credit",
        amount=Decimal("5.00"),
        transaction_date="2026-01-10",
        reconciliation_state="matched",
        currency="EUR",
    )
    for direction, amount, day, state in (
        ("credit", "1000.00", "2026-01-10", "reconciled"),
        ("credit", "0.10", "2026-02-10", "unreconciled"),
        ("debit", "1000.10", "2026-03-10", "unreconciled"),
    ):
        await add(
            "escrow_transaction",
            "transaction",
            escrow_account_id=ids["account"],
            direction=direction,
            amount=Decimal(amount),
            transaction_date=day,
            reconciliation_state=state,
            currency="EUR",
        )

    await add(
        "price_matrix",
        "matrix",
        development_id=dev,
        base_price_per_m2=Decimal("5200.00"),
        currency="EUR",
        effective_from="2026-01-01",
    )
    await add("price_matrix", development_id=dev, effective_from="2026-01-01", version=2)
    await add("price_list", "price_list", development_id=dev, name="2026")
    await add("price_list", development_id=dev, name="2027")
    for name, priority, active, starts, ends, most, used in (
        ("later", 2, True, "2027-01-01", None, None, 0),
        ("now", 1, True, "2026-01-01", "2026-06-30", 3, 2),
        ("spent", 1, True, "2026-01-01", None, 1, 1),
        ("off", 0, False, "2026-01-01", None, None, 0),
    ):
        await add(
            "pricing_rule",
            "rule" if name == "later" else "",
            price_list_id=ids["price_list"],
            name=name,
            priority=priority,
            active=active,
            rule_type="early_bird",
            adjustment_pct=Decimal("-2.50"),
            effective_from=starts,
            effective_to=ends,
            max_uses=most,
            times_used=used,
        )

    await add(
        "house_type_catalogue",
        "preset",
        code="T1",
        country_code="DE",
        is_preset=True,
        name="Reihenhaus",
    )
    await add("house_type_catalogue", code="T2", is_preset=True)
    await add(
        "house_type_catalogue",
        "tenant_entry",
        code="T1",
        country_code="DE",
        project_id=world.projects["shared"],
        is_preset=False,
        name="Eigenes",
    )
    await sales(world, add)
    await offers(world, add)
    await links(world)


async def sales(world: World, add: Any) -> None:
    """Sales for the boards: of ann, of somebody else and of an archived project."""
    ids = world.objects
    await add("broker", "gone_broker", name="Zoë & Söhne", license_number="L5", active=False)
    await add("broker", "blank_broker", license_number="L4")
    await add("commission_agreement", "gone_agreement", broker_id=ids["gone_broker"], status="active")
    for state, amount, currency in (("approved", "12.50", "CHF"), ("cancelled", "99.00", "EUR"), ("paid", "1.00", "")):
        await add(
            "commission_accrual",
            agreement_id=ids["gone_agreement"],
            broker_id=ids["gone_broker"],
            state=state,
            commission_amount=Decimal(amount),
            currency=currency,
        )

    def on(day: str) -> datetime:
        return datetime.fromisoformat(day).replace(tzinfo=UTC)

    # Development, plot, source, cost, broker, met, reserved, status, metadata, signed, status, value, currency, handed.
    rows: list[tuple[Any, ...]] = [
        ("own_dev", "S1", "web_form", "100.00", "broker", "2025-01-05", "2025-01-20T09:00:00.000120", "converted", {},
         "2025-02-20", "signed", "250000.00", "EUR", "2025-09-01T10:00:00"),
        ("own_dev", "S2", "web_form", "33.35", "gone_broker", "2025-01-10", "2025-01-31T23:30:00", "converted", {},
         "2025-03-01", "countersigned", "250000.00", "CHF", None),
        ("own_dev", "S3", "walk_in", None, "broker", "2025-02-01", "2025-02-02", "cancelled",
         {"cancelled_at": "2025-03-20T08:00:00"}, None, None, None, None, None),
        ("own_dev", "S4", None, None, None, None, "2025-02-03", "expired", {"expired_at": "unbekannt"},
         "", "registered", "7.00", "", "2024-01-01"),
        ("own_dev", "S5", "referral", None, "idle_broker", "2026-02-01", None, None, None,
         None, None, None, None, None),
        ("far_dev", "S6", "portal", "5.00", "gone_broker", "2025-01-02", "2025-01-03", "converted", {},
         "2025-01-04", "signed", "9000000.00", "EUR", "2025-01-05"),
        ("old_dev", "S7", "broker", "5.00", None, "2025-01-02", "2025-01-03", "converted", {},
         "2025-01-04", "signed", "8000000.00", "USD", "2025-01-05"),
    ]  # fmt: skip
    for dev, number, source, cost, broker, met, reserved, state, meta, *sale in rows:
        signed, sealed, value, currency, handed = sale
        plot = await add("plot", f"plot_{number}", development_id=ids[dev], plot_number=number)
        lead = reservation = None
        if source:
            lead = await add(
                "lead",
                f"lead_{number}",
                development_id=ids[dev],
                source=source,
                source_cost=Decimal(cost) if cost else None,
                broker_id=ids[broker] if broker else None,
                email="o@example.com",
                created_at=on(met),
            )
        if reserved:
            reservation = await add(
                "reservation",
                f"reservation_{number}",
                plot_id=plot,
                lead_id=lead,
                reservation_number=f"R-{number}",
                status=state,
                metadata=json.dumps(meta),
                created_at=on(reserved),
            )
        if sealed:
            await add(
                "sales_contract",
                f"contract_{number}",
                plot_id=plot,
                reservation_id=reservation,
                contract_number=f"C-{number}",
                signing_date=signed,
                status=sealed,
                total_value=Decimal(value),
                currency=currency,
            )
        if handed:
            await add("handover", f"handover_{number}", plot_id=plot, scheduled_at=handed[:10], completed_at=handed)

    await add(
        "buyer",
        "own_buyer",
        development_id=ids["own_dev"],
        plot_id=ids["plot_S1"],
        full_name="Käufer Ö",
        email="o@example.com",
        status="contracted",
    )
    await world.db.execute(
        f"UPDATE {PREFIX}reservation SET buyer_id = $1, deposit_amount = 10.50, currency = 'EUR',"
        " deposit_paid_at = '2025-01-21T10:00:00.5+00' WHERE id = $2",
        ids["own_buyer"],
        ids["reservation_S1"],
    )
    await add("reservation", plot_id=ids["plot_S1"], buyer_id=ids["own_buyer"], reservation_number="R-9")
    for contract, share in (("contract_S1", "60.00"), ("contract_S4", "0.00")):
        await add(
            "contract_party",
            sales_contract_id=ids[contract],
            buyer_id=ids["own_buyer"],
            ownership_pct=Decimal(share),
        )
    await add("payment_schedule", "own_schedule", sales_contract_id=ids["contract_S1"], currency="EUR")
    await add("payment_schedule", "paid_schedule", sales_contract_id=ids["contract_S4"])
    for schedule, order, status, due in (
        ("own_schedule", 1, "paid", "2025-04-01"),
        ("own_schedule", 2, "pending", "2025-03-01"),
        ("own_schedule", 3, "pending", ""),
        ("paid_schedule", 1, "paid", None),
    ):
        await add("instalment", schedule_id=ids[schedule], sequence=order, status=status, due_date=due)
    for status, reported in (("fixed", "2025-09-01"), ("open", "2025-09-02T07:00:00"), ("open", None)):
        await add("snag", handover_id=ids["handover_S1"], status=status, reported_at=reported)
    for raised, closed in (("2025-11-01", "2025-12-01"), ("2025-11-02", None), (None, "2025-12-02"), ("", "")):
        await add(
            "warranty_claim",
            plot_id=ids["plot_S1"],
            buyer_id=ids["own_buyer"],
            category="mep",
            raised_at=raised,
            closed_at=closed,
        )
    await add("buyer", "far_buyer", development_id=ids["far_dev"], full_name="Fremd")


async def offers(world: World, add: Any) -> None:
    """What ann has on offer: units by building, how long they wait, their prices and the money due."""
    ids = world.objects
    own, now = ids["own_dev"], datetime.now(UTC)
    await world.db.execute(
        f'UPDATE {PREFIX}development SET metadata = \'{{"currency": "CHF"}}\' WHERE id = $1',
        own,
    )
    await add("phase", "own_phase", development_id=own, code="P1", name="Erste", sequence=2, status="active")
    await add("phase", development_id=own, code="P2", sequence=1)
    await add("block", "own_block", phase_id=ids["own_phase"], code="b", name="Süd", levels_count=0, orientation="S")
    await add("block", phase_id=ids["own_phase"], code="B", name="Nord", levels_count=3, units_per_level=2)
    await add("house_type", "own_type", development_id=own, code="X", name="Eckhaus")
    await add(
        "house_type_variant", "own_variant", house_type_id=ids["own_type"], code="V", modifier_pct=Decimal("3.33")
    )
    await add("house_type", "far_type", development_id=ids["far_dev"], code="F", name="Fremd")
    await add(
        "plot", development_id=ids["far_dev"], plot_number="F2", house_type_id=ids["far_type"], house_type_label="Fremd"
    )
    await add("lead", development_id=ids["far_dev"], preferred_house_type_id=ids["far_type"], status="visited")

    # Number, block, level, position, status, days on offer, price, area, metadata.
    plots: list[tuple[Any, ...]] = [
        ("Q1", True, 2, "b", "ready", 0, "123456.75", "88.88", {"view": "park", "corner": True, "phase_code": "P1"}),
        ("Q2", True, 2, "a", "ready", 29, "100000.00", "50.00", {"view": "sea", "floor": 4}),
        ("Q3", True, None, "z", "planned", 30, "0.00", "0.00", {"is_corner": "Yes"}),
        ("Q4", True, -1, None, "held", 59, "1.05", "10.10", {}),
        ("Q5", False, 5, None, "ready", 60, "2.00", "1.00", {}),
        ("Q6", False, 1, None, "reserved", 90, "3.00", "1.00", {"note": "ü"}),
        ("Q7", False, 1, None, "sold", 400, "4.00", "1.00", {}),
        ("Q8", False, 1, None, "reserved", 5, "5.00", "1.00", {}),
    ]
    for number, inside, level, position, status, days, price, area, noted in plots:
        await add(
            "plot",
            f"plot_{number}",
            development_id=own,
            plot_number=number,
            block_id=ids["own_block"] if inside else None,
            level_in_block=level,
            position_on_floor=position,
            status=status,
            price_base=Decimal(price),
            area_m2=Decimal(area),
            currency="CHF" if inside else "",
            metadata=json.dumps(noted),
            house_type_id=ids["own_type"] if number in ("Q1", "Q5") else None,
            house_type_variant_id=ids["own_variant"] if number == "Q1" else None,
            orientation="S" if number == "Q1" else None,
            view_type=" Sea " if number == "Q2" else None,
            created_at=now - timedelta(days=days),
        )

    # A plot waits for its contract while its reservation lives and no contract is open.
    for number, status, until, contract in (
        ("Q5", "active", None, None),
        ("Q6", "active", "2099-01-01", "cancelled"),
        ("Q8", "active", "2099-01-01", "draft"),
        ("Q3", "active", "2020-01-01", None),
        ("Q2", "expired", None, None),
    ):
        await add(
            "reservation",
            f"held_{number}",
            plot_id=ids[f"plot_{number}"],
            reservation_number=f"H-{number}",
            status=status,
            expires_at=until,
            created_at=now - timedelta(days=3),
        )
        if contract:
            await add(
                "sales_contract",
                f"sale_{number}",
                plot_id=ids[f"plot_{number}"],
                contract_number=f"K-{number}",
                status=contract,
                created_at=now - timedelta(days=2),
            )
    for number, signed, value, currency in (
        ("Q7", (now - timedelta(days=1)).date().isoformat(), "10.05", "CHF"),
        ("Q1", "2024-12-30", "20.10", ""),
        ("Q4", "2024-12-29", "0.05", "EUR"),
    ):
        await add(
            "sales_contract",
            f"sale_{number}",
            plot_id=ids[f"plot_{number}"],
            contract_number=f"K-{number}",
            status="signed",
            signing_date=signed,
            total_value=Decimal(value),
            currency=currency,
            created_at=now - timedelta(days=2),
        )
    await add("handover", plot_id=ids["plot_Q7"], completed_at=now.isoformat())
    for status in ("new", "qualified", "new"):
        await add("lead", development_id=own, status=status, created_at=now - timedelta(days=1))
    # Bought without a contract on file, with one, and without a plot.
    for name, plot, signed, value in (
        ("early_buyer", "plot_Q2", "2025-05-05T10:00:00", "99.99"),
        ("twice_buyer", "plot_Q1", "2025-06-05", "77.77"),
        ("loose_buyer", None, "2025-05-31", "1.01"),
    ):
        await add(
            "buyer",
            name,
            development_id=own,
            plot_id=ids[plot] if plot else None,
            contract_signed_at=signed,
            contract_value=Decimal(value),
            currency="USD",
            metadata=json.dumps({"tags": ["VIP ", "", "ff"]} if name == "early_buyer" else {}),
        )
    await add(
        "reservation", plot_id=ids["plot_Q2"], reservation_number="H-2", buyer_id=ids["early_buyer"], status="converted"
    )

    await add("payment_schedule", "due_schedule", sales_contract_id=ids["sale_Q1"])
    await add("payment_schedule", "dead_schedule", sales_contract_id=ids["sale_Q6"])
    await add("payment_schedule", "void_schedule", sales_contract_id=ids["sale_Q7"], status="cancelled")
    for schedule, order, status, due, amount in (
        ("due_schedule", 1, "paid", "2025-03-15", "100.10"),
        ("due_schedule", 2, "pending", "2025-03-31T00:00:00", "0.05"),
        ("due_schedule", 3, "waived", "2025-03-01", "7.00"),
        ("due_schedule", 4, "pending", "2025-04-01", "5.00"),
        ("due_schedule", 5, "pending", "2025", "6.00"),
        ("dead_schedule", 1, "pending", "2025-03-01", "8.00"),
        ("void_schedule", 1, "pending", "2025-03-01", "9.00"),
    ):
        await add(
            "instalment", schedule_id=ids[schedule], sequence=order, status=status, due_date=due, amount=Decimal(amount)
        )
    await add("escrow_account", "own_account", development_id=own, currency="AED")
    for direction, day, amount, currency in (
        ("credit", "2025-03-02", "40.00", ""),
        ("debit", "2025-03-03", "15.50", "AED"),
        ("credit", "2025-02-28", "1.00", "EUR"),
        ("credit", "2025-12-31", "2.00", "EUR"),
    ):
        await add(
            "escrow_transaction",
            escrow_account_id=ids["own_account"],
            direction=direction,
            transaction_date=day,
            amount=Decimal(amount),
            currency=currency,
        )

    for selection, total in (("locked_selection", "1500.00"), ("locked_selection", "-0.55"), ("selection", "9.00")):
        await add(
            "buyer_selection_item",
            "item" if selection == "selection" else "",
            selection_id=ids[selection],
            option_id=ids["option"],
            unit_price_snapshot=Decimal(total),
            total_price=Decimal(total),
            currency="EUR",
        )

    def rule(kind: str, multiplier: Any = None, **condition: Any) -> dict[str, Any]:
        return {"factor_type": kind, "condition": condition, "multiplier": multiplier}

    rules = [
        rule("floor", "1.050", min=2),
        rule("floor", 1.25, max=-1),
        rule("floor", 9, min=2, max=1),
        rule("orientation", "1.10", value="S"),
        rule("launch_discount", "0.95", before="2026-02-01"),
        rule("floor"),
        rule("garden", 3),
        {"condition": {}, "multiplier": 3},
    ]
    noted = [
        rule("view", 1.07, value="park"),
        rule("view", 5),
        rule("corner", "1.3333", value=True),
        rule("corner", 1.5, value=False),
        rule("phase_escalator", "1.01", phase_code="P1"),
    ]
    for name, development, found in (
        ("own_matrix", own, rules),
        ("noted_matrix", own, rules + noted),
        ("far_matrix", ids["far_dev"], []),
    ):
        await add(
            "price_matrix",
            name,
            development_id=development,
            base_price_per_m2=Decimal("5200.55"),
            currency="CHF",
            effective_from="2026-01-01",
            rules=json.dumps(found),
        )

    await add("price_list", "own_list", development_id=own, name="Liste", currency="CHF")
    await add("price_list", "far_list", development_id=ids["far_dev"], name="Fremd")
    await add(
        "price_list_entry", price_list_id=ids["own_list"], plot_id=ids["plot_Q2"], base_price=Decimal("250000.05")
    )
    for order, (kind, condition, percent, fixed) in enumerate(
        (
            ("early_bird", {"before": "2026-02-01"}, "-5.000", None),
            ("view_premium", {"values": ["Sea", "park"]}, "2.500", None),
            ("floor_premium", {"min_floor": 2}, "0.333", "100.00"),
            ("floor_premium", {"floor": 1}, "50.000", None),
            ("corner_premium", {}, "1.005", None),
            ("size_premium", {"min_area_m2": "50", "max_area_m2": 80.5}, "0", "-10.55"),
            ("size_premium", {}, "50.000", None),
            ("promo_code", {"code": " Launch25 "}, "-25.000", None),
            ("friends_family", {"buyer_tag": "vip"}, "-1.000", "-0.01"),
            ("loyalty", {"prior_purchases_min": 1}, "-2.000", None),
            ("bulk_buy", {}, "50.000", None),
            ("bulk_buy", {"min_plots": 1}, "0", None),
        )
    ):
        await add(
            "pricing_rule",
            price_list_id=ids["own_list"],
            name="" if kind == "loyalty" else f"{kind} {order}",
            rule_type=kind,
            condition_json=json.dumps(condition),
            adjustment_pct=Decimal(percent),
            adjustment_fixed=Decimal(fixed) if fixed else None,
            # Zero counts as a hundred.
            priority=0 if kind == "early_bird" else 20 - order,
            active=True,
            effective_from="",
            times_used=0,
        )


async def links(world: World) -> None:
    ids = world.objects
    later, past = datetime(2099, 1, 1, tzinfo=UTC), datetime(2025, 1, 1, tzinfo=UTC)
    for number, (buyer, until, revoked) in enumerate(
        (
            ("buyer", later, None),
            ("buyer", later, past),
            ("buyer", past, None),
            ("buyer", later, None),
            ("far_buyer", later, None),
        )
    ):
        await world.add(
            "oe_propdev_portal_token",
            buyer_id=ids[buyer],
            sales_contract_id=ids["contract"] if number == 0 else None,
            jwt_id=f"compare-{number}",
            issued_at=START + timedelta(days=number, microseconds=number),
            expires_at=until,
            revoked_at=revoked,
            last_used_at=past if number == 3 else None,
            last_used_ip="192.0.2.7" if number == 3 else None,
            issued_by_user_id=world.people["ann"] if number else None,
        )


def rows(count: int) -> Any:
    return lambda body: len(body) == count


def field(name: str, value: Any) -> Any:
    return lambda body: body[name] == value


def good(path: str, check: Any = None, who: str = "ann", name: str = "") -> Case:
    return Case(name or f"{who}: {path}", ROOT + path, who=who, check=check)


def denied(path: str, who: str = "stranger", status: int = 404) -> Case:
    return Case(f"refused to {who}: {path}", ROOT + path, who=who, expect=status, by="python")


def one(path: str) -> list[Case]:
    """A record by its id: found, someone else's, and not on file."""
    unknown = path[: path.index("{")] + "{nothing}" + path[path.index("}") + 1 :]
    return [good(path), denied(path), denied(unknown, who="ann")]


def listing(path: str, count: int) -> list[Case]:
    return [good(path, rows(count)), denied(path)]


#: The tag of the board of a person without a development, who knows it already.
KNOWN: dict[str, str] = {}


async def know(world: World) -> None:
    board = {"since": None, "until": None, "closed_sales": 0, "stages": []}
    text = json.dumps({"u": world.people["stranger"], "p": board}, sort_keys=True)
    KNOWN["If-None-Match"] = f'"{hashlib.sha256(text.encode()).hexdigest()[:16]}"'


BOARD = "dashboards/"
SPAN = "/?since=2025-01-01&until=2025-01-31"
BOARDS = [
    case
    for board in ("cohort-retention", "time-to-close", "lead-source-attribution", "broker-performance")
    for case in [
        *(
            good(BOARD + board + tail, who="admin")
            for tail in ("/", SPAN, "/?since=2025-02-03", "/?until=2025-02-20", "/?since=2031-01-01")
        ),
        denied(BOARD + board + "/?since=2025-02-30", who="admin", status=422),
        denied(BOARD + board + "/?until=2025-1-1", who="admin", status=422),
        denied(BOARD + board + "/?until=", who="ann", status=422),
    ]
] + [
    case
    for board in ("cohort-retention", "time-to-close", "lead-source-attribution")
    for who in ("ann", "ben", "clerk", "lead", "stranger")
    for case in (good(BOARD + board + "/", who=who), good(BOARD + board + SPAN, who=who))
]


SALES = (
    [
        case
        for board, tails in {
            "inventory-heatmap": ("",),
            "sales-velocity": ("", "&granularity=week", "&granularity=quarter"),
            "cashflow-waterfall": ("", "&start_month=2025-03&months=1", "&start_month=2025-01&months=12", "&months=60"),
            "inventory-ageing": ("",),
            "funnel-conversion": ("", "&period_days=1", "&period_days=365"),
        }.items()
        for case in [
            *(
                good(f"{BOARD}{board}?dev_id={{{development}}}{tail}")
                for development in ("own_dev", "dev", "bare_plot")
                for tail in tails
            ),
            good(BOARD + board + "?dev_id={far_dev}", who="clerk"),
            good(BOARD + board + "?dev_id={firm_dev}", who="lead"),
            denied(BOARD + board + "?dev_id={own_dev}"),
            denied(BOARD + board + "?dev_id={far_dev}", who="ann"),
            denied(BOARD + board + "?dev_id={nothing}", who="ann"),
            denied(BOARD + board, who="ann", status=422),
        ]
    ]
    + [
        denied(BOARD + tail, who="ann", status=422)
        for tail in (
            "sales-velocity?dev_id={own_dev}&granularity=day",
            "cashflow-waterfall?dev_id={own_dev}&start_month=2025-3",
            "cashflow-waterfall?dev_id={own_dev}&months=61",
            "funnel-conversion?dev_id={own_dev}&period_days=0",
            "conversion-funnel/?since=2025-02-30",
            "conversion-funnel/?dev_id=x",
        )
    ]
    + [
        good(
            BOARD + "sales-velocity?dev_id={own_dev}&granularity=week",
            lambda body: (
                [row["period"] for row in body["series"]][:2] == ["2024-W52", "2025-W01"]
                and "USD" in body["currencies"]
            ),
            name="a week of the turn of the year",
        ),
        good(
            BOARD + "cashflow-waterfall?dev_id={own_dev}&start_month=2025-03&months=1",
            lambda body: (
                body["totals"]["scheduled"][0] == {"currency": "", "amount": "100.15"}
                and body["totals"]["actual_collected"] == [{"currency": "AED", "amount": "40.00"}]
                and body["totals"]["actual_disbursed"] == [{"currency": "AED", "amount": "15.50"}]
            ),
            name="the money of one month",
        ),
        good(
            BOARD + "inventory-ageing?dev_id={own_dev}",
            lambda body: (
                {row["plot_number"] for row in body["buckets"][4]["plots"]} >= {"Q5", "Q6"}
                and {row["plot_number"] for row in body["buckets"][1]["plots"]} >= {"Q3", "Q4"}
            ),
            name="plots that wait for a contract",
        ),
        good(
            BOARD + "inventory-heatmap?dev_id={own_dev}",
            lambda body: (
                body["currency"] == "CHF"
                and [phase["code"] for phase in body["phases"]] == ["P2", "P1", "-"]
                and [unit["plot_number"] for unit in body["phases"][1]["blocks"][1]["units"]]
                == ["Q4", "Q3", "Q2", "Q1"]
            ),
            name="units in the order of their building",
        ),
        *(
            good(BOARD + "conversion-funnel/" + tail, who=who)
            for who in ("ann", "admin", "clerk", "lead", "stranger")
            for tail in (
                "",
                "?since=2025-01-01&until=2025-01-31",
                "?plot_type=Typ%20B",
                "?plot_type=",
                "?since=2031-01-01",
            )
        ),
        *(good(BOARD + "conversion-funnel/?dev_id={" + name + "}") for name in ("own_dev", "dev", "bare_plot")),
        good(BOARD + "conversion-funnel/?dev_id={far_dev}", who="clerk"),
        denied(BOARD + "conversion-funnel/?dev_id={own_dev}"),
        denied(BOARD + "conversion-funnel/?dev_id={far_dev}", who="ann"),
        good(
            BOARD + "conversion-funnel/?plot_type=Fremd",
            lambda body: body["steps"][0]["count"] == 0,
            name="ann does not count the leads of others",
        ),
        good(
            BOARD + "conversion-funnel/?plot_type=Fremd",
            lambda body: body["steps"][0]["count"] == body["steps"][1]["count"] == 1,
            who="clerk",
            name="somebody else counts their own lead",
        ),
    ]
)

QUOTE = "price-lists/{own_list}/quote/?plot_id={plot_"
OFFERS = [
    *one("plots/{p1}/configurator"),
    *(good("plots/{" + name + "}/configurator") for name in ("p6", "plot_Q1", "plot_Q4", "plot_S1", "plot_S3")),
    good("plots/{far_plot}/configurator", who="clerk"),
    denied("plots/{far_plot}/configurator", who="ann"),
    good(
        "plots/{p1}/configurator",
        lambda body: body["pricing"]["selections_total"] == "1499.45" and len(body["current_items"]) == 2,
        name="the choices of the latest selection",
    ),
    good(
        "plots/{plot_Q1}/configurator",
        lambda body: body["pricing"]["variant_modifier_value"] == "4111.109775",
        name="the share of a variant",
    ),
    *(
        good("price-matrices/{own_matrix}/preview-on-plot/{" + plot + "}" + day)
        for plot in ("plot_Q1", "plot_Q2", "plot_Q3", "plot_Q4", "p1")
        for day in ("", "?on_date=2026-01-31", "?on_date=2026-02-01", "?on_date=2026-02-31")
    ),
    *(
        good("price-matrices/{noted_matrix}/preview-on-plot/{" + plot + "}")
        for plot in ("plot_Q1", "plot_Q2", "plot_Q6")
    ),
    good(
        "price-matrices/{noted_matrix}/preview-on-plot/{plot_Q1}",
        lambda body: len(body["applied_rules"]) == 6,
        name="six rules hold for a plot",
    ),
    good("price-matrices/{matrix}/preview-on-plot/{p1}", field("applied_rules", [])),
    denied("price-matrices/{own_matrix}/preview-on-plot/{plot_Q1}"),
    denied("price-matrices/{own_matrix}/preview-on-plot/{far_plot}", who="ann"),
    denied("price-matrices/{far_matrix}/preview-on-plot/{plot_Q1}", who="ann"),
    denied("price-matrices/{own_matrix}/preview-on-plot/{nothing}", who="ann"),
    denied("price-matrices/{nothing}/preview-on-plot/{plot_Q1}", who="ann"),
    denied("price-matrices/{own_matrix}/preview-on-plot/{plot_Q1}?on_date=2026-1-1", who="ann", status=422),
    *(
        good(QUOTE + plot + "}" + tail)
        for plot in ("Q1", "Q2", "Q3", "Q4", "Q6")
        for tail in ("", "&quote_date=2026-01-31", "&promo_code=LAUNCH25%20&quote_date=2026-02-01", "&promo_code=")
    ),
    good(
        QUOTE + "Q2}&buyer_id={early_buyer}&promo_code=launch25",
        lambda body: (
            [line["rule_type"] for line in body["lines"]]
            == [
                "base",
                "bulk_buy",
                "loyalty",
                "friends_family",
                "promo_code",
                "size_premium",
                "floor_premium",
                "view_premium",
            ]
        ),
        name="a loyal friend with a code",
    ),  # fmt: skip
    good(QUOTE + "Q2}&buyer_id={loose_buyer}", name="a buyer for the first time"),
    good("price-lists/{price_list}/quote/?plot_id={p1}&quote_date=2026-01-01"),
    denied(QUOTE + "Q1}"),
    denied("price-lists/{far_list}/quote/?plot_id={far_plot}", who="ann"),
    denied("price-lists/{own_list}/quote/?plot_id={far_plot}", who="ann"),
    denied("price-lists/{own_list}/quote/?plot_id={p1}", who="ann"),
    denied("price-lists/{nothing}/quote/?plot_id={plot_Q1}", who="ann"),
    denied("price-lists/{own_list}/quote/", who="ann", status=422),
    denied(QUOTE + "Q1}&quote_date=soon", who="ann", status=422),
]


#: The currency and the rates of the project of ann, as they were before the cases of the revenue.
KEPT: dict[str, Any] = {}


def rated(currency: str, rates: Any, own: str = "") -> Any:
    """The project gets a currency and rates, its development a currency of its own or none."""

    async def change(world: World) -> None:
        project = world.projects["mine"]
        if not KEPT:
            row = await world.db.fetchrow(
                "SELECT currency, fx_rates::text AS rates FROM oe_projects_project WHERE id = $1", project
            )
            KEPT.update(row)
            for status, value, code, deposit, lost in (
                ("completed", "1000.55", "kwd ", "5.00", "0.00"),
                ("contracted", "7.25", "GBP", "1.10", "0.40"),
                ("completed", "300.00", "", "0.00", "2.05"),
                ("cancelled", "12.00", "HUF", "9.00", "9.50"),
                ("paused", "3.00", "GBP", "0.00", "0.00"),
            ):
                await world.add(
                    PREFIX + "buyer",
                    **DEFAULTS["buyer"]
                    | {
                        "development_id": world.objects["own_dev"],
                        "full_name": f"Käufer {status}",
                        "status": status,
                        "contract_value": Decimal(value),
                        "currency": code,
                        "deposit_amount": Decimal(deposit),
                        "deposit_forfeited": Decimal(lost),
                    },
                )
        await world.db.execute(
            "UPDATE oe_projects_project SET currency = $2, fx_rates = $3::json WHERE id = $1",
            project,
            currency,
            rates if isinstance(rates, str) else json.dumps(rates),
        )
        await world.db.execute(
            f"UPDATE {PREFIX}development SET currency = $2 WHERE id = $1", world.objects["own_dev"], own
        )

    return change


async def as_before(world: World) -> None:
    await rated(KEPT["currency"], KEPT["rates"])(world)


BOARD_OF, MONEY_OF = "developments/{own_dev}/sales-kanban", "developments/{own_dev}/pnl"
RATES = [{"code": "usd ", "rate": "0.915", "label": "x"}, {"code": "KWD", "rate": 3.0125}, {"code": "GBP", "rate": "0"}]


def paid(name: str, before: Any, by: str = "rust", check: Any = None) -> list[Case]:
    """The board and the revenue of one development after a change of its currencies."""
    return [
        Case(f"board, {name}", ROOT + BOARD_OF, before=before, by=by),
        Case(f"revenue, {name}", ROOT + MONEY_OF, by=by, check=check),
    ]


REVENUE = [
    *(
        case
        for screen in ("sales-kanban", "pnl")
        for case in (
            *one("developments/{dev}/" + screen),
            good("developments/{bare_plot}/" + screen),
            good("developments/{far_dev}/" + screen, who="clerk"),
            good("developments/{firm_dev}/" + screen, who="lead"),
            denied("developments/{far_dev}/" + screen, who="ann"),
            denied("developments/{own_dev}/" + screen),
        )
    ),
    *paid(
        "rates for some",
        rated("EUR", RATES),
        check=lambda body: (
            body["currency"] == "EUR"
            and body["revenue_completed"] == "3314.16"
            and body["revenue_completed_by_currency"] == {"": "300.00", "KWD": "1000.550"}
            and body["revenue_contracted_unconverted_by_currency"] == {"GBP": "7.25"}
            and body["deposits_forfeited_by_currency"] == {"": "2.05", "GBP": "0.40", "HUF": "10"}
        ),
    ),
    *paid("no rates", rated("EUR", [])),
    *paid("a currency without decimals", rated("HUF", RATES)),
    *paid("a currency of its own", rated("EUR", RATES, own="KWD"), check=field("currency", "KWD")),
    *paid("no currency anywhere", rated("", RATES), check=field("currency", "")),
    *paid("odd entries", rated("EUR", [5, {"rate": "x"}, {"code": "GBP"}, {"code": "", "rate": "2"}])),
    *paid("rates that are no list", rated("EUR", {"USD": 1})),
    *paid("a rate with an exponent", rated("EUR", [{"code": "USD", "rate": "1e-1"}]), by="python"),
    *paid("as it was", as_before),
]


CASES = [
    *BOARDS,
    *SALES,
    *OFFERS,
    good(
        BOARD + "lead-source-attribution/?until=2025-12-31",
        lambda body: not {"portal", "broker"} & {row["source"] for row in body["rows"]},
        name="ann does not see the sales of others",
    ),
    good(
        BOARD + "time-to-close/",
        lambda body: body["closed_sales"] == 0 and body["stages"] == [],
        who="stranger",
        name="nothing for a person without a development",
    ),
    good(
        BOARD + "time-to-close/",
        lambda body: body["closed_sales"] >= 1,
        who="clerk",
        name="somebody else sees the sales of their own project",
    ),
    good(BOARD + "cohort-retention/?cohort_period=month"),
    denied(BOARD + "cohort-retention/?cohort_period=week", who="ann", status=422),
    *(
        Case(f"brokers for {who}", ROOT + BOARD + "broker-performance/", who=who, by="python")
        for who in ("ann", "stranger")
    ),
    Case(
        "a board that is known already",
        ROOT + BOARD + "time-to-close/",
        who="stranger",
        expect=304,
        headers=KNOWN,
        before=know,
    ),
    Case(
        "a board known by another tag",
        ROOT + BOARD + "time-to-close/",
        headers={"If-None-Match": 'W/"0000000000000000"'},
    ),
    *(good(BOARD + "buyer-journey?buyer_id={" + buyer + "}") for buyer in ("buyer", "buyer2", "buyer3", "buyer4")),
    good(BOARD + "buyer-journey?buyer_id={own_buyer}", field("event_count", 15)),
    denied(BOARD + "buyer-journey?buyer_id={own_buyer}"),
    denied(BOARD + "buyer-journey?buyer_id={own_buyer}", who="admin"),
    denied(BOARD + "buyer-journey?buyer_id={far_buyer}", who="ann"),
    denied(BOARD + "buyer-journey?buyer_id={nothing}", who="ann"),
    denied(BOARD + "buyer-journey", who="ann", status=422),
    denied(BOARD + "buyer-journey?buyer_id=x", who="ann", status=422),
    good("portal/buyer-links/{buyer}/", rows(2)),
    good("portal/buyer-links/{buyer2}/", rows(0)),
    denied("portal/buyer-links/{buyer}/"),
    good("portal/buyer-links/{buyer}/", rows(2), who="admin"),
    denied("portal/buyer-links/{far_buyer}/", who="ann"),
    denied("portal/buyer-links/{nothing}/", who="ann"),
    good("developments/", rows(3)),
    good("developments/?limit=1&offset=1", rows(1)),
    good("developments/?offset=50", rows(0)),
    good("developments/", rows(0), who="stranger"),
    good("developments/", rows(4), who="clerk"),
    good("developments/", rows(1), who="lead"),
    good("developments/", rows(6), who="admin"),
    good("developments/?limit=200", who="admin"),
    denied("developments/?limit=201", who="ann", status=422),
    *one("developments/{dev}"),
    good("developments/{far_dev}", who="clerk"),
    good("developments/{firm_dev}", who="lead"),
    denied("developments/{far_dev}", who="ann"),
    denied("developments/{far_dev}", who="admin", status=0),
    *[
        case
        for screen in ("dashboard", "sales-dashboard", "inventory-map/")
        for case in [
            good("developments/{dev}/" + screen),
            good("developments/{bare_plot}/" + screen),
            denied("developments/{dev}/" + screen),
            denied("developments/{nothing}/" + screen, who="ann"),
        ]
    ],
    good("developments/{dev}/reservation-calendar?period_start=2026-04-01&period_end=2026-05-10"),
    good("developments/{dev}/reservation-calendar?period_start=2026-05-10&period_end=2026-05-10"),
    good("developments/{bare_plot}/reservation-calendar?period_start=2026-01-01&period_end=2026-12-31"),
    denied("developments/{dev}/reservation-calendar?period_start=2026-01-01&period_end=2026-12-31"),
    denied(
        "developments/{dev}/reservation-calendar?period_start=2026-01-01",
        who="ann",
        status=422,
    ),
    denied(
        "developments/{dev}/reservation-calendar?period_start=x&period_end=y",
        who="ann",
        status=422,
    ),
    *listing("developments/{dev}/price-lists/", 2),
    *listing("plots/?development_id={dev}", 6),
    good("plots/?development_id={dev}&status=sold", rows(1)),
    good("plots/?development_id={dev}&status=", rows(0)),
    good("plots/?development_id={dev}&limit=2&offset=5", rows(1)),
    denied("plots/", who="ann", status=422),
    denied("plots/?development_id={dev}&limit=0", who="ann", status=422),
    *one("plots/{p1}"),
    good("plots/{p3}"),
    *listing("house-types/?development_id={dev}", 2),
    *one("house-types/{ht}"),
    *listing("house-type-variants/?house_type_id={ht}", 2),
    *one("house-type-variants/{variant}"),
    good("house-type-catalogue/", rows(2)),
    good("house-type-catalogue/?project_id={shared}", rows(2)),
    good("house-type-catalogue/?country_code=de&project_id={shared}", rows(2)),
    good("house-type-catalogue/?country_code=FR", rows(1)),
    good("house-type-catalogue/?country_code=", rows(2)),
    denied("house-type-catalogue/?project_id={shared}"),
    good("house-type-catalogue/{preset}"),
    good("house-type-catalogue/{tenant_entry}"),
    good("house-type-catalogue/{preset}", who="stranger"),
    denied("house-type-catalogue/{tenant_entry}"),
    denied("house-type-catalogue/{nothing}", who="ann"),
    *listing("option-groups/?development_id={dev}", 2),
    *one("option-groups/{group}"),
    *listing("options/?group_id={group}", 1),
    good("options/?group_id={group}&active_only=false", rows(2)),
    *one("options/{option}"),
    *listing("buyers/?development_id={dev}", 4),
    good("buyers/?development_id={dev}&status=contracted", rows(2)),
    good("buyers/?development_id={dev}&limit=3&offset=3", rows(1)),
    *one("buyers/{buyer}"),
    *one("buyers/{buyer}/contact"),
    good("buyers/{buyer2}/contact"),
    denied("buyers/{buyer3}/contact", who="ann"),
    *listing("selections/?buyer_id={buyer}", 2),
    *one("selections/{selection}"),
    *listing("handovers/?plot_id={p1}", 1),
    good("handovers/?plot_id={p6}", rows(0)),
    *one("handovers/{handover}"),
    *one("handovers/{handover}/docs"),
    good("handovers/{handover2}/docs", field("ready_for_handover", True)),
    *listing("snags/?handover_id={handover}", 2),
    good("snags/?handover_id={handover}&status=open", rows(1)),
    *one("snags/{snag}"),
    good("warranty-claims/?development_id={dev}", rows(4)),
    good("warranty-claims/?development_id={dev}&category=defect&severity=major", rows(1)),
    good("warranty-claims/?development_id={dev}&status=accepted", rows(1)),
    good("warranty-claims/?buyer_id={buyer}&category=defect", rows(4)),
    good("warranty-claims/?plot_id={p1}&status=raised", rows(1)),
    good("warranty-claims/?project_id={shared}", rows(4)),
    good("warranty-claims/", rows(0)),
    denied("warranty-claims/?plot_id={p1}"),
    denied("warranty-claims/?project_id={shared}"),
    *one("warranty-claims/{claim}"),
    good("warranty-claims/{claim2}", field("is_in_warranty", False)),
    good("warranty-claims/{claim3}", field("is_in_warranty", True)),
    good("warranty-claims/{claim4}", field("is_in_warranty", False)),
    *listing("phases/?development_id={dev}", 2),
    *one("phases/{phase}"),
    *listing("blocks/?phase_id={phase}", 2),
    *one("blocks/{block}"),
    *listing("leads/?development_id={dev}", 2),
    good(
        "leads/?development_id={dev}&status=new&source=web&assigned_agent_user_id={ben}",
        rows(1),
    ),
    good("leads/?development_id={dev}&limit=1&offset=1", rows(1)),
    *one("leads/{lead}"),
    *one("leads/{lead}/contact"),
    *listing("reservations/?development_id={dev}", 2),
    good("reservations/?plot_id={p5}&status=active", rows(1)),
    *one("reservations/{reservation}"),
    *listing("sales-contracts/?development_id={dev}", 4),
    good("sales-contracts/?plot_id={p1}&development_id={far_dev}", rows(1)),
    good("sales-contracts/?reservation_id={reservation}&status=draft", rows(1)),
    good("sales-contracts/?development_id={dev}&status=signed", rows(1)),
    denied("sales-contracts/", who="ann", status=422),
    *one("sales-contracts/{contract}"),
    *listing("payment-schedules/?development_id={dev}", 3),
    good("payment-schedules/?sales_contract_id={contract}", rows(1)),
    good("payment-schedules/?sales_contract_id={contract}&status=draft", rows(0)),
    *one("payment-schedules/{schedule}"),
    *listing("instalments/?schedule_id={schedule}", 2),
    good("instalments/?sales_contract_id={contract}", rows(2)),
    good("instalments/?sales_contract_id={contract}&status=", rows(2)),
    good("instalments/?schedule_id={schedule}&status=paid", rows(1)),
    *one("instalments/{instalment}"),
    *listing("contract-parties/?sales_contract_id={contract}", 2),
    good("brokers/{broker}"),
    denied("brokers/{nothing}", who="ann"),
    good("brokers/{broker}/licences/", rows(3)),
    good("brokers/{idle_broker}/licences/", rows(0)),
    denied("brokers/{nothing}/licences/", who="ann"),
    good("broker-licences/", rows(3)),
    good("commission-agreements/?broker_id={broker}", rows(2)),
    good("commission-agreements/?broker_id={broker}&on_date=2026-03-01", rows(1)),
    good("commission-agreements/?broker_id={broker}&development_id={dev}", rows(2)),
    good("commission-agreements/", rows(0)),
    good("commission-agreements/?development_id={dev}", rows(0)),
    good("commission-agreements/{agreement}"),
    denied("commission-agreements/{nothing}", who="ann"),
    good("commission-accruals/?broker_id={broker}", rows(2)),
    good("commission-accruals/?broker_id={broker}&state=paid", rows(1)),
    good("commission-accruals/?broker_id={broker}&state=&limit=1&offset=1", rows(1)),
    denied("commission-accruals/", who="ann", status=422),
    *listing("escrow-accounts/?development_id={dev}", 3),
    *one("escrow-accounts/{account}"),
    *one("escrow-accounts/{account}/balance"),
    good(
        "escrow-accounts/{account}/balance?as_of_date=2026-02-10",
        field("balance", "1000.10"),
    ),
    good("escrow-accounts/{empty_account}/balance", field("balance", "0")),
    *listing("escrow-transactions/?escrow_account_id={account}", 3),
    good(
        "escrow-transactions/?escrow_account_id={account}&unreconciled_only=true",
        rows(2),
    ),
    good("escrow-transactions/?escrow_account_id={account}&limit=2&offset=2", rows(1)),
    *one("escrow-transactions/{transaction}"),
    *listing("price-matrices/?development_id={dev}", 2),
    *one("price-matrices/{matrix}"),
    *listing("price-lists/{price_list}/rules/", 4),
    good("price-lists/{price_list}/rules/effective/"),
    good(
        "price-lists/{price_list}/rules/effective/?date=2026-06-30",
        lambda body: len(body["rules"]) == 1,
    ),
    good(
        "price-lists/{price_list}/rules/effective/?date=2027-01-01",
        lambda body: len(body["rules"]) == 1,
    ),
    denied("price-lists/{price_list}/rules/effective/"),
    denied("price-lists/{nothing}/rules/", who="ann"),
    *REVENUE,
]

EMPTY = [
    Case(f"nothing on file: {path}", ROOT + path, check=rows(0))
    for path in ("developments/", "broker-licences/", "house-type-catalogue/")
]
CASES += shipped.cases(
    "/api/v1/property-dev/jurisdictions",
    "/api/v1/property-dev/payment-schedule-templates/",
)

# ── Writes ───────────────────────────────────────────────────────────────

BROKERS, AGREEMENTS = ROOT + "brokers/", ROOT + "commission-agreements/"
LICENCES = BROKERS + "{broker}/licences/"
GERMAN = {"Accept-Language": "de"}
BODY = {
    f"POST {BROKERS}": {"name": "Neu", "license_number": "N-1"},
    f"PATCH {BROKERS}{{broker_id}}": {"name": "Anders"},
    f"POST {BROKERS}{{broker_id}}/licences/": {"authority_code": "ihk", "licence_number": "34c"},
    f"PATCH {BROKERS}{{broker_id}}/licences/{{licence_id}}": {"status": "suspended"},
    f"POST {AGREEMENTS}": {
        "broker_id": "{broker}",
        "structure_type": "percent",
        "structure": {"pct": "2.5"},
        "currency": "EUR",
        "effective_from": "2026-01-01",
    },
    f"PATCH {AGREEMENTS}{{agreement_id}}": {"status": "expired"},
}


def write(method: str, name: str, path: str, table: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write that leaves one change of its table, or a refusal by Python that leaves nothing."""
    kind, good_status = {"POST": ("INSERT", 201), "PATCH": ("UPDATE", 200), "DELETE": ("DELETE", 204)}[method]
    if expect in (0, good_status):
        how = {"leaves": {f"{kind} {PREFIX}{table}": how.pop("times", 1)}, **how}
        expect = good_status
    else:
        how = {"leaves": {}, "by": "python", **how}
    if method == "DELETE" and table != "broker_licence":
        how.setdefault("who", "manager")
    return Case(f"{method} {table}, {name}", path, method=method, body=body, expect=expect, **how)


def refusals(method: str, name: str, path: str, table: str, body: Any, expect: int) -> list[Case]:
    """A refusal in two languages."""
    return [
        write(method, name, path, table, body, expect),
        write(method, f"{name}, German", path, table, body, expect, headers=GERMAN),
    ]


def shows(**values: Any) -> Any:
    return lambda body: all(body[name] == value for name, value in values.items())


_BROKER = {
    "tenant_id": None,
    "name": " Müller Immobilien ",
    "license_number": " M-7 ",
    "jurisdiction": "de-bw",
    "contact_email": "büro@makler.example",
    "contact_phone": "+49 7255 1",
    "default_commission_pct": 3.125,
    "kyc_status": "verified",
    "active": False,
    "metadata": {"b": "Süd", "a": [1, 2.5, None]},
}
_LICENCE = {
    "authority_code": " ihk-ka ",
    "licence_number": " 34c/7 ",
    "valid_from": "2026-01-01",
    "valid_to": "2026-01-01",
    "status": "revoked",
    "metadata": {"ort": "Karlsruhe ü"},
}
_AGREEMENT = {
    "broker_id": "{idle_broker}",
    "development_id": "{dev}",
    "specific_plot_ids": ["{p2}", "{p1}"],
    "structure_type": "ladder",
    "structure": {"tiers": [{"threshold": "100000", "pct": 1.5}, {"threshold": 250000.5, "pct": "2"}], "x": "ü"},
    "accrual_trigger": "handover_complete",
    "payout_terms": "per_milestone",
    "withholding_tax_pct": "15.825",
    "currency": "chf",
    "effective_from": "2026-02-30",
    "effective_to": "2026-02-30",
    "status": "active",
    "metadata": {"note": "März"},
}
_LEAST = BODY[f"POST {AGREEMENTS}"]
_ONE, _HELD, _DEAL = BROKERS + "{broker}", LICENCES + "{licence_b}", AGREEMENTS + "{agreement}"
_NO_BROKER, _NO_DEAL = BROKERS + UNKNOWN, AGREEMENTS + UNKNOWN
_ALL_OF_A_BROKER = {
    f"DELETE {PREFIX}broker": 1,
    f"DELETE {PREFIX}broker_licence": 3,
    f"DELETE {PREFIX}commission_agreement": 2,
    f"DELETE {PREFIX}commission_accrual": 2,
    f"UPDATE {PREFIX}lead": 2,
}
_ITS_LEAD = {f"DELETE {PREFIX}broker": 1, f"UPDATE {PREFIX}lead": 1}


def bad(method: str, path: str, table: str, good_body: dict[str, Any], **wrong: Any) -> list[Case]:
    """One request per field that Python does not take."""
    return [write(method, f"bad {name}", path, table, {**good_body, name: value}, 422) for name, value in wrong.items()]


CASES += [
    # Brokers.
    write("POST", "defaults", BROKERS, "broker", {"name": "Neu", "license_number": "N-1"}, check=shows(active=True)),
    write(
        "POST", "every field", BROKERS, "broker", _BROKER, check=shows(name="Müller Immobilien", jurisdiction="DE-BW")
    ),
    write("POST", "twice", BROKERS, "broker", _BROKER, again=409),
    write("POST", "at once", BROKERS, "broker", _BROKER, together=3, statuses=(201, 409)),
    write("POST", "number of a tenant", BROKERS, "broker", {"name": "Neu", "license_number": "L3"}),
    write("POST", "capitals beyond ASCII", BROKERS, "broker", {**_BROKER, "jurisdiction": "straße"}, by="python"),
    write("POST", "for a tenant", BROKERS, "broker", {**_BROKER, "tenant_id": UNKNOWN}, by="python"),
    *refusals("POST", "number is taken", BROKERS, "broker", {"name": "Neu", "license_number": " L1 "}, 409),
    *bad(
        "POST",
        BROKERS,
        "broker",
        _BROKER,
        name="  ",
        license_number="x" * 121,
        default_commission_pct="100.01",
        kyc_status="maybe",
        active=None,
        metadata=[],
    ),
    write("PATCH", "one field", _ONE, "broker", {"name": "Anders"}),
    write(
        "PATCH",
        "every field",
        _ONE,
        "broker",
        {name: value for name, value in _BROKER.items() if name != "tenant_id"},
        check=shows(default_commission_pct="3.13", kyc_verified_at=None),
    ),
    write("PATCH", "a null", _ONE, "broker", {"contact_phone": None}),
    write("PATCH", "nothing sent", _ONE, "broker", {}, leaves={}),
    write("PATCH", "a tenant is ignored", _ONE, "broker", {"tenant_id": UNKNOWN}, leaves={}),
    write("PATCH", "the same twice", _ONE, "broker", {"metadata": {"n": 1}}, again=200, times=2),
    write("PATCH", "at once", _ONE, "broker", {"active": False}, together=3),
    write("PATCH", "broker of a tenant", BROKERS + "{tenant_broker}", "broker", {"name": "Neu"}, 404),
    *refusals("PATCH", "unknown", _NO_BROKER, "broker", {"name": "Neu"}, 404),
    *bad("PATCH", _ONE, "broker", {}, name="", default_commission_pct=-1, kyc_status="", active="ja"),
    write("DELETE", "with all it has", _ONE, "broker", leaves=_ALL_OF_A_BROKER),
    write("DELETE", "of a lead", BROKERS + "{idle_broker}", "broker", leaves=_ITS_LEAD),
    write("DELETE", "twice", BROKERS + "{idle_broker}", "broker", again=404, leaves=_ITS_LEAD),
    write(
        "DELETE",
        "at once",
        BROKERS + "{idle_broker}",
        "broker",
        together=3,
        statuses=(204, 404),
        leaves=_ITS_LEAD,
    ),
    write("DELETE", "of a tenant", BROKERS + "{tenant_broker}", "broker", None, 404),
    write("DELETE", "by an editor", _ONE, "broker", None, 403, who="ann", by="rust"),
    *refusals("DELETE", "unknown", _NO_BROKER, "broker", None, 404),
    # The check of who a broker is.
    Case(
        "a broker is checked",
        _ONE + "/verify-kyc",
        who="manager",
        method="POST",
        check=lambda body: body["kyc_status"] == "verified" and body["kyc_verified_at"],
        leaves={f"UPDATE {PREFIX}broker": 1},
    ),
    Case("a broker is checked twice", _ONE + "/verify-kyc", who="manager", method="POST", again=200),
    Case("a broker is checked at once", _ONE + "/verify-kyc", who="manager", method="POST", together=3),
    *(
        Case(f"a check, {name}", f"{path}/verify-kyc", method="POST", expect=expect, leaves={}, **how)
        for name, path, expect, how in (
            ("editor", _ONE, 403, {}),
            ("unknown broker", _NO_BROKER, 404, {"who": "manager", "by": "python"}),
            ("unknown broker, German", _NO_BROKER, 404, {"who": "manager", "by": "python", "headers": GERMAN}),
            ("broker of a tenant", BROKERS + "{tenant_broker}", 404, {"who": "manager", "by": "python"}),
        )
    ),
    # Licences.
    write("POST", "defaults", LICENCES, "broker_licence", {"authority_code": "ihk", "licence_number": "34c"}),
    write("POST", "every field", LICENCES, "broker_licence", _LICENCE, check=shows(authority_code="IHK-KA")),
    write("POST", "twice", LICENCES, "broker_licence", _LICENCE, again=409),
    write("POST", "at once", LICENCES, "broker_licence", _LICENCE, together=3, statuses=(201, 409)),
    write("POST", "unknown broker", _NO_BROKER + "/licences/", "broker_licence", _LICENCE, 404),
    write("POST", "broker of a tenant", BROKERS + "{tenant_broker}/licences/", "broker_licence", _LICENCE, 404),
    *bad(
        "POST",
        LICENCES,
        "broker_licence",
        _LICENCE,
        authority_code=" ",
        licence_number=None,
        valid_from="2026-02-30",
        valid_to="2025-12-31",
        status="lost",
    ),
    write("PATCH", "one field", _HELD, "broker_licence", {"status": "suspended"}),
    write("PATCH", "every field", _HELD, "broker_licence", _LICENCE, check=shows(licence_number="34c/7")),
    write("PATCH", "no end", _HELD, "broker_licence", {"valid_to": None}, check=shows(valid_to=None)),
    write("PATCH", "nothing sent", _HELD, "broker_licence", {}, leaves={}),
    write("PATCH", "the same at once", _HELD, "broker_licence", _LICENCE, together=3),
    *refusals("PATCH", "starts after its end", _HELD, "broker_licence", {"valid_from": "2027-01-02"}, 422),
    *refusals("PATCH", "unknown", LICENCES + UNKNOWN, "broker_licence", {"status": "active"}, 404),
    write("PATCH", "of another broker", BROKERS + "{idle_broker}/licences/{licence_b}", "broker_licence", {}, 404),
    *bad("PATCH", _HELD, "broker_licence", {}, authority_code="", valid_to="morgen", status="lost"),
    write("DELETE", "twice", _HELD, "broker_licence", again=404),
    write("DELETE", "at once", _HELD, "broker_licence", together=3, statuses=(204, 404)),
    write("DELETE", "of another broker", BROKERS + "{idle_broker}/licences/{licence_b}", "broker_licence", None, 404),
    *refusals("DELETE", "unknown", LICENCES + UNKNOWN, "broker_licence", None, 404),
    # Commission agreements.
    write("POST", "defaults", AGREEMENTS, "commission_agreement", _LEAST, check=shows(specific_plot_ids=None)),
    write("POST", "every field", AGREEMENTS, "commission_agreement", _AGREEMENT, check=shows(currency="CHF")),
    write("POST", "no plots", AGREEMENTS, "commission_agreement", {**_LEAST, "specific_plot_ids": []}),
    write(
        "POST",
        "a fixed amount",
        AGREEMENTS,
        "commission_agreement",
        {**_LEAST, "structure_type": "flat", "structure": {"amount": 5000.123, "currency": "EUR"}},
    ),
    write("POST", "twice", AGREEMENTS, "commission_agreement", _LEAST, again=201, times=2),
    write("POST", "at once", AGREEMENTS, "commission_agreement", _LEAST, together=3, times=3),
    *refusals("POST", "unknown broker", AGREEMENTS, "commission_agreement", {**_LEAST, "broker_id": UNKNOWN}, 404),
    *refusals(
        "POST", "unknown development", AGREEMENTS, "commission_agreement", {**_LEAST, "development_id": UNKNOWN}, 404
    ),
    write(
        "POST",
        "broker of a tenant",
        AGREEMENTS,
        "commission_agreement",
        {**_LEAST, "broker_id": "{tenant_broker}"},
        404,
    ),
    *bad(
        "POST",
        AGREEMENTS,
        "commission_agreement",
        _LEAST,
        structure={"pct": 100.5},
        structure_type="flat",
        specific_plot_ids=["x"],
        withholding_tax_pct=-1,
        currency="EU",
        effective_to="2025-12-31",
        payout_terms="later",
    ),
    write("PATCH", "one field", _DEAL, "commission_agreement", {"status": "expired"}),
    write(
        "PATCH",
        "every field",
        _DEAL,
        "commission_agreement",
        {name: value for name, value in _AGREEMENT.items() if name != "broker_id"},
        check=shows(withholding_tax_pct="15.83", effective_to="2026-02-30"),
    ),
    write(
        "PATCH",
        "nulls",
        _DEAL,
        "commission_agreement",
        {"development_id": None, "specific_plot_ids": None, "effective_to": None},
    ),
    write("PATCH", "no plots", _DEAL, "commission_agreement", {"specific_plot_ids": []}),
    write("PATCH", "a structure of another type", _DEAL, "commission_agreement", {"structure": {"amount": 1}}),
    write("PATCH", "nothing sent", _DEAL, "commission_agreement", {}, leaves={}),
    write("PATCH", "the same at once", _DEAL, "commission_agreement", {"status": "expired"}, together=3),
    *refusals("PATCH", "unknown", _NO_DEAL, "commission_agreement", {"status": "expired"}, 404),
    *bad("PATCH", _DEAL, "commission_agreement", {}, structure="x", currency="", effective_from="2026", status="gone"),
    write(
        "DELETE",
        "with its commissions",
        _DEAL,
        "commission_agreement",
        leaves={f"DELETE {PREFIX}commission_agreement": 1, f"DELETE {PREFIX}commission_accrual": 2},
        again=404,
    ),
    write("DELETE", "at once", _DEAL, "commission_agreement", together=3, statuses=(204, 404), leaves=None),
    write("DELETE", "by an editor", _DEAL, "commission_agreement", None, 403, who="ann", by="rust"),
    *refusals("DELETE", "unknown", _NO_DEAL, "commission_agreement", None, 404),
]

# ── Writes of the registers ──────────────────────────────────────────────


def act(name: str, path: str, leaves: dict[str, int], body: Any = None, method: str = "POST", **how: Any) -> Case:
    """A write that answers 200, with what it leaves by table."""
    changes = {
        f"{kind} {PREFIX}{table}" if table != "log" else f"{kind} oe_activity_log": n
        for (kind, table), n in ((key.split(" ", 1), n) for key, n in leaves.items())
    }
    return Case(name, ROOT + path, method=method, body=body, leaves=changes, **how)


def taken(
    name: str, method: str, path: str, leaves: dict[str, int], body: Any = None, expect: int = 200, by: str = "python"
) -> Case:
    """A change that looks wrong and is made all the same."""
    return act(name, path, leaves, body, method, expect=expect, by=by)


def stays(name: str, method: str, path: str, body: Any = None, expect: int = 0, who: str = "ann") -> Case:
    """A refusal, which Python words and which leaves nothing."""
    return Case(name, ROOT + path, method=method, body=body, who=who, expect=expect, by="python", leaves={})


_PHASE = {
    "development_id": "{dev}",
    "code": " P9 ",
    "name": " Süd ",
    "sequence": 3,
    "planned_start": "2026-01-01",
    "planned_end": "2026-01-01",
    "status": "completed",
    "metadata": {"b": "Süd", "a": [1, 2.5, None]},
}
_BLOCK = {
    "phase_id": "{phase}",
    "code": "C3",
    "name": "Ost",
    "levels_count": 400,
    "units_per_level": 200,
    "orientation": " SW ",
    "geo_coordinates": {"lat": 49.1, "lon": "8.4"},
    "status": "handed_over",
    "metadata": {"n": 1},
}
_PLOT = {
    "development_id": "{dev}",
    "plot_number": " 99 ",
    "house_type_id": "{ht}",
    "house_type_variant_id": "{variant}",
    "block_id": "{block}",
    "level_in_block": -10,
    "area_m2": "85.255",
    "garden_area_m2": 12,
    "balcony_area_m2": None,
    "sun_exposure_hours": "23.999",
    "price_base": 350000.5,
    "currency": "EUR",
    "status": "ready",
    "reservation_deadline": "2026-02-30",
    "construction_status_percent": "99.995",
    "metadata": {"ort": "ü"},
}
_NEW_BUYER = {"full_name": " Neu ", "email": "n@example.com", "reservation_deadline": "2027-02-01"}
_HOLD = {
    "plot_ids": ["{p3}", "{p4}", "{p3}", "{p6}", "{far_plot}"],
    "hold_reason": " Musterhaus ",
    "hold_until": "2027-01-31",
}
_HOLD_PATH = "developments/{dev}/inventory-map/bulk-hold/"
_FREE_PATH = "developments/{dev}/inventory-map/bulk-release/"
_P4 = "plots/{p4}"
_TREE = {"DELETE phase": 1, "DELETE block": 2, "UPDATE plot": 4}

BODY |= {
    f"POST {ROOT}phases/": {"development_id": "{dev}", "code": "P9"},
    f"PATCH {ROOT}phases/{{phase_id}}": {"name": "Anders"},
    f"POST {ROOT}blocks/": {"phase_id": "{phase}", "code": "C3"},
    f"PATCH {ROOT}blocks/{{block_id}}": {"name": "Anders"},
    f"POST {ROOT}plots/": {"development_id": "{dev}", "plot_number": "99"},
    f"PATCH {ROOT}plots/{{plot_id}}": {"position_on_floor": "9"},
    f"POST {ROOT}plots/{{plot_id}}/reserve": _NEW_BUYER,
    f"POST {ROOT}developments/{{dev_id}}/inventory-map/bulk-hold/": {"plot_ids": ["{p3}"]},
    f"POST {ROOT}developments/{{dev_id}}/inventory-map/bulk-release/": {"plot_ids": ["{p6}"]},
}

CASES += [
    write("POST", "least", ROOT + "phases/", "phase", {"development_id": "{dev}", "code": "P9"}),
    write("POST", "every field", ROOT + "phases/", "phase", _PHASE, check=shows(code="P9", name="Süd")),
    stays("a phase with a taken code", "POST", "phases/", {**_PHASE, "code": "P1"}),
    stays("a phase that ends before it starts", "POST", "phases/", {**_PHASE, "planned_end": "2025-12-31"}, 422),
    stays("a phase of another project", "POST", "phases/", {**_PHASE, "development_id": "{far_dev}"}, 404),
    write(
        "PATCH",
        "every field",
        ROOT + "phases/{phase}",
        "phase",
        {k: v for k, v in _PHASE.items() if k != "development_id" and k != "code"},
    ),
    write(
        "PATCH", "nulls", ROOT + "phases/{phase}", "phase", {"planned_start": None, "planned_end": None}, leaves=None
    ),
    write("PATCH", "nothing sent", ROOT + "phases/{phase}", "phase", {}, leaves={}),
    write("PATCH", "at once", ROOT + "phases/{phase}", "phase", {"metadata": {"n": 2}}, together=3),
    stays("a phase with no name", "PATCH", "phases/{phase}", {"name": None}),
    stays("a phase changed by a stranger", "PATCH", "phases/{phase}", {"name": "x"}, 404, "stranger"),
    act("a phase goes with its blocks", "phases/{phase}", _TREE, method="DELETE", who="manager", expect=204),
    act("a phase removed twice", "phases/{phase}", _TREE, method="DELETE", who="manager", expect=204, again=404),
    stays("a phase that is not there", "DELETE", "phases/" + UNKNOWN, None, 404, "manager"),
    write("POST", "least", ROOT + "blocks/", "block", {"phase_id": "{phase}", "code": "C3"}),
    write("POST", "every field", ROOT + "blocks/", "block", _BLOCK, check=shows(orientation="SW")),
    stays("a block with a taken code", "POST", "blocks/", {**_BLOCK, "code": "A1"}),
    stays("a block with too many levels", "POST", "blocks/", {**_BLOCK, "levels_count": 401}, 422),
    write(
        "PATCH",
        "every field",
        ROOT + "blocks/{block}",
        "block",
        {k: v for k, v in _BLOCK.items() if k != "phase_id" and k != "code"},
    ),
    write(
        "PATCH", "nulls", ROOT + "blocks/{block}", "block", {"orientation": None, "geo_coordinates": None}, leaves=None
    ),
    write("PATCH", "nothing sent", ROOT + "blocks/{block}", "block", {}, leaves={}),
    stays("a block with no status", "PATCH", "blocks/{block}", {"status": None}),
    act(
        "a block goes and its units stay",
        "blocks/{block}",
        {"DELETE block": 1, "UPDATE plot": 3},
        method="DELETE",
        who="manager",
        expect=204,
        again=404,
    ),
    stays("a block that is not there", "DELETE", "blocks/" + UNKNOWN, None, 404, "manager"),
    write(
        "POST",
        "least",
        ROOT + "plots/",
        "plot",
        {"development_id": "{dev}", "plot_number": "99"},
        check=shows(area_m2="0", status="planned"),
    ),
    write(
        "POST",
        "every field",
        ROOT + "plots/",
        "plot",
        _PLOT,
        check=shows(plot_number="99", area_m2="85.26", construction_status_percent="100.00"),
    ),
    stays("a unit with a taken number", "POST", "plots/", {**_PLOT, "plot_number": "01"}),
    stays("a unit of no house type", "POST", "plots/", {**_PLOT, "house_type_id": UNKNOWN}),
    stays("a unit with a negative price", "POST", "plots/", {**_PLOT, "price_base": -1}, 422),
    stays("a unit with too much sun", "POST", "plots/", {**_PLOT, "sun_exposure_hours": "24.01"}, 422),
    write(
        "PATCH",
        "every field",
        ROOT + _P4,
        "plot",
        {k: v for k, v in _PLOT.items() if k not in ("development_id", "plot_number")},
    ),
    write(
        "PATCH",
        "nulls",
        ROOT + "plots/{p1}",
        "plot",
        {"house_type_id": None, "block_id": None, "reservation_deadline": None, "computed_price": None},
        leaves=None,
    ),
    write("PATCH", "nothing sent", ROOT + _P4, "plot", {}, leaves={}),
    write("PATCH", "the same status", ROOT + "plots/{p2}", "plot", {"status": "handed_over"}),
    stays("a unit handed over cannot go back", "PATCH", "plots/{p2}", {"status": "planned"}, 409),
    stays("a unit with no price", "PATCH", _P4, {"price_base": None}),
    stays("a unit changed by a stranger", "PATCH", _P4, {"status": "ready"}, 404, "stranger"),
    act("a unit with no history goes", _P4, {"DELETE plot": 1}, method="DELETE", who="manager", expect=204, again=404),
    stays("a sold unit stays", "DELETE", "plots/{p1}", None, 409, "manager"),
    stays("a unit with a deposit stays", "DELETE", "plots/{p5}", None, 409, "manager"),
    stays("a unit that is not there", "DELETE", "plots/" + UNKNOWN, None, 404, "manager"),
    act("a unit is reserved for a new buyer", _P4 + "/reserve", {"INSERT buyer": 1, "UPDATE plot": 1}, _NEW_BUYER),
    act("a unit is reserved twice", _P4 + "/reserve", {"INSERT buyer": 1, "UPDATE plot": 1}, _NEW_BUYER, again=409),
    act(
        "a unit is reserved at once",
        _P4 + "/reserve",
        {"INSERT buyer": 1, "UPDATE plot": 1},
        _NEW_BUYER,
        together=3,
        statuses=(200, 409),
        python_repeats=True,
    ),
    act(
        "a buyer moves to another unit",
        _P4 + "/reserve",
        {"UPDATE buyer": 1, "UPDATE plot": 2},
        {"buyer_id": "{buyer4}"},
    ),
    stays("a unit with a buyer", "POST", "plots/{p3}/reserve", _NEW_BUYER, 409),
    stays("a sold unit is not reserved", "POST", "plots/{p1}/reserve", _NEW_BUYER, 409),
    stays("a buyer under contract", "POST", "plots/{p3}/reserve", {"buyer_id": "{buyer3}"}, 409),
    stays("a buyer of no record", "POST", _P4 + "/reserve", {"buyer_id": UNKNOWN}, 404),
    stays("a buyer of another development", "POST", _P4 + "/reserve", {"buyer_id": "{far_buyer}"}, 409),
    act(
        "units are held back",
        _HOLD_PATH,
        {"UPDATE plot": 2, "INSERT log": 1},
        _HOLD,
        who="manager",
        check=lambda body: body["updated_count"] == 2 and body["skipped_count"] == 2,
    ),
    act("units held twice", _HOLD_PATH, {"UPDATE plot": 2, "INSERT log": 1}, _HOLD, who="manager", again=200),
    act("nothing to hold", _HOLD_PATH, {}, {"plot_ids": ["{p6}"]}, who="manager"),
    stays("a sold unit is not held", "POST", _HOLD_PATH, {"plot_ids": ["{p3}", "{p1}"]}, 409, "manager"),
    stays("no unit to hold", "POST", _HOLD_PATH, {"plot_ids": []}, 422, "manager"),
    act(
        "a held unit is let go",
        _FREE_PATH,
        {"UPDATE plot": 1, "INSERT log": 1},
        {"plot_ids": ["{p6}", "{p3}", UNKNOWN]},
        who="manager",
        check=lambda body: body["updated_count"] == 1,
    ),
    act(
        "a unit let go twice",
        _FREE_PATH,
        {"UPDATE plot": 1, "INSERT log": 1},
        {"plot_ids": ["{p6}"]},
        who="manager",
        again=200,
    ),
    act("nothing to let go", _FREE_PATH, {}, {"plot_ids": ["{p3}"]}, who="manager"),
    stays(
        "units of a development of others",
        "POST",
        "developments/{far_dev}/inventory-map/bulk-release/",
        {"plot_ids": ["{far_plot}"]},
        404,
        "manager",
    ),
]


# ── Writes of houses, choices and people ─────────────────────────────────

_PD = PREFIX
_DEVELOPMENT = {
    "project_id": "{shared}",
    "code": " NEU-1 ",
    "name": " Am Süd ",
    "description": "d",
    "dev_type": "mixed_use",
    "location_address": "Weg 1",
    "country_code": "DE",
    "latitude": "49.12345678",
    "longitude": -8.5,
    "total_plots": 12,
    "total_area_m2": "1000.005",
    "total_floors": 3,
    "sales_phase": "sales",
    "start_date": "2026-01-01",
    "launch_date": "2026-02-30",
    "completion_date": None,
    "marketing_brief": " b ",
    "status": "paused",
    "units": "imperial",
    "sales_target_amount": 1500000.5,
    "currency": "eur",
    "developer_name": "A",
    "architect_name": "B",
    "general_contractor_name": "C",
    "cover_image_url": "c",
    "brochure_url": "b",
    "website_url": "w",
    "metadata": {"b": "Süd", "a": [1, 2.5, None]},
}
_HOUSE = {
    "development_id": "{dev}",
    "code": " N1 ",
    "name": "Neu",
    "bedrooms": 4,
    "bathrooms": 2,
    "total_area_m2": "140.005",
    "footprint_m2": 70,
    "levels": 2,
    "base_price": "500000",
    "currency": "EUR",
    "bim_model_ref": "m",
    "thumbnail_url": "t",
    "description": "d",
    "metadata": {"k": 1},
}
_VARIANT = {"house_type_id": "{ht}", "code": "N", "name": "Ost", "modifier_pct": "-2.555", "description": "d"}
_GROUP = {
    "development_id": "{dev}",
    "code": "kit",
    "name": "Küche",
    "group_type": "kitchen",
    "display_order": 3,
    "allow_multiple": True,
    "max_count": 2,
    "freeze_offset_days_before_handover": 0,
    "metadata": {"n": 1},
}
_OPTION = {
    "group_id": "{group}",
    "code": "n1",
    "name": "Neu",
    "sku": "S",
    "price_delta": "-10.005",
    "currency": "EUR",
    "lead_time_days": 4,
    "supplier_name": "L",
    "thumbnail_url": "t",
    "is_active": False,
    "compatibility_rules": {"with": ["a"]},
    "metadata": {"n": 1},
}
_ENTRY = {
    "project_id": "{shared}",
    "country_code": "AT",
    "region_label": " West ",
    "code": "RH_1",
    "name": "Reihe",
    "description": "d",
    "area_typical_m2": "120.005",
    "floors_typical": 2,
    "typical_bedrooms": 3,
    "typical_bathrooms": 1,
    "parking_spots": 1,
    "typical_price_min": "100",
    "typical_price_max": "100",
    "currency": "EUR",
    "construction_type": " Timber ",
    "energy_class": "A+",
    "sales_channel": "Direct",
    "image_url": "i",
    "tags": ["a", " a ", "", "b"],
}
_BUYER = {
    "development_id": "{dev}",
    "plot_id": "{p4}",
    "full_name": " Neue Person ",
    "email": "Neu@Example.com",
    "phone": "+49 1",
    "language": "de",
    "status": "reserved",
    "contract_value": "10.005",
    "currency": "EUR",
    "metadata": {"n": 1},
}
_LEAD = {
    "source": "broker",
    "lead_score": "88.005",
    "assigned_agent_user_id": None,
    "status": "qualified",
    "nurture_stage": "warm",
    "full_name": "Zoe Neu",
    "email": "zn@example.com",
    "phone": "+49 2",
    "language": "fr",
    "budget_min": "1",
    "budget_max": None,
    "currency": "chf",
    "preferred_house_type_id": "{ht}",
    "notes": "n",
    "metadata": {"n": 1},
}


def rest(method: str, name: str, path: str, table: str, body: Any = None, **how: Any) -> list[Case]:
    """A change by ann, or a removal by the manager, and the same asked by a stranger."""
    good = write(method, name, ROOT + path, table, body, **how)
    return [good, stays(f"{method} {table}, {name} by a stranger", method, path, body, 404, "stranger")]


def without(body: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in body.items() if key not in keys}


BODY |= {
    f"POST {ROOT}developments/": {"project_id": "{shared}", "code": "NEU-1"},
    f"PATCH {ROOT}developments/{{dev_id}}": {"name": "Anders"},
    f"POST {ROOT}house-types/": {"development_id": "{dev}", "code": "N1"},
    f"PATCH {ROOT}house-types/{{ht_id}}": {"name": "Anders"},
    f"POST {ROOT}house-type-variants/": {"house_type_id": "{ht}", "code": "N"},
    f"PATCH {ROOT}house-type-variants/{{v_id}}": {"name": "Anders"},
    f"POST {ROOT}option-groups/": {"development_id": "{dev}", "code": "kit"},
    f"PATCH {ROOT}option-groups/{{g_id}}": {"name": "Anders"},
    f"POST {ROOT}options/": {"group_id": "{group}", "code": "n1"},
    f"PATCH {ROOT}options/{{o_id}}": {"name": "Anders"},
    f"POST {ROOT}house-type-catalogue/": {"project_id": "{shared}", "code": "RH_1", "name": "Reihe"},
    f"PATCH {ROOT}house-type-catalogue/{{entry_id}}": {"name": "Anders"},
    f"POST {ROOT}selections/": {"buyer_id": "{buyer}"},
    f"PATCH {ROOT}selections/{{s_id}}": {"notes": "n"},
    f"POST {ROOT}selections/{{s_id}}/items": {"option_id": "{option}"},
    f"POST {ROOT}buyers/": {"development_id": "{dev}", "full_name": "Neu"},
    f"PATCH {ROOT}buyers/{{b_id}}": {"language": "fr"},
    f"PATCH {ROOT}leads/{{lead_id}}": {"notes": "n"},
}

CASES += [
    # Developments.
    write("POST", "least", ROOT + "developments/", "development", {"project_id": "{shared}", "code": "NEU-1"}),
    write(
        "POST",
        "every field",
        ROOT + "developments/",
        "development",
        _DEVELOPMENT,
        check=shows(code="NEU-1", total_area_m2="1000.01", latitude="49.1234568"),
    ),
    stays("a development of others", "POST", "developments/", {**_DEVELOPMENT, "project_id": "{foreign}"}, 404),
    stays("a development with a null area", "POST", "developments/", {**_DEVELOPMENT, "total_area_m2": None}, 422),
    stays("a development too far north", "POST", "developments/", {**_DEVELOPMENT, "latitude": 90.5}, 422),
    *rest("PATCH", "every field", "developments/{dev}", "development", without(_DEVELOPMENT, "project_id", "code")),
    write("PATCH", "nothing sent", ROOT + "developments/{dev}", "development", {}, leaves={}),
    stays("a development with no name", "PATCH", "developments/{dev}", {"name": None}),
    # House types and variants.
    write("POST", "least", ROOT + "house-types/", "house_type", {"development_id": "{dev}", "code": "N1"}),
    write("POST", "every field", ROOT + "house-types/", "house_type", _HOUSE, check=shows(total_area_m2="140.01")),
    stays("a house type with a taken code", "POST", "house-types/", {**_HOUSE, "code": "A"}),
    stays("a house type of others", "POST", "house-types/", {**_HOUSE, "development_id": "{far_dev}"}, 404),
    stays("a house type with no level", "POST", "house-types/", {**_HOUSE, "levels": 0}, 422),
    *rest("PATCH", "every field", "house-types/{ht}", "house_type", without(_HOUSE, "development_id", "code")),
    *rest("DELETE", "one", "house-types/{spare_type}", "house_type", again=404),
    write("POST", "least", ROOT + "house-type-variants/", "house_type_variant", {"house_type_id": "{ht}", "code": "N"}),
    write("POST", "every field", ROOT + "house-type-variants/", "house_type_variant", _VARIANT),
    stays("a variant with a taken code", "POST", "house-type-variants/", {**_VARIANT, "code": "V1"}),
    *rest(
        "PATCH",
        "every field",
        "house-type-variants/{variant}",
        "house_type_variant",
        without(_VARIANT, "house_type_id", "code"),
    ),
    *rest("DELETE", "one", "house-type-variants/{spare_variant}", "house_type_variant", again=404),
    # Option groups and options.
    write("POST", "least", ROOT + "option-groups/", "buyer_option_group", {"development_id": "{dev}", "code": "kit"}),
    write("POST", "every field", ROOT + "option-groups/", "buyer_option_group", _GROUP),
    stays("a group of others", "POST", "option-groups/", {**_GROUP, "development_id": "{far_dev}"}, 404),
    *rest(
        "PATCH", "every field", "option-groups/{group}", "buyer_option_group", without(_GROUP, "development_id", "code")
    ),
    write("PATCH", "no maximum", ROOT + "option-groups/{group}", "buyer_option_group", {"max_count": None}),
    *rest("DELETE", "one", "option-groups/{spare_group}", "buyer_option_group", again=404),
    write("POST", "least", ROOT + "options/", "buyer_option", {"group_id": "{group}", "code": "n1"}),
    write("POST", "every field", ROOT + "options/", "buyer_option", _OPTION, check=shows(price_delta="-10.01")),
    stays("an option of no group", "POST", "options/", {**_OPTION, "group_id": UNKNOWN}, 404),
    *rest("PATCH", "every field", "options/{option}", "buyer_option", without(_OPTION, "group_id", "code")),
    *rest("DELETE", "one", "options/{spare_option}", "buyer_option", again=404),
    # The catalogue.
    write("POST", "every field", ROOT + "house-type-catalogue/", "house_type_catalogue", _ENTRY),
    stays(
        "an entry with a taken code",
        "POST",
        "house-type-catalogue/",
        {**_ENTRY, "code": "T1", "country_code": "DE"},
        409,
    ),
    stays("an entry dearer at least", "POST", "house-type-catalogue/", {**_ENTRY, "typical_price_min": "101"}),
    stays("an entry of others", "POST", "house-type-catalogue/", {**_ENTRY, "project_id": "{foreign}"}, 404),
    *rest(
        "PATCH",
        "every field",
        "house-type-catalogue/{tenant_entry}",
        "house_type_catalogue",
        without(_ENTRY, "project_id", "code"),
    ),
    write(
        "PATCH",
        "the same name",
        ROOT + "house-type-catalogue/{tenant_entry}",
        "house_type_catalogue",
        {"name": "Eigenes"},
        leaves={},
    ),
    stays("a preset is not changed", "PATCH", "house-type-catalogue/{preset}", {"name": "x"}),
    stays("a preset is not removed", "DELETE", "house-type-catalogue/{preset}", None, 403, "manager"),
    *rest("DELETE", "one", "house-type-catalogue/{tenant_entry}", "house_type_catalogue", again=404),
    # Selections.
    write(
        "POST", "least", ROOT + "selections/", "buyer_selection", {"buyer_id": "{buyer2}"}, check=shows(currency="EUR")
    ),
    stays("a selection of others", "POST", "selections/", {"buyer_id": "{far_buyer}"}, 404),
    *rest("PATCH", "notes", "selections/{selection}", "buyer_selection", {"notes": "n", "metadata": {"a": 1}}),
    stays("a selection is not locked here", "PATCH", "selections/{selection}", {"status": "locked"}, 409),
    stays("a locked selection keeps its notes", "PATCH", "selections/{locked_selection}", {"notes": "n"}, 409),
    stays("a locked selection stays", "DELETE", "selections/{locked_selection}", None, 409, "manager"),
    act(
        "a selection goes with its lines",
        "selections/{selection}",
        {"DELETE buyer_selection": 1, "DELETE buyer_selection_item": 1},
        method="DELETE",
        who="manager",
        expect=204,
        again=404,
    ),
    write(
        "POST",
        "submitted",
        ROOT + "selections/{selection}/submit",
        "buyer_selection",
        expect=200,
        leaves=None,
        by="rust",
    ),
    stays("a locked selection is not submitted", "POST", "selections/{locked_selection}/submit", None, 409),
    stays("a selection submitted by a stranger", "POST", "selections/{selection}/submit", None, 404, "stranger"),
    Case(
        "a line is added",
        ROOT + "selections/{selection}/items",
        method="POST",
        body={"option_id": "{option}", "quantity": 3, "unit_price_snapshot": "10.005", "metadata": {"a": 1}},
        expect=201,
        leaves={f"INSERT {_PD}buyer_selection_item": 1, f"UPDATE {_PD}buyer_selection": 2},
    ),
    stays("a line of an option not offered", "POST", "selections/{selection}/items", {"option_id": "{spare_option}"}),
    stays(
        "a line on a locked selection", "POST", "selections/{locked_selection}/items", {"option_id": "{option}"}, 409
    ),
    act(
        "a line is removed",
        "selections/{selection}/items/{item}",
        {"DELETE buyer_selection_item": 1, "UPDATE buyer_selection": 1},
        method="DELETE",
        expect=204,
        again=404,
    ),
    taken(
        "a line of another selection",
        "DELETE",
        "selections/{locked_selection}/items/{item}",
        {"DELETE buyer_selection_item": 1, "UPDATE buyer_selection": 1},
        expect=204,
    ),
    # Buyers.
    Case(
        "a buyer with a new contact",
        ROOT + "buyers/",
        method="POST",
        body=_BUYER,
        expect=201,
        leaves={f"INSERT {_PD}buyer": 1, f"UPDATE {_PD}buyer": 1, "INSERT oe_contacts_contact": 1},
    ),
    write("POST", "no contact", ROOT + "buyers/?sync_to_contacts=false", "buyer", _BUYER),
    taken(
        "a buyer for a portal sign-in",
        "POST",
        "buyers/?sync_to_contacts=false",
        {"INSERT buyer": 1},
        {**_BUYER, "portal_user_id": UNKNOWN},
        expect=201,
    ),
    stays("a buyer of others", "POST", "buyers/", {**_BUYER, "development_id": "{far_dev}"}, 404),
    stays("a buyer of a negative value", "POST", "buyers/", {**_BUYER, "contract_value": -1}, 422),
    Case(
        "a buyer and the contact change",
        ROOT + "buyers/{buyer}",
        method="PATCH",
        body={"full_name": "Zoë Neu", "email": "zn@example.com", "phone": "+49 3", "deposit_amount": "5"},
        leaves={f"UPDATE {_PD}buyer": 1, "UPDATE oe_contacts_contact": 1},
    ),
    write("PATCH", "nothing sent", ROOT + "buyers/{buyer}", "buyer", {}, leaves={}),
    stays("a buyer cannot go back", "PATCH", "buyers/{buyer2}", {"status": "lead"}, 409),
    stays("a buyer on a unit of others", "PATCH", "buyers/{buyer}", {"plot_id": "{far_plot}"}),
    stays("a buyer changed by a stranger", "PATCH", "buyers/{buyer}", {"language": "fr"}, 404, "stranger"),
    *rest("DELETE", "one with nothing", "buyers/{buyer3}", "buyer", again=404),
    stays("a buyer under contract stays", "DELETE", "buyers/{buyer}", None, 409, "manager"),
    # Leads.
    Case(
        "a lead and the contact change",
        ROOT + "leads/{lead}",
        method="PATCH",
        body=without(_LEAD, "status"),
        leaves={f"UPDATE {_PD}lead": 1, "UPDATE oe_contacts_contact": 1},
    ),
    write("PATCH", "a step further", ROOT + "leads/{spare_lead}", "lead", {"status": "negotiating"}),
    stays("a lead that skips a step", "PATCH", "leads/{spare_lead}", {"status": "new"}, 409),
    taken(
        "a lead moved to others",
        "PATCH",
        "leads/{spare_lead}",
        {"UPDATE lead": 1},
        {"development_id": "{far_dev}"},
    ),
    stays("a lead changed by a stranger", "PATCH", "leads/{lead}", {"notes": "n"}, 404, "stranger"),
    *rest("DELETE", "one", "leads/{spare_lead}", "lead", again=404),
]


# ── Writes of contracts and of the ledger ────────────────────────────────


_SCHEDULE = {
    "sales_contract_id": "{bare_contract}",
    "currency": "eur",
    "total_amount": "100000.005",
    "late_fee_pct": "1.005",
    "grace_period_days": 14,
    "metadata": {"n": 1},
}
_INSTALMENT = {
    "schedule_id": "{schedule}",
    "sequence": 3,
    "milestone_label": " Rohbau ",
    "milestone_event": "shell",
    "due_date": "2027-01-31",
    "amount": "2500.005",
    "invoice_ref": "R-1",
    "metadata": {"n": 1},
}
_ACCOUNT = {
    "development_id": "{dev}",
    "regulator_ref": "maharera",
    "regulator_account_number": "A-1",
    "bank_name": "Bank",
    "iban": " de89 3704 0044 0532 0130 00 ",
    "swift_bic": "COBADEFF",
    "currency": "eur",
    "opened_at": "2026-01-01",
    "is_active": False,
    "metadata": {"n": 1},
}
_LIST = {
    "name": " Herbst ",
    "effective_from": "2026-09-01",
    "effective_to": "2026-12-31",
    "currency": "eur",
    "notes": "n",
    "entries": [{"plot_id": "{p3}", "base_price": "100000.005"}, {"plot_id": "{p4}", "base_price": 0}],
    "rules": [],
}
_RULE = {
    "name": "Fr\u00fch",
    "rule_type": "early_bird",
    "condition_json": {"before": "2027-01-01"},
    "adjustment_pct": "-2.5005",
    "adjustment_fixed": "10.005",
    "priority": 5,
    "active": False,
    "effective_from": "2026-01-01",
    "effective_to": "2026-12-31",
    "max_uses": 3,
}
_RULES = "price-lists/{price_list}/rules/"
_PAY = "payment-schedules/"

BODY |= {
    f"PATCH {ROOT}contract-parties/{{party_id}}": {"signing_order": 3},
    f"PATCH {ROOT}reservations/{{r_id}}": {"cooling_off_days": 3},
    f"PATCH {ROOT}sales-contracts/{{spa_id}}": {"language": "de"},
    f"POST {ROOT}payment-schedules/": {"sales_contract_id": "{bare_contract}", "currency": "EUR", "total_amount": 1},
    f"PATCH {ROOT}payment-schedules/{{schedule_id}}": {"grace_period_days": 3},
    f"POST {ROOT}instalments/": {"schedule_id": "{schedule}", "sequence": 3, "amount": 1},
    f"PATCH {ROOT}instalments/{{ins_id}}": {"milestone_label": "x"},
    f"POST {ROOT}escrow-accounts/": without(_ACCOUNT, "iban"),
    f"PATCH {ROOT}escrow-accounts/{{account_id}}": {"bank_name": "x"},
    f"PATCH {ROOT}escrow-transactions/{{tx_id}}": {"bank_reference": "x"},
    f"POST {ROOT}developments/{{dev_id}}/price-lists/": without(_LIST, "entries"),
    f"PATCH {ROOT}price-lists/{{price_list_id}}": {"name": "x"},
    f"POST {ROOT}price-lists/{{price_list_id}}/rules/": _RULE,
    f"PATCH {ROOT}price-lists/{{price_list_id}}/rules/{{rule_id}}": {"priority": 7},
}

BASE[f"DELETE {ROOT}sales-contracts/{{spa_id}}"] = ROOT + "sales-contracts/{bare_contract}"

CASES += [
    # Contract parties.
    *rest(
        "PATCH",
        "every field",
        "contract-parties/{party}",
        "contract_party",
        {
            "ownership_pct": "59.995",
            "party_role": "co_owner",
            "signing_order": 4,
            "signed_at": "2026-05-06T07:08:09+02:00",
            "signature_ref": "s",
            "metadata": {"a": 1},
        },
    ),
    stays("shares above the whole", "PATCH", "contract-parties/{party}", {"ownership_pct": "60.01"}, 422),
    stays("a share of null", "PATCH", "contract-parties/{party}", {"ownership_pct": None}),
    # Reservations.
    *rest(
        "PATCH",
        "every field",
        "reservations/{reservation}",
        "reservation",
        {"expires_at": "2027-01-01", "cooling_off_days": 90, "metadata": {"a": 1}},
    ),
    stays("a cooling off too long", "PATCH", "reservations/{reservation}", {"cooling_off_days": 91}, 422),
    # Sales contracts.
    *rest(
        "PATCH",
        "every field",
        "sales-contracts/{contract}",
        "sales_contract",
        {
            "signing_date": "2026-05-01",
            "governing_law": "DE",
            "language": "de",
            "total_price_breakdown": {"base": "1", "extra": [1.5]},
            "total_value": "10.005",
            "currency": "chf",
            "e_sign_envelope_id": "e",
            "terms_version": "v2",
            "metadata": {"a": 1},
        },
    ),
    stays("a signed contract is read only", "PATCH", "sales-contracts/{contract2}", {"language": "de"}, 409),
    stays("a signed contract stays", "DELETE", "sales-contracts/{contract2}", None, 409, "manager"),
    act(
        "a draft with no money goes",
        "sales-contracts/{planned_contract}",
        {"DELETE sales_contract": 1, "DELETE payment_schedule": 1},
        method="DELETE",
        who="manager",
        expect=204,
        again=404,
    ),
    stays("a contract with money paid stays", "DELETE", "sales-contracts/{contract}", None, 409, "manager"),
    # Payment schedules.
    write("POST", "every field", ROOT + _PAY, "payment_schedule", _SCHEDULE),
    stays("a second schedule", "POST", _PAY, {**_SCHEDULE, "sales_contract_id": "{contract}"}, 409),
    stays("a schedule in no currency", "POST", _PAY, {**_SCHEDULE, "currency": "E1"}, 422),
    *rest(
        "PATCH",
        "every field",
        _PAY + "{schedule}",
        "payment_schedule",
        {"late_fee_pct": "100", "grace_period_days": 365, "metadata": {"a": 1}},
    ),
    write(
        "POST", "suspended", ROOT + _PAY + "{schedule}/suspend", "payment_schedule", expect=200, leaves=None, by="rust"
    ),
    stays("a schedule suspended by a stranger", "POST", _PAY + "{schedule}/suspend", None, 404, "stranger"),
    # Instalments.
    write("POST", "every field", ROOT + "instalments/", "instalment", _INSTALMENT),
    stays("an instalment with a taken place", "POST", "instalments/", {**_INSTALMENT, "sequence": 1}),
    stays("an instalment below nothing", "POST", "instalments/", {**_INSTALMENT, "amount": -1}, 422),
    *rest(
        "PATCH",
        "every field",
        "instalments/{instalment}",
        "instalment",
        without(_INSTALMENT, "schedule_id", "sequence"),
    ),
    # Escrow.
    write("POST", "every field", ROOT + "escrow-accounts/", "escrow_account", _ACCOUNT),
    stays("an account with no IBAN", "POST", "escrow-accounts/", {**_ACCOUNT, "iban": "DE1"}, 422),
    stays("an account of others", "POST", "escrow-accounts/", {**_ACCOUNT, "development_id": "{far_dev}"}, 404),
    *rest(
        "PATCH",
        "every field",
        "escrow-accounts/{account}",
        "escrow_account",
        {**without(_ACCOUNT, "development_id", "regulator_ref", "currency", "opened_at"), "closed_at": "2026-02-01"},
    ),
    *rest("DELETE", "empty", "escrow-accounts/{empty_account}", "escrow_account", again=404),
    Case(
        "an account with a matched transaction stays",
        ROOT + "escrow-accounts/{settled_account}",
        method="DELETE",
        who="manager",
        expect=409,
        by="python",
        leaves={},
    ),
    *rest(
        "PATCH",
        "every field",
        "escrow-transactions/{transaction}",
        "escrow_transaction",
        {"source_reference": "s", "bank_reference": "b", "metadata": {"a": 1}},
    ),
    *rest("DELETE", "unmatched", "escrow-transactions/{transaction}", "escrow_transaction", again=404),
    Case(
        "a matched transaction stays",
        ROOT + "escrow-transactions/{settled_transaction}",
        method="DELETE",
        who="manager",
        expect=409,
        by="python",
        leaves={},
    ),
    # Price lists and rules.
    act(
        "a price list with its prices",
        "developments/{dev}/price-lists/",
        {"INSERT price_list": 1, "INSERT price_list_entry": 2},
        _LIST,
        expect=201,
    ),
    stays(
        "a price for a unit of others",
        "POST",
        "developments/{dev}/price-lists/",
        {**_LIST, "entries": [{"plot_id": "{far_plot}", "base_price": 1}]},
        422,
    ),
    taken(
        "a price list with rules",
        "POST",
        "developments/{dev}/price-lists/",
        {"INSERT price_list": 1, "INSERT price_list_entry": 2, "INSERT pricing_rule": 1},
        {**_LIST, "rules": [_RULE]},
        expect=201,
    ),
    *rest(
        "PATCH",
        "every field",
        "price-lists/{price_list}",
        "price_list",
        without(_LIST, "entries", "rules"),
    ),
    write("POST", "every field", ROOT + _RULES, "pricing_rule", _RULE),
    stays("an early bird with no day", "POST", _RULES, {**_RULE, "condition_json": {}}, 422),
    stays(
        "a bulk buy of one",
        "POST",
        _RULES,
        {**_RULE, "rule_type": "bulk_buy", "condition_json": {"min_plots": 1}},
        422,
    ),
    *rest("PATCH", "every field", _RULES + "{rule}", "pricing_rule", _RULE),
    *rest("DELETE", "one", _RULES + "{rule}", "pricing_rule", again=404),
]


# ── Writes of the handover, of claims and of price matrices ──────────────

_DOC = {
    "handover_id": "{handover}",
    "doc_type": "epc",
    "title": " Pass ",
    "file_url": "f",
    "is_required": True,
    "is_delivered": True,
    "metadata": {"n": 1},
}
_HANDOVER = {
    "plot_id": "{p3}",
    "scheduled_at": "2027-03-01",
    "notes": "n",
    "metadata": {"n": 1},
}
_MATRIX = {
    "development_id": "{dev}",
    "name": " Herbst ",
    "base_price_per_m2": "4500.005",
    "currency": "eur",
    "effective_from": "2026-09-01",
    "effective_to": "2026-09-01",
    "rules": [
        {"factor_type": "floor", "condition": {"min": 2}, "multiplier": "1.050"},
        {"factor_type": "view", "multiplier": 2},
    ],
    "status": "expired",
    "version": 7,
    "metadata": {"n": 1},
}
_CLAIM = "warranty-claims/{claim}"
_SNAG = "snags/{snag}"

BODY |= {
    f"POST {ROOT}handover-docs/": {"handover_id": "{handover}", "doc_type": "epc"},
    f"PATCH {ROOT}handover-docs/{{doc_id}}": {"title": "x"},
    f"POST {ROOT}handovers/": {"plot_id": "{p3}"},
    f"PATCH {ROOT}handovers/{{h_id}}": {"notes": "x"},
    f"PATCH {ROOT}snags/{{s_id}}": {"severity": "major"},
    f"POST {ROOT}snags/{{s_id}}/fix": {"fix_notes": "x"},
    f"POST {ROOT}snags/{{s_id}}/wont-fix": {"fix_notes": "x"},
    f"PATCH {ROOT}warranty-claims/{{w_id}}": {"severity": "major"},
    f"POST {ROOT}price-matrices/": without(_MATRIX, "rules"),
    f"PATCH {ROOT}price-matrices/{{matrix_id}}": {"name": "x"},
}

CASES += [
    # Documents of a handover.
    write("POST", "every field", ROOT + "handover-docs/", "handover_doc", _DOC, check=shows(title="Pass")),
    stays("a document of no kind", "POST", "handover-docs/", {**_DOC, "doc_type": "x"}, 422),
    *rest("PATCH", "delivered", "handover-docs/{doc}", "handover_doc", without(_DOC, "handover_id", "doc_type")),
    write("PATCH", "not delivered", ROOT + "handover-docs/{doc}", "handover_doc", {"is_delivered": False}),
    *rest("DELETE", "one", "handover-docs/{doc}", "handover_doc", again=404),
    # Handovers.
    write("POST", "every field", ROOT + "handovers/", "handover", _HANDOVER),
    stays("a handover of others", "POST", "handovers/", {**_HANDOVER, "plot_id": "{far_plot}"}, 404),
    *rest(
        "PATCH",
        "every field",
        "handovers/{handover2}",
        "handover",
        {
            "scheduled_at": None,
            "completed_at": "2026-09-02",
            "snag_count_at_handover": 3,
            "final_check_passed": True,
            "keys_handed_over_at": "2026-09-02",
            "customer_signature_ref": "s",
            "notes": "n",
            "metadata": {"a": 1},
        },
    ),
    *rest("DELETE", "one without documents", "handovers/{handover2}", "handover", again=404),
    # Snags.
    *rest(
        "PATCH",
        "every field",
        _SNAG,
        "snag",
        {
            "category": "safety",
            "location_in_plot": "Bad",
            "severity": "safety",
            "description": "d",
            "status": "in_progress",
            "fixed_at": "2026-01-01",
            "fix_notes": "n",
            "cost_impact": "10.005",
            "metadata": {"a": 1},
        },
    ),
    write("POST", "fixed", ROOT + _SNAG + "/fix", "snag", {"fix_notes": " n "}, expect=200, leaves=None, by="rust"),
    write("POST", "not to be fixed", ROOT + _SNAG + "/wont-fix", "snag", {}, expect=200, leaves=None, by="rust"),
    stays("a snag fixed by a stranger", "POST", _SNAG + "/fix", {}, 404, "stranger"),
    *rest("DELETE", "one", _SNAG, "snag", again=404),
    # Warranty claims.
    *rest(
        "PATCH",
        "every field",
        _CLAIM,
        "warranty_claim",
        {
            "category": "structural",
            "severity": "critical",
            "description": "d",
            "photos": ["a", " b "],
            "status": "under_review",
            "sla_deadline": "2027-01-01",
            "handover_id": "{handover}",
            "resolution_notes": "r",
            "metadata": {"a": 1},
        },
    ),
    taken(
        "a claim on the handover of another unit",
        "PATCH",
        _CLAIM,
        {"UPDATE warranty_claim": 1},
        {"handover_id": "{handover2}"},
    ),
    stays("a claim that cannot go back", "PATCH", "warranty-claims/{claim3}", {"status": "raised"}, 409),
    write("POST", "accepted", ROOT + "warranty/{claim}/accept", "warranty_claim", expect=200, leaves=None, by="rust"),
    write("POST", "rejected", ROOT + "warranty/{claim}/reject", "warranty_claim", expect=200, leaves=None, by="rust"),
    write("POST", "closed", ROOT + "warranty/{claim}/close", "warranty_claim", expect=200, leaves=None, by="rust"),
    stays("a rejected claim is not accepted", "POST", "warranty/{claim2}/accept", None, 409),
    stays("a claim closed by a stranger", "POST", "warranty/{claim}/close", None, 404, "stranger"),
    *rest("DELETE", "one", _CLAIM, "warranty_claim", again=404),
    # Price matrices.
    write("POST", "every field", ROOT + "price-matrices/", "price_matrix", _MATRIX, check=shows(currency="EUR")),
    stays("a matrix that ends first", "POST", "price-matrices/", {**_MATRIX, "effective_to": "2026-08-31"}, 422),
    stays(
        "a matrix with a factor of nothing",
        "POST",
        "price-matrices/",
        {**_MATRIX, "rules": [{"factor_type": "floor", "multiplier": 0}]},
        422,
    ),
    stays(
        "a matrix with a factor past every bound",
        "POST",
        "price-matrices/",
        {**_MATRIX, "rules": [{"factor_type": "floor", "multiplier": "1" + "0" * 22}]},
        422,
    ),
    *rest("PATCH", "every field", "price-matrices/{matrix}", "price_matrix", without(_MATRIX, "development_id")),
    *rest("DELETE", "one", "price-matrices/{matrix}", "price_matrix", again=404),
]

# ── Writes that tell the other modules ───────────────────────────────────

_NOTED_SNAG = {
    "handover_id": "{handover}",
    "buyer_id": "{buyer}",
    "category": "finishing",
    "location_in_plot": " Küche ",
    "severity": "safety",
    "description": " Fliese gerissen ",
    "status": "fixed",
    "reported_at": "2026-03-01",
    "cost_impact": "12.5",
    "metadata": {"b": "Süd", "a": [1, None]},
}
#: One event, sent to the webhook of the seeds.
_SENT = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
# The punch list answers the event with an item of its own, which the snag then points at. A claim follows,
# with an event of its own.
_FOUND = {
    f"INSERT {PREFIX}snag": 1,
    f"INSERT {PREFIX}warranty_claim": 1,
    "INSERT oe_punchlist_item": 1,
    f"UPDATE {PREFIX}snag": 1,
    "INSERT oe_integrations_delivery": 2,
    "UPDATE oe_integrations_delivery": 2,
}
_MATCH = {"bank_reference": " KTO-2026-7 "}

CASES += [
    write("POST", "every field", ROOT + "snags/", "snag", _NOTED_SNAG, leaves=_FOUND, check=shows(cost_impact="12.5")),
    write(
        "POST",
        "defaults",
        ROOT + "snags/",
        "snag",
        {"handover_id": "{handover}", "description": "Kratzer"},
        leaves=_FOUND,
        check=shows(cost_impact="0", severity="minor"),
    ),
    write("POST", "unknown buyer", ROOT + "snags/", "snag", {**_NOTED_SNAG, "buyer_id": UNKNOWN}, 500),
    *bad("POST", ROOT + "snags/", "snag", _NOTED_SNAG, description="  ", severity="huge", reported_at="1.3.2026"),
    stays("a snag by a stranger", "POST", "snags/", _NOTED_SNAG, 404, "stranger"),
]

for _name, _path, _table, _body in (
    ("reconcile_escrow_transaction", "escrow-transactions/{transaction}/reconcile", "escrow_transaction", _MATCH),
    ("activate_price_matrix", "price-matrices/{matrix}/activate", "price_matrix", None),
    ("activate_price_list", "price-lists/{price_list}/activate/", "price_list", None),
):
    CASES += [
        Case(
            _name,
            ROOT + _path,
            method="POST",
            body=_body,
            leaves={f"UPDATE {PREFIX}{_table}": 1, **_SENT},
        ),
        stays(f"{_name} by a stranger", "POST", _path, _body, 404, "stranger"),
    ]

CASES += [
    stays("reconcile without a reference", "POST", "escrow-transactions/{transaction}/reconcile", {}, 422),
]
CASES += rest("DELETE", "one", "handovers/{handover2}", "handover", again=404)


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "POST broker, defaults", "metadata"),
    as_sent(CASES, "POST broker_licence, defaults", "metadata"),
    as_sent(CASES, "POST commission_agreement, defaults", "metadata", "structure"),
    as_sent(CASES, "POST buyer_option_group, least", "metadata"),
    as_sent(CASES, "POST buyer_option, least", "metadata"),
    as_sent(CASES, "POST buyer_selection, least", "metadata"),
    as_sent(CASES, "POST price_matrix, every field", "metadata", "rules"),
    as_sent(CASES, "POST payment_schedule, every field", "metadata"),
    as_sent(CASES, "POST instalment, every field", "metadata"),
    as_sent(CASES, "POST snag, every field", "metadata"),
    as_sent(CASES, "POST handover_doc, every field", "metadata"),
    as_sent(CASES, "POST handover, every field", "metadata"),
    as_sent(CASES, "POST house_type_variant, least", "metadata"),
    as_sent(CASES, "POST phase, least", "metadata"),
    as_sent(CASES, "POST block, least", "metadata"),
    as_sent(CASES, "POST plot, least", "metadata"),
    as_sent(CASES, "POST escrow_account, every field", "metadata"),
    as_sent(CASES, "POST pricing_rule, every field", "condition"),
    as_sent(CASES, "a buyer with a new contact", "metadata"),
]


# ── Steps of a sale, told to the other modules ───────────────────────────


def moved(name: str, path: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    """A step that answers; what the subscribers of its event write is compared but not counted."""
    return Case(name, ROOT + path, method=how.pop("method", "POST"), body=body, expect=expect, leaves=None, **how)


def set_to(table: str, key: str, **values: str) -> Any:
    """Before a case: the record `key` with these texts."""

    async def change(world: World) -> None:
        for column, value in values.items():
            await world.db.execute(f"UPDATE {PREFIX}{table} SET {column} = $1 WHERE id = $2", value, world.objects[key])

    return change


_FREE_PLOT = set_to("plot", "p5", status="planned")
_HELD_PLOT = set_to("plot", "p5", status="reserved")
_RESERVATION = {
    "plot_id": "{p3}",
    "deposit_amount": "2500.005",
    "currency": "eur",
    "cooling_off_days": 14,
    "expires_at": "2027-03-31",
    "metadata": {"z": 1, "a": 2},
}
_CONTRACT = {
    "plot_id": "{p3}",
    "signing_date": "2026-11-01",
    "governing_law": "DE",
    "language": "de",
    "total_price_breakdown": {"zz": "1", "a": [1.5]},
    "total_value": "420000.005",
    "currency": "eur",
    "terms_version": "v1",
    "metadata": {"z": 1, "a": 2},
}
_PARTY = {
    "sales_contract_id": "{bare_contract}",
    "buyer_id": "{buyer}",
    "ownership_pct": "50",
    "metadata": {"z": 1, "a": 2},
}
_COMPLETE = {"completed_at": "2026-12-01", "customer_signature_ref": "sig", "snag_count_at_handover": 2, "notes": " n "}
_CONTRACTED = {
    "contract_value": "400000.005",
    "currency": "EUR",
    "contract_signed_at": "2026-12-01",
    "deposit_paid_at": "2026-12-02",
    "deposit_amount": "20000",
    "jurisdiction": "de",
}
_CANCEL = {"cancelled_at": "2026-12-01", "reason": " moved away "}
_RES = "reservations/{reservation}"
_SPA = "sales-contracts/{contract}"
_SPA2 = "sales-contracts/{contract2}"
_INS = "instalments/{instalment}"

BODY |= {
    f"POST {ROOT}reservations/": {"plot_id": "{p3}", "deposit_amount": 1, "currency": "EUR"},
    f"POST {ROOT}sales-contracts/": {"plot_id": "{p3}"},
    f"POST {ROOT}sales-contracts/{{spa_id}}/send-for-signature": {},
    f"POST {ROOT}sales-contracts/{{spa_id}}/sign": {},
    f"POST {ROOT}contract-parties/": _PARTY,
    f"POST {ROOT}instalments/{{ins_id}}/mark-paid": {"amount": 1},
    f"POST {ROOT}instalments/{{ins_id}}/waive": {"reason": "goodwill"},
    f"POST {ROOT}buyers/{{b_id}}/cancel": _CANCEL,
    f"POST {ROOT}buyers/{{b_id}}/contract": _CONTRACTED,
    f"POST {ROOT}handovers/{{h_id}}/complete": _COMPLETE,
    f"POST {ROOT}warranty-claims/{{w_id}}/assign": {"assigned_to_user_id": None},
}

CASES += [
    # Reservations.
    moved("a reservation cancelled", _RES + "/cancel", before=_HELD_PLOT),
    moved("a reservation expired", _RES + "/expire", before=_HELD_PLOT),
    moved("a cancel repeated", _RES + "/cancel", expect=200, again=409),
    moved("cancels at once", _RES + "/cancel", expect=0, together=4, statuses=(200, 409), python_repeats=True),
    moved("a reservation made", "reservations/", _RESERVATION, 201),
    moved(
        "a reservation with defaults", "reservations/", {"plot_id": "{p3}", "deposit_amount": 0, "currency": "CHF"}, 201
    ),
    stays("a plot already reserved", "POST", "reservations/", {**_RESERVATION, "plot_id": "{p5}"}, 409),
    stays("a reservation in no currency", "POST", "reservations/", {**_RESERVATION, "currency": "E1"}, 422),
    # Sales contracts.
    moved("a contract drafted", "sales-contracts/", _CONTRACT, 201),
    moved("a contract with defaults", "sales-contracts/", {"plot_id": "{p3}"}, 201),
    stays("a contract on a plot of others", "POST", "sales-contracts/", {"plot_id": "{far_plot}"}, 404),
    moved("sent for signature", _SPA + "/send-for-signature", {"e_sign_envelope_id": "env-9"}),
    stays("sent with no primary party", "POST", "sales-contracts/{bare_contract}/send-for-signature", {}, 409),
    moved("countersigned", _SPA2 + "/sign", {"signing_date": "2026-12-03"}),
    stays("a draft is not signed", "POST", _SPA + "/sign", {}, 409),
    moved("a contract cancelled", _SPA + "/cancel"),
    moved("a signed contract cancelled", _SPA2 + "/cancel", again=409),
    # Contract parties.
    stays(
        "shares past the whole",
        "POST",
        "contract-parties/",
        {**_PARTY, "sales_contract_id": "{contract}", "buyer_id": "{buyer3}"},
        422,
    ),
    moved("a share of three places", "contract-parties/", {**_PARTY, "ownership_pct": "1.005"}, 201, by="python"),
    moved(
        "a party removed",
        "contract-parties/{party}",
        expect=204,
        method="DELETE",
        before=set_to("sales_contract", "contract", status="draft"),
    ),
    # Instalments and schedules.
    moved("paid in part", _INS + "/mark-paid", {"amount": "100.005", "invoice_ref": "R-9"}),
    moved("paid in full", _INS + "/mark-paid", {"amount": "1000000", "paid_at": "2026-12-05T10:00:00+01:00"}),
    moved("paid to the last cent but one", _INS + "/mark-paid", {"amount": "999999.99"}),
    stays("paid too much", "POST", _INS + "/mark-paid", {"amount": "1000000.02"}, 422),
    stays("a payment of nothing", "POST", _INS + "/mark-paid", {"amount": 0}, 422),
    moved("a demand", _INS + "/issue-demand"),
    moved(
        "a demand that is late",
        _INS + "/issue-demand",
        before=set_to("instalment", "instalment", status="due", due_date="2020-01-01"),
    ),
    moved("waived, and the schedule with it", _INS + "/waive", {"reason": " goodwill "}, again=409),
    moved("waived with no reason", _INS + "/waive", {"reason": " "}),
    moved(
        "a suspended schedule in force again",
        "payment-schedules/{schedule}/activate",
        before=set_to("payment_schedule", "schedule", status="suspended"),
    ),
    moved(
        "an active schedule",
        "payment-schedules/{schedule}/activate",
        before=set_to("payment_schedule", "schedule", status="active"),
    ),
    # Buyers.
    moved("a reserved buyer walks away", "buyers/{buyer4}/cancel", _CANCEL, again=409),
    moved(
        "a contracted buyer forfeits",
        "buyers/{buyer4}/cancel",
        _CANCEL,
        before=set_to("buyer", "buyer4", status="contracted"),
    ),
    moved(
        "German law keeps nothing",
        "buyers/{buyer4}/cancel",
        {**_CANCEL, "jurisdiction_override": "de"},
        before=set_to("buyer", "buyer4", status="contracted"),
    ),
    moved(
        "a buyer contracted",
        "buyers/{buyer4}/contract",
        _CONTRACTED,
        before=set_to("buyer", "buyer4", status="reserved"),
    ),
    moved(
        "a buyer contracted with the least",
        "buyers/{buyer4}/contract",
        {"contract_value": 0, "currency": "EUR", "contract_signed_at": "2026-12-01"},
    ),
    # Handovers, selections and warranty claims.
    moved("a handover completed", "handovers/{handover2}/complete", _COMPLETE),
    moved("a handover already completed", "handovers/{handover}/complete", _COMPLETE),
    moved("a selection locked", "selections/{selection}/lock"),
    moved("a locked selection", "selections/{locked_selection}/lock"),
    moved("locked and handed to production", "selections/{locked_selection}/submit-for-production"),
    moved("a claim assigned to nobody", "warranty-claims/{claim}/assign", {"assigned_to_user_id": None}),
]


# ── The funnel: lead, reservation, contract, claim ───────────────────────


def snag_of_the_buyer(**values: str) -> Any:
    """Before a case: the snag is one the buyer raised."""

    async def change(world: World) -> None:
        await set_to("snag", "snag", buyer_id=world.objects["buyer"], **values)(world)

    return change


_TAKEN = {
    "development_id": "{dev}",
    "source": "broker",
    "lead_score": "12.50",
    "status": "qualified",
    "full_name": " Ada Muster ",
    "email": "Ada@Example.com",
    "phone": "+49 1",
    "budget_min": "1000.5",
    "budget_max": 2000,
    "currency": "eur",
    "notes": " n ",
    "metadata": {"z": 1, "a": 2},
}
_CONVERSION = {"plot_id": "{p3}", "deposit_amount": "2500.005", "currency": "eur", "expires_at": "2027-03-31"}
_DRAFTED = {
    "signing_date": "2026-11-01",
    "total_value": "420000.005",
    "currency": "eur",
    "total_price_breakdown": {"zz": "1", "a": [1.5]},
    "metadata": {"z": 1, "a": 2},
}
_LEADS = "leads/{spare_lead}/convert-to-reservation"
_TO_SPA = "reservations/{reservation}/convert-to-spa"
_FROM_SNAG = "warranty-claims/from-snag/{snag}"

BODY |= {
    f"POST {ROOT}leads/": _TAKEN,
    f"POST {ROOT}leads/{{lead_id}}/convert-to-reservation": _CONVERSION,
    f"POST {ROOT}reservations/{{r_id}}/convert-to-spa": _DRAFTED,
}

CASES += [
    moved("a lead taken in", "leads/", _TAKEN, 201),
    moved("a lead with nothing", "leads/", {}, 201),
    moved("a lead not mirrored", "leads/?sync_to_contacts=false", _TAKEN, 201),
    stays("a lead on a development of others", "POST", "leads/", {"development_id": "{far_dev}"}, 404),
    stays("a lead of an unknown house type", "POST", "leads/", {"preferred_house_type_id": "{dev}"}, 422),
    stays("a lead scored past the scale", "POST", "leads/", {"lead_score": 101}, 422),
    moved("a lead reserves", _LEADS, _CONVERSION, 201),
    moved("a lead reserves with no buyer", _LEADS, {**_CONVERSION, "create_buyer": False}, 201),
    stays("a lead onto a reserved plot", "POST", _LEADS, {**_CONVERSION, "plot_id": "{p5}"}, 409),
    stays("a lead with a deposit below nothing", "POST", _LEADS, {**_CONVERSION, "deposit_amount": -1}, 422),
    moved("a reservation to contract", _TO_SPA, _DRAFTED, 201, again=409),
    moved("a reservation to a numbered contract", _TO_SPA, {**_DRAFTED, "contract_number": "SPA-X-00001"}, 201),
    stays("a contract with no date", "POST", _TO_SPA, {"total_value": 1, "currency": "EUR"}, 422),
    moved("a claim from a snag", _FROM_SNAG, expect=201, before=snag_of_the_buyer()),
    moved("a claim from a major snag", _FROM_SNAG, expect=201, before=snag_of_the_buyer(severity="major")),
    moved("a claim asked for twice", _FROM_SNAG, expect=201, before=snag_of_the_buyer(), again=201),
]
