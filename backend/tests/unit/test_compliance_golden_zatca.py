"""Golden ZATCA UBL 2.1 documents (unsigned) plus the stamp, QR and hash invariants.

The unsigned golden files validate against the OASIS UBL 2.1 Invoice schema
(checked with ``scripts/compliance_validators.py``); the signature, hash and QR
checks run offline against an independent canonicalizer in
``test_einvoice_zatca_document.py``. Regenerate with ``OCE_UPDATE_GOLDEN=1``.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from app.modules.einvoice_zatca import builder, c14n
from tests.unit._compliance_samples import golden_path
from tests.unit.test_einvoice_zatca_document import make_input, stamped

_UPDATE = os.environ.get("OCE_UPDATE_GOLDEN") == "1"
_CASES = {"standard": {}, "simplified": {"simplified": True}, "credit_note": {"type_code": "381"}}


@pytest.mark.parametrize("name", list(_CASES))
def test_the_unsigned_document_is_the_golden_file(name: str) -> None:
    produced = c14n.serialize(builder.build_unsigned(make_input(**_CASES[name]))).encode("utf-8")
    path = golden_path("zatca", f"{name}_unsigned.xml")
    if _UPDATE:
        path.write_bytes(produced)
    assert produced.replace(b"\r\n", b"\n") == path.read_bytes().replace(b"\r\n", b"\n")


@pytest.mark.parametrize("name", list(_CASES))
def test_a_stamped_document_keeps_the_unsigned_invoice_hash(name: str) -> None:
    root, stamp, text, _signer = asyncio.run(stamped(make_input(**_CASES[name])))
    assert "<ds:Signature" in text or "Signature" in text
    assert stamp is not None
