# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Find and remove the sample CRM records the demo seed wrote.

The seeded tables carry no demo tag, so a row counts as sample only while every text the seed
composed is still exactly what it wrote. A row somebody renamed or rewrote is theirs and stays, and
so does a sample account that a person's deal, lead, activity, sub-account or contact link uses.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_log import ActivityLog, log_activity
from app.modules.crm.models import Account, AccountContact, CrmActivity, Lead, Opportunity
from app.modules.crm.seed import _ACTIVITY_SUBJECTS, _COUNTRIES, _INDUSTRIES, _OPP_SCOPES, _SIZE_ROLE

logger = logging.getLogger(__name__)

_NAME = re.compile(rf"^({'|'.join(_INDUSTRIES)}) ({'|'.join(_SIZE_ROLE.values())}) ({'|'.join(_COUNTRIES)})-(\d{{3}})$")
_LEAD_NAME = re.compile(r"^Lead Contact (\d{3})$")
_CHUNK = 500
_SAMPLES = "crm_sample_accounts"


def is_sample_account(account: Account) -> bool:
    """True when the account still reads exactly as the seed wrote it."""
    match = _NAME.match(account.name or "")
    if match is None:
        return False
    industry, _role, country, number = match.groups()
    return (
        account.website == f"https://example-{number}.test"
        and account.description == f"{industry.lower()} client account, {country}"
        and account.industry == industry
        and account.country == country
    )


def is_sample_lead(lead: Lead) -> bool:
    """True for a seeded lead nobody renamed, annotated or converted."""
    match = _LEAD_NAME.match(lead.contact_name or "")
    return (
        match is not None
        and lead.contact_email == f"lead{match.group(1)}@example.test"
        and not lead.qualification_notes
        and lead.converted_opportunity_id is None
    )


def is_sample_deal(deal: Opportunity, account: Account) -> bool:
    """True for a seeded deal on a sample account with no project, contact or notes added."""
    match = re.match(r"^(.+) \d{4}$", deal.title or "")
    if match is None:
        return False
    subject = match.group(1)
    return (
        subject in {f"{account.industry} {scope}" for scope in _OPP_SCOPES}
        and deal.description == f"{subject} for {account.name} ({account.country})."
        and deal.project_id is None
        and deal.primary_contact_id is None
        and not deal.notes
    )


def is_sample_activity(activity: CrmActivity, scopes: set[str]) -> bool:
    """True when subject and body are the seed's own wording about one of ``scopes``."""
    template = _ACTIVITY_SUBJECTS.get(activity.kind)
    prefix = f"{(activity.kind or '').capitalize()} logged against "
    body = activity.body or ""
    if template is None or not body.startswith(prefix) or not body.endswith("."):
        return False
    scope = body[len(prefix) : -1]
    return scope in scopes and activity.subject == template.format(scope=scope)


async def samples_were_removed(session: AsyncSession) -> bool:
    """Whether an administrator removed the samples, so a later start must not bring them back."""
    entry = select(ActivityLog.id).where(ActivityLog.entity_type == _SAMPLES, ActivityLog.action == "deleted").limit(1)
    return (await session.execute(entry)).scalar_one_or_none() is not None


async def _delete(session: AsyncSession, model: Any, ids: list[uuid.UUID]) -> None:
    for start in range(0, len(ids), _CHUNK):
        await session.execute(delete(model).where(model.id.in_(ids[start : start + _CHUNK])))


async def remove_sample_crm(session: AsyncSession, *, apply: bool = True) -> dict[str, int]:
    """Remove the sample accounts with their sample deals, leads and activities.

    Args:
        session: The caller's session; the caller commits.
        apply: ``False`` only counts.

    Returns:
        ``accounts`` removed (or removable) and ``kept``, the sample accounts real records use.
    """
    everything = list((await session.execute(select(Account))).scalars().all())
    accounts = {a.id: a for a in everything if is_sample_account(a)}
    if not accounts:
        return {"accounts": 0, "kept": 0}

    all_deals = list((await session.execute(select(Opportunity))).scalars().all())
    deals = {d.id: d for d in all_deals if d.account_id in accounts and is_sample_deal(d, accounts[d.account_id])}
    all_leads = list((await session.execute(select(Lead))).scalars().all())
    leads = {lead.id: lead for lead in all_leads if is_sample_lead(lead)}
    activities = list((await session.execute(select(CrmActivity))).scalars().all())

    scopes = {d.title for d in deals.values()} | {a.name for a in accounts.values()} | set(_OPP_SCOPES)
    sample_activities = {a.id for a in activities if is_sample_activity(a, scopes)}

    # Anything a person added pins the row it hangs on, and through it the account.
    for activity in activities:
        if activity.id not in sample_activities:
            deals.pop(activity.opportunity_id, None)
            leads.pop(activity.lead_id, None)
    for lead in all_leads:
        if lead.id not in leads:
            deals.pop(lead.converted_opportunity_id, None)

    in_use = {d.account_id for d in all_deals if d.id not in deals}
    in_use |= {lead.account_id for lead in all_leads if lead.id not in leads}
    in_use |= {a.account_id for a in activities if a.id not in sample_activities}
    in_use |= set((await session.execute(select(AccountContact.account_id))).scalars().all())
    in_use |= {a.id for a in accounts.values() if a.primary_contact_id is not None}
    # A person's sub-account keeps its sample parent, and that parent's own parent in turn.
    grew = True
    while grew:
        parents = {
            a.parent_account_id
            for a in everything
            if a.parent_account_id is not None and (a.id not in accounts or a.id in in_use)
        }
        grew = not parents <= in_use
        in_use |= parents

    gone = [aid for aid in accounts if aid not in in_use]
    result = {"accounts": len(gone), "kept": len(accounts) - len(gone)}
    if apply:
        await _delete(session, CrmActivity, list(sample_activities))
        await _delete(session, Lead, list(leads))
        await _delete(session, Opportunity, list(deals))
        await _delete(session, Account, gone)
        await log_activity(
            session,
            actor_id=None,
            entity_type=_SAMPLES,
            entity_id=None,
            action="deleted",
            module="crm",
            metadata=result,
        )
        await session.flush()
        session.expire_all()
        logger.info("Sample CRM data removed: %s", result)
    return result
