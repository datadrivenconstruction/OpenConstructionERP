# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #957: company texts changed after a draft took them, and text blocks of the user's own."""

from __future__ import annotations

import io
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from pypdf import PdfReader

from app.modules.offers.lifecycle import offer_content_hash
from app.modules.offers.schemas import OfferUpdate, TextBlockIn
from app.modules.offers.text_library import custom_after, custom_key, digest, library_changes
from tests.modules.offers.test_draft_follows_its_client_and_a_revision_supersedes import (
    ADDRESS,
    _draft,
    _setup,
    db_session,  # noqa: F401
)


def test_worked_example_of_what_counts_as_a_change() -> None:
    """Four texts: one the same, one moved on, one moved on but edited here, one gone from the library."""
    own, gone = f"custom:{'a' * 32}", f"custom:{'b' * 32}"
    texts = {
        "intro": {"source": "company", "body": "Hello"},
        "closing": {"source": "company", "body": "Bye"},
        "warranty": {"source": "offer", "body": "Six years"},
        own: {"source": "company", "title": "Scaffold", "position": "conditions", "body": "Included"},
        gone: {"source": "company", "title": "Old", "position": "conditions", "body": "x"},
    }
    current = {
        "intro": {"source": "company", "body": "Hello"},
        "closing": {"source": "project", "body": "Goodbye"},
        "warranty": {"source": "company", "body": "Five years"},
        own: {"source": "company", "title": "Scaffold", "position": "warranty", "body": "Included"},
    }
    changes, kept = library_changes(texts, current)
    assert [(c["kind"], c["old_body"], c["new_body"], c["new_source"]) for c in changes] == [
        ("closing", "Bye", "Goodbye", "project"),
        (own, "Included", "Included", "company"),
    ]
    assert changes[0]["digest"] == digest(current["closing"])
    assert [k["kind"] for k in kept] == ["warranty"]


async def _block(service, kind: str, body: str, *, name: str = "T", block_id=None, language="de", **kw):
    data = TextBlockIn(kind=kind, name=name, body=body, language=language, is_default=kw.pop("is_default", True), **kw)
    return await service.save_text_block(data, block_id)


async def test_a_changed_company_text_is_shown_and_taken_over_one_by_one(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    intro = await _block(service, "intro", "Hallo {customer_name}")
    closing = await _block(service, "closing", "Bis bald")
    warranty = await _block(service, "warranty", "Vier Jahre")
    offer = await _draft(service, project, boq)
    assert (await service.text_changes(offer))["changes"] == []

    await service.update(offer.id, OfferUpdate(texts={"warranty": {"source": "offer", "body": "Zwei Jahre"}}))
    totals = dict(offer.totals)
    await _block(service, "intro", "Guten Tag {customer_name}", block_id=intro.id)
    await _block(service, "closing", "Mit Gruss", block_id=closing.id)
    await _block(service, "warranty", "Sechs Jahre", block_id=warranty.id)

    found = await service.text_changes(offer)
    by_kind = {c["kind"]: c for c in found["changes"]}
    assert set(by_kind) == {"intro", "closing"}
    assert (by_kind["intro"]["old_body"], by_kind["intro"]["new_body"]) == (
        "Hallo {customer_name}",
        "Guten Tag {customer_name}",
    )
    assert [k["kind"] for k in found["kept"]] == ["warranty"]
    with pytest.raises(HTTPException) as edited:
        await service.apply_text_changes(offer.id, {"warranty": "0" * 24})
    assert edited.value.status_code == 409

    await service.apply_text_changes(offer.id, {"intro": by_kind["intro"]["digest"]})
    draft = await service.get(offer.id)
    assert draft.texts["intro"]["resolved"] == "Guten Tag Muster GmbH"
    assert draft.texts["closing"]["body"] == "Bis bald"
    assert draft.texts["warranty"]["body"] == "Zwei Jahre"
    assert [c["kind"] for c in (await service.text_changes(draft))["changes"]] == ["closing"]
    assert draft.totals == totals


async def test_only_the_wording_that_was_shown_is_taken_over(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    intro = await _block(service, "intro", "Eins")
    offer = await _draft(service, project, boq)
    await _block(service, "intro", "Zwei", block_id=intro.id)
    shown = (await service.text_changes(offer))["changes"][0]["digest"]
    await _block(service, "intro", "Drei", block_id=intro.id)
    with pytest.raises(HTTPException) as refused:
        await service.apply_text_changes(offer.id, {"intro": shown})
    assert (refused.value.status_code, refused.value.detail["error"]) == (409, "offer_text_changed_again")
    assert (await service.get(offer.id)).texts["intro"]["body"] == "Eins"


async def test_an_issued_offer_never_follows_the_library(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    intro = await _block(service, "intro", "Eins")
    offer = await _draft(service, project, boq)
    await service.send(offer.id)
    new = await _block(service, "intro", "Zwei", block_id=intro.id)
    assert await service.text_changes(offer) == {"changes": [], "kept": []}
    with pytest.raises(HTTPException) as refused:
        await service.apply_text_changes(offer.id, {"intro": digest({"body": new.body})})
    assert refused.value.status_code == 409
    assert (await service.get(offer.id)).texts["intro"]["body"] == "Eins"


async def test_own_blocks_join_new_offers_and_can_be_edited_added_and_removed(db_session) -> None:  # noqa: F811
    service, user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    scaffold = await _block(service, "custom", "Enthalten", name="Geruest", position="payment_terms")
    crane = await _block(service, "custom", "Bauseits", name="Kran", is_default=False)
    offer = await _draft(service, project, boq)
    key, spare = custom_key(scaffold.id), custom_key(crane.id)
    assert offer.texts[key]["title"] == "Geruest"
    assert spare not in offer.texts

    # Taken from the library, the wording is read there, whatever the request says.
    await service.update(offer.id, OfferUpdate(texts={spare: {"source": "company", "title": "x", "body": "forged"}}))
    assert (await service.get(offer.id)).texts[spare]["body"] == "Bauseits"

    blank = f"custom:{uuid.uuid4().hex}"
    await service.update(
        offer.id,
        OfferUpdate(
            texts={
                blank: {"title": "Zufahrt", "body": "Frei fuer {customer_name}", "position": "intro"},
                key: {"title": "Geruest", "body": "Extra", "position": "warranty"},
                spare: None,
            }
        ),
    )
    draft = await service.get(offer.id)
    assert spare not in draft.texts
    assert custom_after(draft.texts, "intro") == [("Zufahrt", "Frei fuer Muster GmbH")]
    assert custom_after(draft.texts, "warranty") == [("Geruest", "Extra")]
    await service.reset_text(offer.id, key)
    assert custom_after((await service.get(offer.id)).texts, "payment_terms") == [("Geruest", "Enthalten")]

    pdf, _pages = await service.render(await service.get(offer.id), user_id=str(user.id))
    printed = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Zufahrt" in printed
    assert "Frei fuer Muster GmbH" in printed


@pytest.mark.parametrize("texts", [{"nonsense": {"body": "x"}}, {"intro": None}, {f"custom:{'a' * 32}": {"body": "x"}}])
async def test_an_unknown_kind_or_a_block_without_a_title_is_refused(db_session, texts) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact")
    offer = await _draft(service, project, boq)
    with pytest.raises(HTTPException) as refused:
        await service.update(offer.id, OfferUpdate(texts=texts))
    assert refused.value.status_code == 422
    with pytest.raises(ValidationError):
        TextBlockIn(kind="custom", name=" ", body="x")


async def test_another_projects_block_cannot_be_read_through_an_offer(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact")
    _s, _u, other, _b, _c = await _setup(db_session, "contact")
    secret = await _block(service, "custom", "intern", name="X", scope="project", project_id=other.id)
    offer = await _draft(service, project, boq)
    with pytest.raises(HTTPException) as refused:
        await service.update(offer.id, OfferUpdate(texts={custom_key(secret.id): {"source": "project"}}))
    assert refused.value.status_code == 404


async def test_switching_the_language_exchanges_the_default_blocks(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact")
    german = await _block(service, "custom", "Enthalten", name="Geruest")
    english = await _block(service, "custom", "Included", name="Scaffold", language="en")
    offer = await _draft(service, project, boq)
    blank = f"custom:{uuid.uuid4().hex}"
    await service.update(offer.id, OfferUpdate(texts={blank: {"title": "Own", "body": "x"}}))
    await service.update(offer.id, OfferUpdate(locale="en"))
    texts = (await service.get(offer.id)).texts
    assert custom_key(german.id) not in texts
    assert custom_key(english.id) in texts
    assert blank in texts


async def test_reloading_the_defaults_keeps_added_blocks(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact")
    default = await _block(service, "custom", "Enthalten", name="Geruest")
    crane = await _block(service, "custom", "Bauseits", name="Kran", is_default=False)
    offer = await _draft(service, project, boq)
    blank = f"custom:{uuid.uuid4().hex}"
    edited = {"title": "Edited", "body": "x"}
    await service.update(
        offer.id, OfferUpdate(texts={blank: edited, custom_key(crane.id): edited, custom_key(default.id): edited})
    )
    texts = (await service.reload_texts(offer.id)).texts
    assert {k: texts[k]["body"] for k in texts if k.startswith("custom:")} == {
        custom_key(default.id): "Enthalten",
        custom_key(crane.id): "Bauseits",
        blank: "x",
    }


async def test_the_signed_content_covers_the_place_of_an_own_block(db_session) -> None:  # noqa: F811
    service, _user, project, boq, _contact = await _setup(db_session, "contact")
    offer = await _draft(service, project, boq)
    hashes = [offer_content_hash(offer)]
    key = f"custom:{uuid.uuid4().hex}"
    for position in ("intro", "closing"):
        await service.update(offer.id, OfferUpdate(texts={key: {"title": "Own", "body": "x", "position": position}}))
        hashes.append(offer_content_hash(await service.get(offer.id)))
    assert len(set(hashes)) == 3
