"""Customer offer business logic.

An offer is an issued document, not an export mode. A draft is re-priced from the BOQ on every save;
from ``sent`` on it is frozen and a BOQ edit makes the next revision. Arithmetic lives in
:mod:`app.modules.offers.pricing`, market data in :mod:`app.modules.offers.pack`.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import tax_components as taxes_mod
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.offers import pack as pack_mod
from app.modules.offers import pricing, validators
from app.modules.offers import text_library as library
from app.modules.offers.client_view import client_basis_texts, client_line
from app.modules.offers.models import Offer, OfferSettings, OfferTextBlock
from app.modules.offers.repository import OfferRepository
from app.modules.offers.schemas import (
    AcceptRequest,
    ChangePreview,
    ChangePreviewRequest,
    FindingOut,
    OfferCreate,
    OfferResponse,
    OfferSummary,
    OfferUpdate,
    RefreshRequest,
    SettingsUpdate,
    TextBlockIn,
    ValidationOut,
)

logger = logging.getLogger(__name__)

FALLBACK_PAYMENT_DAYS = 14
LUMP_SUM_UNITS = frozenset({"ls", "lsum", "lump sum", "psch", "pschl", "forfait", "gl", "global"})

_SECTION_OF_RULE = {
    "offer.customer_present": "customer",
    "offer.billing_address_present": "customer",
    "offer.site_address_present": "customer",
    "offer.reverse_charge_tax_id": "customer",
    "offer.address_window_fit": "customer",
    "offer.number_unique": "details",
    "offer.valid_until_present": "details",
    "offer.valid_until_after_issue": "details",
    "offer.tax_rate_known": "details",
    "offer.tax_components_valid": "details",
    "offer.draft_tax_current": "details",
    "offer.tax_split": "details",
    "offer.draft_boq_current": "items",
    "us_ca.offer.licence_number": "details",
    "fr.offer.reduced_vat_attestation": "details",
    "offer.unpriced_line": "items",
    "offer.alternative_target": "items",
    "offer.no_cost_columns": "items",
    "offer.totals_consistent": "items",
    "offer.rounding_gap": "items",
    "offer.single_currency": "items",
    "offer.stale_revision": "items",
    "offer.payment_terms_present": "texts",
    "offer.placeholders_resolved": "texts",
    "fr.offer.insurance_named": "texts",
    "offer.consumer_gross": "layout",
    "uk.offer.cancellation_notice": "layout",
}


#: Draft metadata: ids of the revisions that creating this draft replaced.
SUPERSEDED_KEY = "superseded_revisions"


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"error": code, "message": message})


def _normalise_address(raw: Any, country: str | None = None) -> dict[str, str]:
    """Contact and project addresses come in several shapes; the offer keeps one."""
    src = raw if isinstance(raw, dict) else {}

    def first(*keys: str) -> str:
        for key in keys:
            value = src.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    out = {
        "street": first("street", "line1", "text", "address"),
        "postcode": first("postcode", "postal_code", "zip", "postal"),
        "city": first("city", "town"),
        "state": first("state", "region", "province"),
        "country": first("country", "country_code") or (country or ""),
    }
    return {k: v for k, v in out.items() if v}


def _tag(locale: str | None) -> str:
    return (locale or "en").replace("_", "-").lower()


def _text_languages(locale: str | None) -> tuple[str, ...]:
    """The languages a stored text may have for a document, the exact regional one first."""
    tag = _tag(locale)
    return tuple(dict.fromkeys((tag, tag.split("-")[0])))


def town_line(addr: dict[str, Any], home_country: str = "") -> str:
    """Postcode and town. North American addresses carry the state or province between the two."""
    city, state, postcode = (str(addr.get(k) or "") for k in ("city", "state", "postcode"))
    if state and (home_country or "").upper() == "US":
        return f"{city}, {state} {postcode}".strip(", ")
    if state and str(addr.get("country") or home_country or "").strip().upper() in ("CA", "CAN", "CANADA"):
        return " ".join(p for p in (city, state, postcode) if p)
    return " ".join(p for p in (postcode, city) if p)


def address_lines(customer: dict[str, Any], *, home_country: str = "", attn_label: str = "Attn.") -> list[str]:
    """Address block lines: name, attn, street, postcode city, country only when foreign."""
    addr = customer.get("billing_address") or {}
    lines = [str(customer.get("name") or "")]
    if customer.get("attn"):
        lines.append(f"{attn_label} {customer['attn']}")
    if addr.get("street"):
        lines.append(addr["street"])
    town = town_line(addr, home_country)
    if town:
        lines.append(town)
    country = str(addr.get("country") or "")
    if country and country.upper() != (home_country or "").upper():
        lines.append(country)
    return [ln for ln in lines if ln]


def one_line(addr: dict[str, Any]) -> str:
    return ", ".join(p for p in (addr.get("street"), town_line(addr)) if p)


CONTRACT_BUDGET_CATEGORY = "contract"
#: Project metadata key naming the payment schedule its new offers start with.
PROJECT_SCHEDULE_KEY = "offer_default_schedule"


def _is_change_order_row(row: Any) -> bool:
    return isinstance(row.metadata_, dict) and row.metadata_.get("origin") == "change_order"


_TRAILING_CODE_RE = re.compile(r"\s*\[[A-Za-z0-9][A-Za-z0-9._/-]*\]\s*$")


def client_description(text: str | None) -> str:
    """A position description as the customer reads it: no trailing internal code in brackets."""
    return _TRAILING_CODE_RE.sub("", str(text or "")).strip()


def client_unit(unit: str | None) -> str:
    """The unit as people write it: a stored token such as ``ft2`` prints as ``sq ft``."""
    from app.core.unit_conversion import _IMPERIAL_DISPLAY

    raw = str(unit or "").strip()
    return _IMPERIAL_DISPLAY.get(raw) or _IMPERIAL_DISPLAY.get(raw.lower()) or raw


class OfferService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = OfferRepository(session)

    # -- sources ------------------------------------------------------------------------------

    async def _project(self, project_id: uuid.UUID) -> Any:
        from app.modules.projects.models import Project

        project = await self.session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    async def _contact(self, contact_id: uuid.UUID | None) -> Any | None:
        if contact_id is None:
            return None
        from app.modules.contacts.models import Contact

        return await self.session.get(Contact, contact_id)

    async def check_contact(self, contact_id: uuid.UUID | None, project_id: uuid.UUID, user_id: str) -> None:
        """Refuse a contact the caller could not open in the directory: its details would print on the offer.

        The project's own client is fine for everybody who works on the project.
        """
        if contact_id is None:
            return
        from app.modules.contacts.router import _require_contact_access

        client = await self._client_contact(await self._project(project_id))
        if client is not None and client.id == contact_id:
            return
        try:
            await _require_contact_access(self.session, contact_id, user_id)
        except HTTPException as exc:
            raise HTTPException(
                status_code=404, detail=translate("errors.offer_contact_not_found", locale=get_locale())
            ) from exc

    async def _client_contact(self, project: Any) -> Any | None:
        """The directory entry of the project's client. ``client_id`` may hold a typed name: then there is none."""
        try:
            contact_id = uuid.UUID(str(project.client_id or ""))
        except ValueError:
            return None
        return await self._contact(contact_id)

    async def _gather_boq(self, boq_id: uuid.UUID, *, embed: bool = False) -> dict[str, Any]:
        """Items in print order, active non-tax markups, currencies seen and the fingerprint.

        With ``embed`` the items carry sale rates: the bill's own embedding engine folds every markup
        that is included in unit rates into the rates of the lines it applies to (a scoped markup
        only loads its own section), ``markups`` keeps only the visible non-tax lines, and
        ``estimate_net`` is the bill's net without tax, the figure the printed lines must reach.
        The fingerprint always reads the bill as stored.
        """
        from app.modules.boq.embedding import NOT_EMBEDDED_BY_DEFAULT as TAX_CATEGORIES
        from app.modules.boq.gaeb_common import is_excluded_from_total
        from app.modules.boq.service import BOQService

        boq_service = BOQService(self.session)
        stored = await boq_service.get_boq_structured_for_export(boq_id)
        currencies: set[str] = set()

        def collect(structured: Any) -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []

            def add_position(pos: Any, section: str) -> None:
                meta = pos.metadata if isinstance(pos.metadata, dict) else {}
                role = str(meta.get("offer_role") or "")
                unit = (pos.unit or "").strip()
                if role not in pricing.LINE_ROLES:
                    if is_excluded_from_total(pos):
                        role = "optional"
                    elif unit.lower() in LUMP_SUM_UNITS:
                        role = "lump_sum"
                    else:
                        role = "base"
                if meta.get("currency"):
                    currencies.add(str(meta["currency"]).upper())
                items.append(
                    {
                        "kind": "item",
                        "position_id": str(pos.id),
                        "ordinal": pos.ordinal,
                        "description": client_description(pos.description),
                        "unit": client_unit(unit),
                        "quantity": str(pos.quantity),
                        "unit_rate": str(pos.unit_rate),
                        "role": role,
                        "alternative_of": str(meta.get("offer_alternative_of") or ""),
                        "by_others": bool(meta.get("offer_by_others")),
                        "section": section,
                        "image_document_id": str(pos.image_document_id)
                        if getattr(pos, "image_document_id", None)
                        else "",
                    }
                )

            for pos in structured.positions:
                add_position(pos, "")
            for sec in structured.sections:
                items.append({"kind": "section", "ordinal": sec.ordinal, "description": sec.description, "level": 0})
                for pos in sec.positions:
                    add_position(pos, sec.ordinal)
            return items

        def visible(markups: Any) -> list[dict[str, str]]:
            return [
                {"label": m.name, "amount": str(m.amount)}
                for m in markups
                if m.is_active and (m.category or "").lower() not in TAX_CATEGORIES
            ]

        stored_items = collect(stored)
        stored_markups = visible(stored.markups)
        items, markups, estimate_net = stored_items, stored_markups, None
        if embed:
            sale = (await boq_service.embed_markups_in_export(stored, taxes_apart=True))[0].payload
            items = collect(sale)
            markups = visible(sale.markups)
            # The bill's net without tax: direct cost, every folded markup, every visible non-tax line.
            estimate_net = pricing.dec(stored.direct_cost) + sum(
                (
                    pricing.dec(m.amount)
                    for m in stored.markups
                    if m.is_active and (m.category or "").lower() not in TAX_CATEGORIES
                ),
                pricing.ZERO,
            )
            # The bill prices optional and alternative items into its net; the offer lists them as
            # not included, so the printed lines must reach the net without their sale totals.
            estimate_net -= sum(
                (
                    pricing.dec(i["quantity"]) * pricing.dec(i["unit_rate"])
                    for i in items
                    if i["kind"] == "item" and i["role"] in ("optional", "alternative")
                ),
                pricing.ZERO,
            )
        priced = [i for i in stored_items if i["kind"] == "item"]
        return {
            "items": items,
            "markups": markups,
            "estimate_net": estimate_net,
            "currencies": sorted(currencies),
            "fingerprint": pricing.fingerprint(priced, stored_markups),
            "boq_name": stored.name,
            "locked": bool(stored.is_locked),
        }

    # -- settings and the text library --------------------------------------------------------

    async def settings(self) -> OfferSettings:
        return await self.repo.settings()

    async def next_number(self, pattern: str | None = None) -> str:
        cfg = await self.settings()
        pat = pattern or cfg.number_pattern
        year = date.today().year
        seq = pricing.next_sequence(pat, year, await self.repo.numbers())
        return pricing.render_number(pat, year, seq)

    async def update_settings(self, data: SettingsUpdate) -> OfferSettings:
        row = await self.settings()
        patch = data.model_dump(exclude_unset=True)
        if "schedule_templates" in patch and data.schedule_templates is not None:
            row.schedule_templates = [t.model_dump(mode="json") for t in data.schedule_templates]
            patch.pop("schedule_templates")
        names = {t.get("name") for t in row.schedule_templates or []}
        if patch.get("default_schedule") and patch["default_schedule"] not in names:
            raise HTTPException(
                status_code=422, detail=translate("errors.default_payment_schedule_unknown", locale=get_locale())
            )
        if "default_schedule" not in patch and row.default_schedule and row.default_schedule not in names:
            patch["default_schedule"] = ""
        for key, value in patch.items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    async def ensure_pack_texts(self, pack: dict[str, Any]) -> None:
        """First open seeds the company library from the project's pack, once per pack."""
        key = pack.get("texts_key") or "_default"
        cfg = await self.settings()
        if key in (cfg.texts_seeded_for or []):
            return
        for kind in pack_mod.TEXT_KINDS:
            for lang, body in ((pack.get("texts") or {}).get(kind) or {}).items():
                if not body:
                    continue
                await self.repo.add_text_block(
                    OfferTextBlock(
                        scope="company",
                        kind=kind,
                        name=kind.replace("_", " ").title(),
                        language=lang,
                        body=body,
                        is_default=True,
                        pack_key=pack.get("texts_key"),
                    )
                )
        cfg.texts_seeded_for = [*(cfg.texts_seeded_for or []), key]
        await self.session.flush()

    async def _template_texts(self, locale: str | None) -> dict[str, Any]:
        """The firm's published offer wording (Settings > Documents & templates), by offer text kind."""
        try:
            from app.modules.doc_templates.documents import OFFER_BLOCK_TO_TEXT, OFFER_KEY, offer_text_from_block
            from app.modules.doc_templates.service import published_blocks

            found = await published_blocks(self.session, OFFER_KEY, locale)
        except ImportError:
            return {}
        if not found:
            return {}
        blocks, version_id = found
        return {
            OFFER_BLOCK_TO_TEXT[b]: {
                "source": "company",
                "body": offer_text_from_block(text),
                "block_id": None,
                "template_version_id": str(version_id) if version_id else None,
            }
            for b, text in blocks.items()
            if b in OFFER_BLOCK_TO_TEXT
        }

    async def _pick_texts(self, project_id: uuid.UUID, pack: dict[str, Any], locale: str) -> dict[str, Any]:
        languages = _text_languages(locale)
        project_blocks = await self.repo.text_blocks(project_id=project_id, scope="project")
        company = await self.repo.text_blocks(scope="company")
        template = await self._template_texts(locale)
        out: dict[str, Any] = {}
        for kind in pack_mod.TEXT_KINDS:
            project_own = any(b.kind == kind and _tag(b.language) in languages for b in project_blocks)
            # Templates know no regional variants, so the company's own regional text is the closer one.
            regional_own = len(languages) > 1 and any(
                b.kind == kind and b.is_default and _tag(b.language) == languages[0] for b in company
            )
            if kind in template and not project_own and not regional_own:
                out[kind] = template[kind]
                continue
            chosen, source = None, "company"
            regional = pack_mod.regional_text(pack, kind, locale)
            pools = ((project_blocks, "project"), ([b for b in company if b.is_default], "company"))
            # A regional text comes before one in the base language, whoever's it is within its scope.
            for tags, (pool, src) in [(t, p) for t in dict.fromkeys((languages, ("en",))) for p in pools]:
                same = [b for tag in tags for b in pool if b.kind == kind and _tag(b.language) == tag]
                if same:
                    chosen, source = same[0], src
                    break
                if tags == languages and src == "company" and regional:
                    # The market's own wording in this language comes before anybody's English text.
                    break
            if chosen is not None:
                out[kind] = {"source": source, "body": chosen.body, "block_id": str(chosen.id)}
            else:
                body = regional or pack_mod.default_text(pack, kind, locale)
                out[kind] = {"source": "company", "body": body, "block_id": None}
        custom = [(b, "company") for b in company] + [(b, "project") for b in project_blocks]
        custom = [(b, src) for b, src in custom if b.kind == library.CUSTOM_KIND and b.is_default]
        # Blocks in different languages are separate rows: the closest language that has any is used.
        same_language: list[tuple[OfferTextBlock, str]] = []
        for tag in dict.fromkeys((*languages, "en")):
            same_language = [(b, src) for b, src in custom if _tag(b.language) == tag]
            if same_language:
                break
        for block, src in same_language[: library.MAX_CUSTOM_BLOCKS]:
            out[library.custom_key(block.id)] = library.custom_entry(block, src)
        return out

    async def list_text_blocks(self, project_id: uuid.UUID | None, pack: dict[str, Any] | None) -> list[OfferTextBlock]:
        if pack is not None:
            await self.ensure_pack_texts(pack)
        company = await self.repo.text_blocks(scope="company")
        project = await self.repo.text_blocks(project_id=project_id, scope="project") if project_id else []
        return [*company, *project]

    async def save_text_block(self, data: TextBlockIn, block_id: uuid.UUID | None = None) -> OfferTextBlock:
        if data.scope == "project" and data.project_id is None:
            raise HTTPException(status_code=422, detail="A project text needs a project")
        unknown = pricing.unknown_placeholders(data.body)
        if unknown:
            raise HTTPException(status_code=422, detail=f"Unknown placeholder {{{unknown[0]}}}")
        block = await self.repo.text_block(block_id) if block_id else None
        if block_id and block is None:
            raise HTTPException(status_code=404, detail=translate("errors.offer_text_not_found", locale=get_locale()))
        if block is None:
            block = await self.repo.add_text_block(
                OfferTextBlock(scope=data.scope, project_id=data.project_id, kind=data.kind, language=data.language)
            )
        block.name, block.body, block.language, block.kind = data.name, data.body, data.language, data.kind
        block.is_default, block.position = data.is_default, data.position
        if data.is_default and data.kind != library.CUSTOM_KIND:
            for other in await self.repo.text_blocks(scope=block.scope, kind=block.kind, project_id=block.project_id):
                if other.id != block.id and other.language == block.language:
                    other.is_default = False
        await self.session.flush()
        return block

    async def delete_text_block(self, block_id: uuid.UUID) -> None:
        block = await self.repo.text_block(block_id)
        if block is None:
            raise HTTPException(status_code=404, detail=translate("errors.offer_text_not_found", locale=get_locale()))
        await self.repo.delete_text_block(block)

    async def restore_pack_texts(self, pack: dict[str, Any]) -> int:
        """Re-add the pack's default texts that the company deleted; edited ones stay."""
        have = {
            (b.kind, b.language)
            for b in await self.repo.text_blocks(scope="company")
            if b.pack_key == pack.get("texts_key")
        }
        added = 0
        for kind in pack_mod.TEXT_KINDS:
            for lang, body in ((pack.get("texts") or {}).get(kind) or {}).items():
                if body and (kind, lang) not in have:
                    await self.repo.add_text_block(
                        OfferTextBlock(
                            scope="company", kind=kind, name=kind.replace("_", " ").title(), language=lang,
                            body=body, is_default=True, pack_key=pack.get("texts_key"),
                        )
                    )  # fmt: skip
                    added += 1
        return added

    # -- context --------------------------------------------------------------------------------

    async def context(self, project_id: uuid.UUID, boq_id: uuid.UUID) -> dict[str, Any]:
        project = await self._project(project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        await self.ensure_pack_texts(pack)
        cfg = await self.settings()
        locale = project.locale or "en"
        from app.modules.boq.pdf_export import _PDF_LABELS

        offers = await self.repo.list_for_boq(boq_id)
        client = await self._client_contact(project)
        return {
            "project_id": project.id,
            "boq_id": boq_id,
            "pack": pack_mod.summary(pack, locale),
            "locale": locale,
            "currency": project.currency or pack.get("currency") or "",
            "client_contact_id": client.id if client is not None else None,
            "default_validity_days": cfg.validity_days or int(pack.get("validity_days") or 30),
            "default_payment_days": cfg.payment_days,
            "default_schedule": self._project_schedule(cfg, project),
            "next_number": await self.next_number(),
            "document_languages": pack_mod.document_languages(pack, _PDF_LABELS),
            "offers": [await self._summary(o) for o in offers],
        }

    # -- building a record --------------------------------------------------------------------

    async def _customer_snapshot(self, contact: Any | None, pack: dict[str, Any]) -> tuple[dict[str, Any], str]:
        if contact is None:
            return {}, "business"
        person = " ".join(p for p in (contact.first_name, contact.last_name) if p).strip()
        company = (contact.company_name or contact.legal_name or "").strip()
        name = company or person
        addr_src = contact.billing_address if getattr(contact, "billing_address", None) else contact.address
        billing = _normalise_address(addr_src, contact.country_code)
        snapshot = {
            "name": name,
            "attn": person if company and person else "",
            "billing_address": billing,
            "vat_id": contact.vat_number or "",
            "email": contact.primary_email or "",
            "phone": contact.primary_phone or "",
            "party_kind": contact.party_kind or "",
        }
        return snapshot, self._kind_of(contact.party_kind, pack)

    @staticmethod
    def _kind_of(party_kind: str | None, pack: dict[str, Any]) -> str:
        return "private" if party_kind == "person" and pack_mod.has_consumer_rule(pack) else "business"

    async def _follow_contact(self, offer: Offer) -> None:
        """Bring a draft's customer up to its directory entry. An issued offer keeps what it was sent with."""
        if offer.status != "draft":
            return
        contact = await self._contact(offer.contact_id)
        if contact is None:
            return
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        snapshot, kind = await self._customer_snapshot(contact, pack)
        before = offer.customer or {}
        if snapshot == before:
            return
        # The offer may have been issued since it was read, and then keeps what it was sent with.
        await self.session.refresh(offer, with_for_update=True)
        if offer.status != "draft":
            return
        before = offer.customer or {}
        # A customer kind somebody chose by hand stays; the derived one follows the contact.
        if offer.customer_kind == self._kind_of(before.get("party_kind"), pack):
            offer.customer_kind = kind
        offer.customer = snapshot
        offer.texts = self._resolve_texts(offer, project, pack)
        await self.session.flush()

    async def _user_person(self, user_id: str | None) -> dict[str, str]:
        if not user_id:
            return {}
        from app.modules.users.models import User

        try:
            user = await self.session.get(User, uuid.UUID(user_id))
        except ValueError:
            return {}
        return {"name": user.full_name, "email": user.email} if user else {}

    def _default_options(self, pack: dict[str, Any], kind: str) -> dict[str, Any]:
        has_notice = bool((pack.get("consumer") or {}).get("cancellation_notice"))
        return {
            "show_section_subtotals": True,
            "optional_unit_rate_only": False,
            "acceptance_block": True,
            "company_signature": True,
            "carried_forward": False,
            "item_numbers": True,
            "show_gross": True,
            "logo_size": "M",
            "cancellation_notice": has_notice and kind == "private",
            "attestation_received": False,
        }

    async def create(self, data: OfferCreate, user_id: str | None) -> Offer:
        project = await self._project(data.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        await self.ensure_pack_texts(pack)
        cfg = await self.settings()
        if data.contact_id:
            contact_id, contact = data.contact_id, await self._contact(data.contact_id)
        else:
            contact = await self._client_contact(project)
            contact_id = contact.id if contact is not None else None
        customer, kind = await self._customer_snapshot(contact, pack)
        locale = data.locale or pack_mod.document_locale(pack, project.locale)
        today = date.today()
        days = cfg.validity_days or int(pack.get("validity_days") or 30)
        project_taxes = await self._project_taxes(project, pack, today, locale)
        payment_days = cfg.payment_days
        if payment_days is None and customer:
            payment_days = (
                int(contact.payment_terms_days) if contact and (contact.payment_terms_days or "").isdigit() else None
            )
        offer = Offer(
            project_id=project.id,
            boq_id=data.boq_id,
            group_id=uuid.uuid4(),
            number=await self.next_number(),
            revision="A",
            status="draft",
            contact_id=contact_id,
            customer_kind=kind,
            customer=customer,
            site_address=_normalise_address(project.address, project.country_code),
            pack_key=pack.get("key"),
            locale=locale,
            title=pack_mod.title_for(pack, locale),
            currency=(project.currency or pack.get("currency") or "").upper(),
            tax_mode="standard",
            **self._tax_columns(pack, project_taxes),
            issue_date=today,
            validity_days=days,
            valid_until=pricing.valid_until(today, days),
            payment_days=payment_days if payment_days is not None else FALLBACK_PAYMENT_DAYS,
            contact_person=await self._user_person(user_id),
            markup_presentation=cfg.markup_presentation or "spread",
            options=self._default_options(pack, kind),
            texts=await self._pick_texts(project.id, pack, locale),
            instalments=self._template_rows(
                cfg,
                self._project_schedule(cfg, project) or cfg.default_schedule,
                locale,
                currency=(project.currency or pack.get("currency") or "").upper(),
            ),
            created_by=user_id,
            metadata_={"project_taxes": project_taxes},
        )
        await self.repo.add(offer)
        await self._reprice(offer)
        return offer

    async def _project_taxes(
        self, project: Any, pack: dict[str, Any], on: date, locale: str | None
    ) -> list[dict[str, str]]:
        """The taxes an offer for this project starts with: at least one entry, 0% when nothing is known."""
        from app.modules.i18n_foundation.project_taxes import project_tax_components

        found = await project_tax_components(self.session, project, on=on, locale=locale)
        if not found:
            found = [{"code": "", "label": "", "rate": pricing.plain(pack_mod.standard_rate(pack, on) or Decimal(0))}]
        return found

    @staticmethod
    def _tax_columns(pack: dict[str, Any], components: list[dict[str, Any]]) -> dict[str, Any]:
        """The offer's tax columns for a list of taxes; one tax stays an ordinary single rate."""
        rows = taxes_mod.normalise(components)
        if taxes_mod.is_multi(rows):
            return {
                "tax_components": rows,
                "tax_rate": taxes_mod.rate_text(taxes_mod.combined_rate(rows)),
                "tax_label": taxes_mod.combined_label(rows)[:40],
            }
        only = rows[0] if rows else {"label": "", "rate": "0"}
        rate = pricing.dec(only["rate"])
        return {
            "tax_components": [],
            "tax_rate": pricing.plain(rate),
            "tax_label": only["label"] or pack_mod.tax_label(pack, rate),
        }

    @staticmethod
    def _taxes_of(offer: Offer) -> list[dict[str, str]]:
        """The offer's own taxes in the shape project taxes have, for comparing the two."""
        if taxes_mod.is_multi(offer.tax_components):
            return taxes_mod.normalise(offer.tax_components)
        return [{"code": "", "label": offer.tax_label or "", "rate": taxes_mod.rate_text(offer.tax_rate)}]

    @classmethod
    def _agreed_taxes(cls, offer: Offer) -> list[dict[str, str]] | None:
        """The taxes the awarded contract bills with, None when the offer charges none."""
        if offer.tax_mode != "standard":
            return None
        rows = cls._taxes_of(offer)
        return rows if any(pricing.dec(r["rate"]) for r in rows) else None

    async def _project_changes(self, offer: Offer) -> dict[str, Any]:
        """What moved in the project since this draft took it over. Issued offers have no such state."""
        if offer.status != "draft":
            return {}
        from app.modules.i18n_foundation.project_taxes import market_tax_components

        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        now = await self._project_taxes(project, pack, offer.issue_date, offer.locale)
        market = await market_tax_components(
            self.session, project.country_code, project.subdivision_code, on=offer.issue_date, locale=offer.locale
        )
        own = [t["rate"] for t in self._taxes_of(offer)]
        # A draft made before the project's taxes were recorded is compared with its own taxes.
        taken = (offer.metadata_ or {}).get("project_taxes")
        before = [t["rate"] for t in taxes_mod.normalise(taken)] if taken else own
        current = [t["rate"] for t in now]
        market_rates = [t["rate"] for t in market]
        boq_changed = False
        if offer.boq_id:
            boq_changed = (await self._gather_boq(offer.boq_id))["fingerprint"] != offer.boq_fingerprint
        return {
            "boq_changed": boq_changed,
            "tax_changed": offer.tax_mode == "standard" and before != current and own != current,
            "project_taxes": now,
            "market_taxes": market if market_rates not in (own, current) else [],
        }

    async def refresh(self, offer_id: uuid.UUID, data: RefreshRequest) -> Offer:
        """Take the current estimate and, when asked, the project's current taxes over into a draft."""
        offer = await self.lock_draft(offer_id)
        if data.taxes:
            project = await self._project(offer.project_id)
            pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
            now = await self._project_taxes(project, pack, offer.issue_date, offer.locale)
            if data.taxes == "apply":
                for key, value in self._tax_columns(pack, now).items():
                    setattr(offer, key, value)
            offer.metadata_ = {**(offer.metadata_ or {}), "project_taxes": now}
        if data.boq or data.taxes == "apply":
            await self._reprice(offer)
        await self.session.flush()
        return offer

    @staticmethod
    def _localised_name(row: dict[str, Any], locale: str | None) -> str:
        """An instalment's description in the document language, from its template's translations."""
        names = row.get("names") or {}
        lang = (locale or "en").split("-")[0].lower()
        return names.get(str(locale)) or names.get(lang) or names.get("en") or row.get("name") or ""

    @staticmethod
    def _project_schedule(cfg: OfferSettings, project: Any) -> str:
        """The project's own default payment schedule, empty once the company deleted it."""
        name = str((project.metadata_ or {}).get(PROJECT_SCHEDULE_KEY) or "")
        return name if any(t.get("name") == name for t in cfg.schedule_templates or []) else ""

    async def set_project_schedule(self, project_id: uuid.UUID, name: str) -> str:
        """Choose the payment schedule new offers of this project start with."""
        project, cfg = await self._project(project_id), await self.settings()
        if name and name not in {t.get("name") for t in cfg.schedule_templates or []}:
            raise HTTPException(
                status_code=422, detail=translate("errors.default_payment_schedule_unknown", locale=get_locale())
            )
        project.metadata_ = {**(project.metadata_ or {}), PROJECT_SCHEDULE_KEY: name}
        await self.session.flush()
        return name

    def _template_rows(
        self, cfg: OfferSettings, name: str, locale: str | None = None, *, currency: str = ""
    ) -> list[dict[str, Any]]:
        if not name:
            return []
        for tpl in cfg.schedule_templates or []:
            if tpl.get("name") == name and (tpl.get("currency") or currency) == currency:
                return [{**r, "name": self._localised_name(r, locale)} for r in tpl.get("rows") or []]
        return []

    async def get(self, offer_id: uuid.UUID) -> Offer:
        offer = await self.repo.get(offer_id)
        if offer is None:
            raise HTTPException(status_code=404, detail="Offer not found")
        if offer.status == "sent" and offer.valid_until and offer.valid_until < date.today():
            offer.status = "expired"
            await self.session.flush()
        await self._follow_contact(offer)
        return offer

    def _assert_editable(self, offer: Offer) -> None:
        if offer.status != "draft":
            raise _conflict(
                "offer_frozen",
                f"Offer {offer.number} {offer.revision} is {offer.status}. Create a revision to change it.",
            )

    async def lock_draft(self, offer_id: uuid.UUID) -> Offer:
        """The offer as it is now, held until commit. Refused once it is issued.

        A request may have read ``draft`` before another one issued the offer, or before a parallel save changed it.
        """
        offer = await self.get(offer_id)
        await self.session.refresh(offer, with_for_update=True)
        self._assert_editable(offer)
        return offer

    async def update(self, offer_id: uuid.UUID, data: OfferUpdate) -> Offer:
        offer = await self.lock_draft(offer_id)
        patch = data.model_dump(exclude_unset=True, mode="python")
        previous_locale, previous_presentation = offer.locale, offer.markup_presentation
        named_taxes = patch.pop("tax_components", None)
        if "contact_id" in patch:
            project = await self._project(offer.project_id)
            pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
            offer.contact_id = patch.pop("contact_id")
            offer.customer, kind = await self._customer_snapshot(await self._contact(offer.contact_id), pack)
            if "customer_kind" not in patch:
                offer.customer_kind = kind
        for key in ("options", "contact_person"):
            if key in patch and patch[key] is not None:
                merged = dict(getattr(offer, key) or {})
                merged.update(patch.pop(key))
                setattr(offer, key, merged)
        if "texts" in patch and patch["texts"] is not None:
            current = dict(offer.texts or {})
            for kind, entry in (data.texts or {}).items():
                if library.custom_id(kind) is not None:
                    await self._edit_custom_text(offer, current, kind, entry)
                    continue
                if kind not in pack_mod.TEXT_KINDS or entry is None:
                    raise HTTPException(
                        status_code=422, detail=translate("errors.offer_text_not_found", locale=get_locale())
                    )
                current[kind] = {
                    "source": entry.source,
                    "body": entry.body,
                    "block_id": str(entry.block_id) if entry.block_id else None,
                }
                if entry.source == "project" and entry.body:
                    await self._save_project_text(offer, kind, entry.body)
            offer.texts = current
            patch.pop("texts")
        if "instalments" in patch and patch["instalments"] is not None:
            offer.instalments = [i.model_dump(mode="json", exclude_none=True) for i in (data.instalments or [])]
            patch.pop("instalments")
        if "issue_date" in patch or "validity_days" in patch:
            issue = patch.get("issue_date") or offer.issue_date
            days = patch.get("validity_days") or offer.validity_days
            if "valid_until" not in patch and days:
                offer.valid_until = pricing.valid_until(issue, days)
        if "valid_until" in patch and patch["valid_until"] and "validity_days" not in patch:
            offer.validity_days = (patch["valid_until"] - (patch.get("issue_date") or offer.issue_date)).days
        for key, value in patch.items():
            if value is not None or key in ("valid_until",):
                setattr(offer, key, value)
        if named_taxes is not None or patch.get("tax_rate") is not None:
            project = await self._project(offer.project_id)
            pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
            rows = named_taxes if named_taxes is not None else [{"label": "", "rate": patch["tax_rate"]}]
            for key, value in self._tax_columns(pack, rows).items():
                setattr(offer, key, value)
        if offer.locale != previous_locale:
            await self._follow_language(offer, previous_locale, keep_title="title" in patch)
        # Another presentation rebuilds the lines from the estimate; the screen previews it first.
        await self._reprice(offer, keep_prices=offer.markup_presentation == previous_presentation)
        return offer

    async def _follow_language(self, offer: Offer, previous_locale: str, *, keep_title: bool) -> None:
        """Bring the default wording of the new document language. Text somebody wrote stays."""
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        if not keep_title and pack_mod.is_default_title(pack, offer.title, previous_locale):
            offer.title = pack_mod.title_for(pack, offer.locale)
        country = project.country_code or ""
        if taxes_mod.is_multi(offer.tax_components):
            offer.tax_components = taxes_mod.relabel(offer.tax_components, country, offer.locale)
            offer.tax_label = taxes_mod.combined_label(offer.tax_components)[:40]
        elif offer.tax_label:
            offer.tax_label = taxes_mod.relabel(self._taxes_of(offer), country, offer.locale)[0]["label"]
        # A description that still reads as the template wrote it follows the language; an edited one stays.
        offer.instalments = [
            {**r, "name": self._localised_name(r, offer.locale)}
            if r.get("names") and r.get("name") == self._localised_name(r, previous_locale)
            else r
            for r in offer.instalments or []
        ]
        picked = await self._pick_texts(offer.project_id, pack, offer.locale)
        texts = dict(offer.texts or {})
        project_kinds = {
            b.kind
            for b in await self.repo.text_blocks(project_id=offer.project_id, scope="project")
            if _tag(b.language) in _text_languages(offer.locale)
        }
        await self._swap_custom_texts(texts, picked, previous_locale)
        for kind, fresh in picked.items():
            if library.custom_id(kind) is not None:
                continue
            source = (texts.get(kind) or {}).get("source", "company")
            if source == "company" or (source == "project" and kind in project_kinds):
                texts[kind] = fresh
        offer.texts = texts

    async def reload_texts(self, offer_id: uuid.UUID) -> Offer:
        """Put the defaults of the document language back on every text and the title, edited ones included.

        A text saved for all offers of this project in this language is itself a default and is what comes back.
        """
        offer = await self.lock_draft(offer_id)
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        offer.title = pack_mod.title_for(pack, offer.locale)
        picked = await self._pick_texts(offer.project_id, pack, offer.locale)
        # An added block has no default to go back to: it returns to its library wording, or stays as written.
        added = {k: v for k, v in (offer.texts or {}).items() if library.custom_id(k) and k not in picked}
        offer.texts = {**picked, **added, **await self._library_custom(offer.project_id, added)}
        await self._reprice(offer, keep_prices=True)
        return offer

    async def reset_text(self, offer_id: uuid.UUID, kind: str) -> Offer:
        """Drop the project override for ``kind`` and put the company text back on this offer."""
        offer = await self.lock_draft(offer_id)
        if library.custom_id(kind) is not None:
            fresh = (await self._library_custom(offer.project_id, [kind])).get(kind)
            if fresh is None:
                raise HTTPException(
                    status_code=404, detail=translate("errors.offer_text_not_found", locale=get_locale())
                )
            offer.texts = {**(offer.texts or {}), kind: fresh}
            await self._reprice(offer, keep_prices=True)
            return offer
        if kind not in pack_mod.TEXT_KINDS:
            raise HTTPException(status_code=422, detail=translate("errors.offer_text_not_found", locale=get_locale()))
        for block in await self.repo.text_blocks(project_id=offer.project_id, kind=kind, scope="project"):
            if _tag(block.language) in _text_languages(offer.locale):
                await self.repo.delete_text_block(block)
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        picked = (await self._pick_texts(offer.project_id, pack, offer.locale))[kind]
        offer.texts = {**(offer.texts or {}), kind: picked}
        await self._reprice(offer, keep_prices=True)
        return offer

    # -- own text blocks and changes of the library -------------------------------------------

    async def _library_custom(self, project_id: uuid.UUID, keys: Iterable[str]) -> dict[str, dict[str, Any]]:
        """The library's present wording of custom blocks this project may use, by offer text key."""
        out: dict[str, dict[str, Any]] = {}
        for key in keys:
            block_id = library.custom_id(key)
            block = await self.repo.text_block(block_id) if block_id else None
            if block is None or block.kind != library.CUSTOM_KIND:
                continue
            if block.scope == "project" and block.project_id != project_id:
                continue
            out[key] = library.custom_entry(block, "project" if block.scope == "project" else "company")
        return out

    async def _edit_custom_text(self, offer: Offer, texts: dict[str, Any], key: str, entry: Any) -> None:
        """Add, edit or remove one own block of a draft. A block taken from the library is read from there."""
        if entry is None:
            texts.pop(key, None)
            return
        if key not in texts and sum(1 for k in texts if library.custom_id(k)) >= library.MAX_CUSTOM_BLOCKS:
            raise HTTPException(
                status_code=422,
                detail=translate("errors.offer_text_limit", locale=get_locale(), count=library.MAX_CUSTOM_BLOCKS),
            )
        if entry.source != "offer":
            fresh = (await self._library_custom(offer.project_id, [key])).get(key)
            if fresh is None:
                raise HTTPException(
                    status_code=404, detail=translate("errors.offer_text_not_found", locale=get_locale())
                )
            texts[key] = fresh
            return
        if not entry.title.strip():
            raise HTTPException(status_code=422, detail=translate("errors.offer_text_needs_title", locale=get_locale()))
        texts[key] = {
            "source": "offer",
            "body": entry.body,
            "block_id": (texts.get(key) or {}).get("block_id"),
            "title": entry.title.strip(),
            "position": entry.position,
        }

    async def _swap_custom_texts(self, texts: dict[str, Any], picked: dict[str, Any], previous_locale: str) -> None:
        """Exchange the library's default blocks for those of the new language; edited and added ones stay."""
        fresh = {k: v for k, v in picked.items() if library.custom_id(k)}
        if not fresh:
            return
        previous = (previous_locale or "en").split("-")[0].lower()
        for key in [k for k in texts if library.custom_id(k) and k not in fresh]:
            block = await self.repo.text_block(library.custom_id(key) or uuid.UUID(int=0))
            if texts[key].get("source") != "offer" and block is not None and block.is_default:
                texts.pop(key)
        for key, entry in fresh.items():
            block = await self.repo.text_block(library.custom_id(key) or uuid.UUID(int=0))
            # A block of the language the draft already had, and no longer carries, was removed by hand.
            if key not in texts and block is not None and block.language != previous:
                texts[key] = entry

    async def _library_now(self, offer: Offer) -> dict[str, dict[str, Any]]:
        """What the library holds today for every text this offer carries."""
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        picked = await self._pick_texts(offer.project_id, pack, offer.locale)
        custom = await self._library_custom(offer.project_id, [k for k in offer.texts or {} if library.custom_id(k)])
        return {**{k: v for k, v in picked.items() if not library.custom_id(k)}, **custom}

    async def text_changes(self, offer: Offer) -> dict[str, Any]:
        """Library texts that moved since this draft took them over. An issued offer has none by definition."""
        if offer.status != "draft":
            return {"changes": [], "kept": []}
        changes, kept = library.library_changes(offer.texts or {}, await self._library_now(offer))
        return {"changes": changes, "kept": kept}

    async def apply_text_changes(self, offer_id: uuid.UUID, wanted: dict[str, str]) -> Offer:
        """Take the named library texts over into a draft, exactly as they were shown."""
        offer = await self.lock_draft(offer_id)
        now = await self._library_now(offer)
        open_changes = {c["kind"]: c["digest"] for c in library.library_changes(offer.texts or {}, now)[0]}
        if any(open_changes.get(kind) != shown for kind, shown in wanted.items()):
            raise _conflict(
                "offer_text_changed_again", translate("errors.offer_text_changed_again", locale=get_locale())
            )
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        offer.texts = {**(offer.texts or {}), **{kind: now[kind] for kind in wanted}}
        offer.texts = self._resolve_texts(offer, project, pack)
        await self.session.flush()
        return offer

    async def _save_project_text(self, offer: Offer, kind: str, body: str) -> None:
        lang = _tag(offer.locale).split("-")[0]
        blocks = await self.repo.text_blocks(project_id=offer.project_id, kind=kind, scope="project")
        # The text this document reads is the one that changes: its regional one when there is one.
        existing = [b for tag in _text_languages(offer.locale) for b in blocks if _tag(b.language) == tag]
        if existing:
            existing[0].body = body
        else:
            await self.repo.add_text_block(
                OfferTextBlock(
                    scope="project", project_id=offer.project_id, kind=kind, language=lang, body=body, is_default=True
                )
            )

    async def preview_change(self, offer_id: uuid.UUID, data: ChangePreviewRequest) -> ChangePreview:
        """What applying a change would do to the totals.

        Taking over the estimate, the project's taxes or another markup presentation prices from the
        current estimate; a typed tax or another tax mode keeps the prices of the draft, as its save does.
        """
        offer = await self.get(offer_id)
        self._assert_editable(offer)
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        taxes: dict[str, Any] = {}
        if data.tax_components is not None:
            taxes = self._tax_columns(pack, [c.model_dump() for c in data.tax_components])
        elif data.taxes:
            taxes = self._tax_columns(pack, await self._project_taxes(project, pack, offer.issue_date, offer.locale))
        for key in ("tax_mode", "markup_presentation"):
            if getattr(data, key):
                taxes[key] = getattr(data, key)
        typed = data.tax_components is not None or data.tax_mode is not None
        keep = typed and data.taxes is None and data.markup_presentation is None and await self._boq_moved(offer)
        _, composed = await self._composed(offer, taxes, keep_prices=keep)
        return ChangePreview(current=offer.totals or {}, changed=composed["totals"])

    async def _boq_moved(self, offer: Offer) -> bool:
        """Whether the estimate changed after the draft took its prices."""
        return bool(offer.boq_id) and (await self._gather_boq(offer.boq_id))["fingerprint"] != offer.boq_fingerprint

    async def _composed(
        self, offer: Offer, changes: dict[str, Any] | None = None, *, keep_prices: bool = False
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """The offer priced with ``changes`` in place of its own columns.

        Prices come from the current estimate, which is returned too. With ``keep_prices`` they are the
        ones on the draft's lines, and no estimate is returned.
        """
        changes = changes or {}
        tax_mode = changes.get("tax_mode", offer.tax_mode)
        tax_rate = pricing.dec(changes.get("tax_rate", offer.tax_rate))
        tax_components = changes.get("tax_components", offer.tax_components) or []
        presentation = changes.get("markup_presentation", offer.markup_presentation)
        if keep_prices:
            rate = pricing.plain(tax_rate if tax_mode == "standard" else Decimal(0))
            lines = [{**ln, "tax_rate": rate} if ln.get("kind") == "item" else ln for ln in offer.lines or []]
            totals = pricing.totals(
                lines,
                currency=offer.currency,
                tax_mode=tax_mode,
                estimate_net=pricing.dec(offer.estimate_net),
                tax_components=tax_components,
            )
            schedule = pricing.schedule(
                offer.instalments or [],
                net=pricing.dec(totals["net"]),
                tax_total=pricing.dec(totals["tax_total"]),
                currency=offer.currency,
            )
            kept = {"lines": lines, "totals": totals, "schedule": schedule, "estimate_net": offer.estimate_net}
            return None, kept
        spread = presentation == "spread"
        boq = (
            await self._gather_boq(offer.boq_id, embed=spread)
            if offer.boq_id
            else {"items": [], "markups": [], "currencies": [], "fingerprint": "", "estimate_net": None}
        )
        composed = pricing.compose(
            boq["items"],
            currency=offer.currency,
            markups=boq["markups"],
            # Spread items already carry sale rates; a markup the estimator keeps out of the unit
            # rates prints as its own line instead of being spread a second time.
            presentation="lines" if spread else presentation,
            estimate_net=boq["estimate_net"],
            markup_section_label=self._markup_section_label(offer.locale),
            rounding_label=self._pdf_label(offer.locale, "offer_rounding", "Rounding"),
            tax_mode=tax_mode,
            tax_rate=tax_rate,
            tax_components=tax_components,
            instalments=offer.instalments or [],
        )
        return boq, composed

    async def _reprice(self, offer: Offer, *, keep_prices: bool = False) -> None:
        """Refresh every figure the record stores, from the BOQ.

        With ``keep_prices`` a draft whose estimate has since changed stays on its own prices and keeps
        reporting the change, so an unrelated edit never takes new prices over unseen.
        """
        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        keep = keep_prices and await self._boq_moved(offer)
        boq, composed = await self._composed(offer, keep_prices=keep)
        # The market data an offer is issued with is the one it was last priced under.
        offer.pack_key = pack.get("key")
        offer.instalments = pricing.follow_net(offer.instalments or [], composed["schedule"])
        offer.lines, offer.totals, offer.schedule = composed["lines"], composed["totals"], composed["schedule"]
        offer.estimate_net = composed["estimate_net"]
        if boq is not None:
            offer.boq_fingerprint = boq["fingerprint"]
            offer.metadata_ = {
                **(offer.metadata_ or {}),
                "currencies": boq["currencies"],
                "boq_name": boq.get("boq_name", ""),
            }
        offer.texts = self._resolve_texts(offer, project, pack)
        await self.session.flush()

    @staticmethod
    def _pdf_label(locale: str, key: str, default: str) -> str:
        from app.modules.boq.pdf_export import _get_pdf_labels

        return _get_pdf_labels(locale).get(key, default)

    @staticmethod
    def _markup_section_label(locale: str) -> str:
        from app.modules.boq.pdf_export import _get_pdf_labels

        return _get_pdf_labels(locale).get("offer_preliminaries", "Preliminaries")

    def _placeholder_values(self, offer: Offer, project: Any) -> dict[str, str]:
        loc, cur = offer.locale, offer.currency
        totals = offer.totals or {}
        deposit = sum(
            (pricing.dec(r.get("percent")) for r in offer.schedule or [] if r.get("kind") == "deposit"), Decimal(0)
        )
        site = one_line(offer.site_address or {})
        return {
            "offer_number": offer.number,
            "revision": offer.revision,
            "issue_date": pricing.format_date(offer.issue_date, loc),
            "valid_until": pricing.format_date(offer.valid_until, loc),
            "validity_days": str(offer.validity_days or ""),
            "payment_days": str(offer.payment_days if offer.payment_days is not None else ""),
            "customer_name": str((offer.customer or {}).get("name") or ""),
            "project_name": project.name if project is not None else "",
            "site_address": site,
            "net_total": pricing.format_money(totals.get("net", "0"), cur, loc, symbol=True),
            "gross_total": pricing.format_money(totals.get("gross", "0"), cur, loc, symbol=True),
            "currency": cur,
            "retention_percent": pricing.format_decimal(offer.retention_percent or "0", loc),
            "advance_percent": pricing.format_decimal(deposit.quantize(Decimal("0.01")), loc) if deposit else "",
        }

    def _resolve_texts(self, offer: Offer, project: Any, pack: dict[str, Any]) -> dict[str, Any]:
        values = self._placeholder_values(offer, project)
        out: dict[str, Any] = {}
        for kind in pack_mod.TEXT_KINDS:
            entry = dict((offer.texts or {}).get(kind) or {"source": "company", "body": "", "block_id": None})
            entry["resolved"] = pricing.resolve(str(entry.get("body") or ""), values)
            out[kind] = entry
        for key, entry in (offer.texts or {}).items():
            if library.custom_id(key) is not None:
                out[key] = {**entry, "resolved": pricing.resolve(str(entry.get("body") or ""), values)}
        return out

    # -- validation --------------------------------------------------------------------------

    def _dict(self, offer: Offer) -> dict[str, Any]:
        cols = (
            "id", "status", "number", "revision", "contact_id", "customer_kind", "customer", "site_address",
            "site_same_as_billing", "issue_date", "valid_until", "currency", "tax_mode", "tax_rate",
            "tax_components",
            "markup_presentation", "options", "lines", "totals", "texts", "schedule", "instalments",
            "licence_number", "retention_percent", "advance_security", "payment_days", "contract_id",
        )  # fmt: skip
        return {c: getattr(offer, c) for c in cols}

    async def _snapshot(self, offer: Offer) -> dict[str, Any]:
        from app.modules.offers import pdf as offer_pdf

        project = await self._project(offer.project_id)
        pack = pack_mod.pack_for(project.country_code, project.subdivision_code)
        changes = await self._project_changes(offer)
        boq_changed = bool(changes.get("boq_changed"))
        if offer.status in ("sent", "accepted") and offer.boq_id:
            boq_changed = (await self._gather_boq(offer.boq_id))["fingerprint"] != offer.boq_fingerprint
        currencies = set((offer.metadata_ or {}).get("currencies") or []) | (
            {offer.currency} if offer.currency else set()
        )
        taken = await self.repo.number_taken(offer.number, offer.group_id)
        window = pack_mod.address_window(pack)
        fit = offer_pdf.address_fit(
            address_lines(offer.customer or {}, home_country=project.country_code or ""), window
        )
        return {
            "offer": self._dict(offer),
            "pack": pack,
            "facts": {
                "number_taken": taken,
                "boq_changed": boq_changed,
                "tax_changed": bool(changes.get("tax_changed")),
                "project_taxes": changes.get("project_taxes") or [],
                "market_taxes": changes.get("market_taxes") or [],
                "currencies": sorted(currencies),
                "country": project.country_code or "",
                "address_fit": fit,
            },
        }

    async def validate(self, offer: Offer) -> ValidationOut:
        results = await validators.evaluate(await self._snapshot(offer), target_id=str(offer.id))
        findings = []
        for r in results:
            ref = r.element_ref or ""
            section = _SECTION_OF_RULE.get(r.rule_id) or (
                "schedule"
                if r.rule_id.startswith("payment_plan.") or "abschlag" in r.rule_id
                else ("texts" if ref.startswith("texts") else "items")
            )
            findings.append(
                FindingOut(
                    rule_id=r.rule_id,
                    severity=str(r.severity.value if hasattr(r.severity, "value") else r.severity).lower(),  # type: ignore[arg-type]
                    message=r.message,
                    element_ref=r.element_ref,
                    details=r.details or {},
                    section=section,  # type: ignore[arg-type]
                )
            )
        order = {"error": 0, "warning": 1, "info": 2}
        findings.sort(key=lambda f: order.get(f.severity, 3))
        errors = [f for f in findings if f.severity == "error"]
        return ValidationOut(
            findings=findings,
            errors=len(errors),
            warnings=sum(1 for f in findings if f.severity == "warning"),
            can_send=not errors,
            first_error=errors[0].message if errors else None,
        )

    # -- lifecycle ---------------------------------------------------------------------------

    async def send(self, offer_id: uuid.UUID) -> Offer:
        offer = await self.lock_draft(offer_id)
        if (await self._project_changes(offer)).get("boq_changed"):
            # Issuing takes the new prices over, and nobody has seen them on this offer yet.
            raise _conflict("offer_boq_changed", translate("offer.boq_changed", locale=get_locale()))
        await self._reprice(offer)
        report = await self.validate(offer)
        if not report.can_send:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "offer_has_errors",
                    "message": report.first_error,
                    "findings": [f.model_dump() for f in report.findings],
                },
            )
        offer.status = "sent"
        offer.sent_at = datetime.now(UTC)
        self._supersede(rev for rev in await self.repo.revisions(offer.group_id) if rev.id != offer.id)
        await self.session.flush()
        return offer

    @staticmethod
    def _supersede(revisions: Iterable[Offer]) -> list[str]:
        """Take undecided revisions out of play and return their ids; a decided one keeps its decision."""
        replaced = [rev for rev in revisions if rev.status in ("sent", "expired")]
        for rev in replaced:
            rev.status = "superseded"
        return [str(rev.id) for rev in replaced]

    @staticmethod
    def refuse_superseded(offer: Offer) -> None:
        if offer.status == "superseded":
            raise _conflict("offer_superseded", translate("errors.offer_superseded", locale=get_locale()))

    async def revise(self, offer_id: uuid.UUID, user_id: str | None) -> Offer:
        src = await self.get(offer_id)
        # Two clicks, or a click and an e-mail on its way, take turns.
        await self.session.refresh(src, with_for_update=True)
        if src.status == "draft":
            raise _conflict("offer_is_draft", "The offer is still a draft. Edit it directly.")
        revisions = await self.repo.revisions(src.group_id)
        if any(r.status == "draft" for r in revisions):
            raise _conflict("draft_exists", "A draft revision of this offer already exists.")
        letter = pricing.revision_letter(max(pricing.revision_index(r.revision) for r in revisions) + 1)
        today = date.today()
        new = Offer(
            project_id=src.project_id, boq_id=src.boq_id, group_id=src.group_id, number=src.number, revision=letter,
            status="draft", contact_id=src.contact_id, customer_kind=src.customer_kind, customer=dict(src.customer or {}),
            site_address=dict(src.site_address or {}), site_same_as_billing=src.site_same_as_billing, pack_key=src.pack_key,
            locale=src.locale, title=src.title, currency=src.currency, tax_mode=src.tax_mode, tax_rate=src.tax_rate,
            tax_label=src.tax_label, tax_components=list(src.tax_components or []), issue_date=today, validity_days=src.validity_days,
            valid_until=pricing.valid_until(today, src.validity_days) if src.validity_days else None,
            payment_days=src.payment_days, reference=src.reference, contact_person=dict(src.contact_person or {}),
            licence_number=src.licence_number, markup_presentation=src.markup_presentation, options=dict(src.options or {}),
            texts={k: {kk: vv for kk, vv in v.items() if kk != "resolved"} for k, v in (src.texts or {}).items()},
            instalments=list(src.instalments or []), retention_percent=src.retention_percent,
            advance_security=src.advance_security, created_by=user_id,
            metadata_={k: v for k, v in (src.metadata_ or {}).items() if k == "project_taxes"},
        )  # fmt: skip
        await self.repo.add(new)
        new.metadata_ = {**new.metadata_, SUPERSEDED_KEY: self._supersede(revisions)}
        await self._follow_contact(new)
        await self._reprice(new)
        return new

    async def discard(self, offer_id: uuid.UUID) -> Offer:
        """Delete a draft revision and put back the offer its creation replaced; returns the revision now current.

        Only a revision this draft recorded as replaced comes back, so one replaced earlier or decided stays as is.
        """
        draft = await self.get(offer_id)
        # Sending and discarding at the same moment must not both win.
        await self.session.refresh(draft, with_for_update=True)
        earlier = [r for r in await self.repo.revisions(draft.group_id) if r.id != draft.id]
        if draft.status != "draft" or not earlier:
            raise _conflict(
                "offer_not_a_draft_revision", translate("errors.offer_not_a_draft_revision", locale=get_locale())
            )
        earlier.sort(key=lambda r: pricing.revision_index(r.revision), reverse=True)
        recorded = set((draft.metadata_ or {}).get(SUPERSEDED_KEY) or [])
        back = next((r for r in earlier if str(r.id) in recorded and r.status == "superseded"), None)
        if back is not None:
            lapsed = back.valid_until is not None and back.valid_until < date.today()
            back.status = "expired" if lapsed else "sent"
        await self.session.delete(draft)
        await self.session.flush()
        return back or earlier[0]

    async def decline(self, offer_id: uuid.UUID) -> Offer:
        offer = await self.get(offer_id)
        self.refuse_superseded(offer)
        if offer.status not in ("sent", "expired"):
            raise _conflict("offer_not_sent", "Only a sent offer can be declined.")
        offer.status, offer.decided_at = "declined", datetime.now(UTC)
        await self.session.flush()
        return offer

    async def accept(
        self, offer_id: uuid.UUID, data: AcceptRequest, user_id: str | None
    ) -> tuple[Offer, uuid.UUID | None, int]:
        """Mark an offer accepted and, by default, award it to a client contract with its milestones."""
        offer = await self.get(offer_id)
        self.refuse_superseded(offer)
        if offer.status not in ("sent", "expired"):
            raise _conflict("offer_not_sent", "Only a sent offer can be accepted.")
        if data.create_contract and any(
            r.contract_id for r in await self.repo.revisions(offer.group_id) if r.id != offer.id
        ):
            raise _conflict(
                "contract_exists",
                "An earlier revision of this offer already awarded a contract. Change that contract instead.",
            )
        ticked = set(data.optional_ordinals)
        figures = pricing.accepted_figures(offer.lines or [], offer.instalments or [], ticked, currency=offer.currency,
                                           tax_mode=offer.tax_mode, tax_components=offer.tax_components or [])  # fmt: skip
        offer.accepted_options = sorted(ticked)
        offer.status = "accepted"
        offer.decided_at = (
            datetime.combine(data.accepted_on, datetime.min.time(), tzinfo=UTC)
            if data.accepted_on
            else datetime.now(UTC)
        )
        offer.metadata_ = {
            **(offer.metadata_ or {}),
            "accepted_totals": figures["totals"],
            "accepted_schedule": figures["schedule"],
        }
        contract_id, milestones = None, 0
        if data.create_contract:
            contract_id, milestones = await self._award(offer, figures, user_id, data.accepted_on or date.today())
            offer.contract_id = contract_id
        await self.session.flush()
        if offer.boq_id:
            from app.modules.boq.service import BOQService

            # An already locked bill stays as it is; the lock expires the session, hence the refresh.
            await BOQService(self.session).lock_boq(offer.boq_id, user_id, reason=f"Offer {offer.number} accepted")
            await self.session.refresh(offer)
            await self._record_baseline(offer, figures)
        return offer, contract_id, milestones

    async def _record_baseline(self, offer: Offer, figures: dict[str, Any]) -> None:
        """Pin the contract value and the BOQ quantity baseline the change orders are measured against."""
        from app.modules.boq.models import BOQ
        from app.modules.boq.quantity_baseline import baseline_entry

        boq = await self.session.get(BOQ, offer.boq_id)
        entry = baseline_entry(boq) if boq is not None else {}
        offer.metadata_ = {
            **(offer.metadata_ or {}),
            "baseline": {
                "net": figures["totals"]["net"],
                "gross": figures["totals"]["gross"],
                "currency": offer.currency,
                "at": (offer.decided_at or datetime.now(UTC)).isoformat(),
                "boq_id": str(offer.boq_id),
                "snapshot_id": str(entry.get("snapshot_id") or ""),
            },
        }
        await self.session.flush()
        await self._set_contract_budget(offer, pricing.dec(figures["totals"]["net"]))

    async def _set_contract_budget(self, offer: Offer, net: Decimal) -> None:
        """Make the accepted net the project's original budget, the figure change orders add to.

        Writes one ``contract`` budget row. Rows seeded from this offer's estimate that carry no
        commitment or actual cost are replaced by it, so the direct cost and the contract value are
        not counted twice. A project whose budget was entered by hand keeps it: the contract value
        is then on the offer baseline and the contract, never silently added on top.
        """
        from app.modules.finance.models import ProjectBudget

        rows = list(
            (await self.session.execute(select(ProjectBudget).where(ProjectBudget.project_id == offer.project_id)))
            .scalars()
            .all()
        )
        marker = f"from_boq:{offer.boq_id}"
        contract_row = next((r for r in rows if r.category == CONTRACT_BUDGET_CATEGORY and r.wbs_id is None), None)
        seeded = [
            r
            for r in rows
            if r.category == "estimate"
            and marker in (r.metadata_ or {})
            and not Decimal(str(r.committed or 0))
            and not Decimal(str(r.actual or 0))
        ]
        others = [r for r in rows if r is not contract_row and r not in seeded and not _is_change_order_row(r)]
        if others:
            logger.info("Offer %s: project budget entered by hand, contract value kept on the offer", offer.number)
            return
        for r in seeded:
            await self.session.delete(r)
        meta = {"origin": "offer", "offer_id": str(offer.id), "offer_number": offer.number}
        if contract_row is None:
            self.session.add(
                ProjectBudget(
                    project_id=offer.project_id,
                    wbs_id=None,
                    category=CONTRACT_BUDGET_CATEGORY,
                    currency_code=(offer.currency or "")[:3],
                    original_budget=net,
                    revised_budget=net,
                    metadata_=meta,
                )
            )
        else:
            contract_row.revised_budget = (
                Decimal(str(contract_row.revised_budget or 0)) - Decimal(str(contract_row.original_budget or 0)) + net
            )
            contract_row.original_budget = net
            contract_row.currency_code = (offer.currency or "")[:3]
            contract_row.metadata_ = meta
        await self.session.flush()

    async def _award(
        self, offer: Offer, figures: dict[str, Any], user_id: str | None, accepted_on: date
    ) -> tuple[uuid.UUID, int]:
        from app.modules.contracts.models import Contract, ContractLine, ContractMilestone, ContractSecurity
        from app.modules.contracts.service import BOQ_POSITION_META_KEY, ContractsService

        payload = pricing.contract_payload(
            {
                "id": offer.id, "contact_id": offer.contact_id, "net": figures["totals"]["net"], "currency": offer.currency,
                "retention_percent": offer.retention_percent, "payment_days": offer.payment_days, "number": offer.number,
                "revision": offer.revision, "instalments": figures["schedule"], "advance_security": offer.advance_security,
            }
        )  # fmt: skip
        project = await self._project(offer.project_id)
        code = f"CT-{offer.number}"
        taken = (await self.session.execute(select(Contract.id).where(Contract.code == code))).first()
        if taken:
            code = f"{code}-{offer.revision}"
        contract = Contract(
            code=code, title=f"{project.name} - {offer.number} {offer.revision}", contract_type="lump_sum",
            counterparty_type="client", counterparty_id=offer.contact_id, project_id=offer.project_id,
            total_value=Decimal(payload["total_value"]), currency=offer.currency[:3],
            retention_percent=Decimal(payload["retention_percent"] or "0"), status="draft", terms=payload["terms"],
            tax_components=self._agreed_taxes(offer), created_by=user_id,
        )  # fmt: skip
        self.session.add(contract)
        await self.session.flush()
        for idx, ln in enumerate(
            r for r in figures["lines"] if r.get("kind") != "section" and r.get("role") in pricing.COUNTED_ROLES
        ):
            line = ContractLine(
                contract_id=contract.id, code=str(ln.get("ordinal") or "")[:80], description=str(ln.get("description") or ""),
                scope_section=str(ln.get("section") or "")[:255] or None, line_type="fee" if ln.get("role") == "markup" else "work",
                unit=str(ln.get("unit") or "")[:20] or None, quantity=pricing.dec(ln.get("quantity")),
                unit_rate=pricing.dec(ln.get("unit_rate")), total_value=pricing.dec(ln.get("total")), order_index=idx,
            )  # fmt: skip
            line.metadata_ = {"offer_id": str(offer.id), "offer_role": ln.get("role")}
            if ln.get("position_id"):
                line.metadata_[BOQ_POSITION_META_KEY] = str(ln["position_id"])
            self.session.add(line)
        await self.session.flush()
        svc = ContractsService(self.session)
        for row, due in zip(payload["milestones"], [r.get("due") or {} for r in figures["schedule"]], strict=True):
            kind_due = due.get("type")
            trigger = {"activity": "completion", "acceptance": "approval"}.get(kind_due or "", "date")
            planned = row["planned_date"] or (accepted_on.isoformat() if kind_due == "signing" else None)
            ms = ContractMilestone(
                contract_id=contract.id, code=row["code"], name=row["name"], planned_date=planned, trigger=trigger,
                kind=row["kind"], value=Decimal(row["value"]) if row["value"] else None,
                percent_of_contract=Decimal(row["percent_of_contract"]) if row["percent_of_contract"] else None,
                lag_days=row["lag_days"], payment_terms_days=row["payment_terms_days"],
            )  # fmt: skip
            self.session.add(ms)
            await self.session.flush()
            if row["activity_id"]:
                try:
                    await svc.link_milestone_activity(ms.id, uuid.UUID(str(row["activity_id"])))
                except (HTTPException, ValueError):
                    logger.info("Offer %s: activity link skipped for instalment %s", offer.number, row["code"])
        if payload["advance_security"]:
            deposit = next((r for r in payload["milestones"] if r["kind"] == "deposit"), None)
            self.session.add(
                ContractSecurity(
                    contract_id=contract.id, security_type="advance_payment_bond", provider_name="", status="required",
                    amount=Decimal(deposit["value"]) if deposit and deposit["value"] else Decimal(0), currency=offer.currency[:3],
                    percent_of_contract=Decimal(deposit["percent_of_contract"]) if deposit and deposit["percent_of_contract"] else None,
                )
            )  # fmt: skip
        await self.session.flush()
        return contract.id, len(payload["milestones"])

    # -- positions ---------------------------------------------------------------------------

    async def set_position_role(
        self, position_id: uuid.UUID, role: str, alternative_of: str | None, by_others: bool | None
    ) -> dict[str, Any]:
        """Set how a BOQ position prints on an offer. Stored in the position's metadata."""
        from app.modules.boq.models import Position

        pos = await self.session.get(Position, position_id)
        if pos is None:
            raise HTTPException(status_code=404, detail="Position not found")
        meta = dict(pos.metadata_ or {})
        meta["offer_role"] = role
        if role == "alternative":
            meta["offer_alternative_of"] = alternative_of or ""
        else:
            meta.pop("offer_alternative_of", None)
        if by_others is not None:
            meta["offer_by_others"] = by_others
        pos.metadata_ = meta
        await self.session.flush()
        return {"id": str(pos.id), "role": role}

    # -- output ------------------------------------------------------------------------------

    async def _summary(self, offer: Offer) -> OfferSummary:
        return OfferSummary(
            id=offer.id, project_id=offer.project_id, boq_id=offer.boq_id, number=offer.number, revision=offer.revision,
            status=offer.status, customer_name=str((offer.customer or {}).get("name") or ""), currency=offer.currency,
            gross=str((offer.totals or {}).get("gross", "0")), valid_until=offer.valid_until, issue_date=offer.issue_date,
        )  # fmt: skip

    async def markup_preview(self, offer: Offer) -> dict[str, Any]:
        """What the client sees with markups folded into unit prices against markups as lines.

        Both pictures are priced from the current bill; the offer record is not touched.
        """
        if not offer.boq_id:
            return {"currency": offer.currency, "rows": [], "markups": [], "totals_match": True, "residual": None,
                    "net_folded": "0", "net_itemised": "0", "mode": offer.markup_presentation}  # fmt: skip
        built: dict[bool, dict[str, Any]] = {}
        for fold in (True, False):
            boq = await self._gather_boq(offer.boq_id, embed=fold)
            built[fold] = pricing.build_lines(
                boq["items"],
                currency=offer.currency,
                markups=boq["markups"],
                presentation="lines",
                rounding_label=self._pdf_label(offer.locale, "offer_rounding", "Rounding"),
                estimate_net=boq["estimate_net"],
            )
        out = pricing.markup_comparison(built[True]["lines"], built[False]["lines"], currency=offer.currency)
        out["currency"] = offer.currency
        out["mode"] = offer.markup_presentation
        return out

    async def response(self, offer: Offer) -> OfferResponse:
        stale = False
        if offer.status in ("sent", "accepted") and offer.boq_id:
            stale = (await self._gather_boq(offer.boq_id))["fingerprint"] != offer.boq_fingerprint
        out = OfferResponse.model_validate(offer)
        out.stale = stale
        for key, value in (await self._project_changes(offer)).items():
            setattr(out, key, value)
        out.editable = offer.status == "draft"
        out.discardable = out.editable and pricing.revision_index(offer.revision) > 0
        return out

    async def render(self, offer: Offer, *, user_id: object, include_images: bool = True) -> tuple[bytes, int]:
        """The PDF of the stored record. Drafts and previews carry the DRAFT watermark; a sent offer never does.

        Line pictures come from the ``image_document_id`` stored on the lines, never from the live BOQ.
        """
        from app.modules.boq import position_images
        from app.modules.offers import pdf as offer_pdf

        project = await self._project(offer.project_id)
        # An issued offer keeps the market wording it was sent with, whatever the packs say today.
        pack = (
            pack_mod.pack_for(project.country_code, project.subdivision_code)
            if offer.status == "draft"
            else pack_mod.pack_by_key(offer.pack_key)
        )
        data = self._dict(offer)
        data["lines"] = [client_line(ln) for ln in data["lines"] or []]
        data["section_scopes"] = (offer.metadata_ or {}).get("section_scopes") or {}
        data.update(
            {
                "title": offer.title, "locale": offer.locale, "reference": offer.reference,
                "contact_person": offer.contact_person, "project_name": project.name, "pack": pack,
                "home_country": project.country_code or "", "validity_days": offer.validity_days,
                "payment_days": offer.payment_days, "tax_label": offer.tax_label, "licence_number": offer.licence_number,
            }
        )  # fmt: skip
        basis = await self._exclusions(offer)
        blobs: dict[Any, Any] = {}
        if include_images:
            ids = set()
            for ln in offer.lines or []:
                try:
                    if ln.get("kind") != "section" and ln.get("image_document_id"):
                        ids.add(uuid.UUID(str(ln["image_document_id"])))
                except ValueError:
                    continue
            loaded = await position_images.load_blobs(self.session, ids, thumb=True, user_id=user_id)
            blobs = {str(k): v for k, v in loaded.items()}
        return offer_pdf.render_offer(data, exclusions=basis, draft=offer.status == "draft", image_blobs=blobs)

    async def _exclusions(self, offer: Offer) -> dict[str, list[str]]:
        """Exclusions and assumptions come from the estimate basis, never from a second list."""
        try:
            from app.modules.estimate_basis.models import EstimateBasis

            stmt = (
                select(EstimateBasis)
                .where(EstimateBasis.project_id == offer.project_id)
                .order_by(EstimateBasis.created_at.desc())
                .limit(1)
            )
            doc = (await self.session.execute(stmt)).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - the offer prints without the basis rather than not at all
            logger.debug("Estimate basis unavailable for offer %s", offer.number, exc_info=True)
            return {}
        if doc is None:
            return {}

        return {
            "inclusions": client_basis_texts(doc.inclusions),
            "exclusions": client_basis_texts(doc.exclusions),
            "assumptions": client_basis_texts(doc.assumptions),
        }
