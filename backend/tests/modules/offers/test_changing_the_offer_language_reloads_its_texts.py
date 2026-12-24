"""Switching a draft offer to another document language brings that language's default texts."""

from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.modules.offers import pack as pack_mod
from app.modules.offers.models import Offer, OfferTextBlock
from app.modules.offers.schemas import OfferUpdate
from app.modules.offers.service import OfferService
from tests.modules.doc_templates.test_doc_templates_api import _user, db_session  # noqa: F401
from tests.modules.doc_templates.test_doc_templates_offer import _project


def _block(kind: str, language: str, body: str, **kw) -> OfferTextBlock:
    kw.setdefault("scope", "company")
    return OfferTextBlock(kind=kind, language=language, body=body, is_default=True, **kw)


def _text(source: str, body: str) -> dict:
    return {"source": source, "body": body, "block_id": None}


async def _offer(session, project, **kw) -> Offer:
    offer = Offer(
        project_id=project.id,
        group_id=uuid.uuid4(),
        number=f"T-{uuid.uuid4().hex[:6]}",
        locale="en",
        currency="EUR",
        issue_date=date(2026, 12, 1),
        validity_days=30,
        **kw,
    )
    session.add(offer)
    await session.commit()
    return offer


@pytest.mark.asyncio
async def test_untouched_texts_follow_the_language_and_edited_ones_stay(db_session) -> None:
    user = await _user(db_session)
    project = await _project(db_session, user.id)
    project.country_code = "FR"
    db_session.add_all([_block("intro", "fr", "Bonjour"), _block("closing", "fr", "Cordialement")])
    pack = pack_mod.pack_for("FR")
    offer = await _offer(
        db_session,
        project,
        title=pack_mod.title_for(pack, "en"),
        texts={"intro": _text("company", "Hello"), "closing": _text("offer", "My own ending")},
    )

    updated = await OfferService(db_session).update(offer.id, OfferUpdate(locale="fr"))

    assert updated.texts["intro"]["body"] == "Bonjour"
    assert updated.texts["closing"]["body"] == "My own ending"
    assert updated.title == pack_mod.title_for(pack, "fr")


@pytest.mark.asyncio
async def test_a_title_the_user_wrote_is_kept(db_session) -> None:
    user = await _user(db_session)
    project = await _project(db_session, user.id)
    offer = await _offer(db_session, project, title="Roof repair proposal", texts={})

    updated = await OfferService(db_session).update(offer.id, OfferUpdate(locale="fr"))

    assert updated.title == "Roof repair proposal"


@pytest.mark.asyncio
async def test_company_wording_in_the_language_beats_an_english_project_text(db_session) -> None:
    user = await _user(db_session)
    project = await _project(db_session, user.id)
    db_session.add_all(
        [
            _block("intro", "en", "Project hello", scope="project", project_id=project.id),
            _block("intro", "fr", "Bonjour"),
        ]
    )
    await db_session.commit()

    texts = await OfferService(db_session)._pick_texts(project.id, pack_mod.pack_for("FR"), "fr")

    assert texts["intro"]["body"] == "Bonjour"


@pytest.mark.parametrize("language", ["fr", "de", "es", "ru", "zh"])
def test_a_market_without_a_pack_titles_the_offer_in_the_document_language(language: str) -> None:
    assert pack_mod.title_for(pack_mod.pack_for("CA"), language) != "Offer"
