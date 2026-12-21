# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""RFC 9116 ``/.well-known/security.txt``: where to report a vulnerability in this software.

The contacts are the project's, not the operator's: a self-hosted install
serves the same file, because a flaw found on any install is a flaw in the code.
``Expires`` must be moved forward before it passes (RFC 9116 asks for under a year);
``tests/unit/test_security_txt.py`` fails once fewer than 30 days are left.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

_REPO = "https://github.com/datadrivenconstruction/OpenConstructionERP"

SECURITY_TXT = f"""\
Contact: {_REPO}/security/advisories/new
Contact: mailto:info@datadrivenconstruction.io
Expires: 2027-12-01T00:00:00.000Z
Preferred-Languages: en, de, ru
Policy: {_REPO}/blob/main/SECURITY.md
Acknowledgments: {_REPO}/security/advisories
"""

router = APIRouter(include_in_schema=False)


@router.get("/.well-known/security.txt", response_class=PlainTextResponse)
@router.get("/security.txt", response_class=PlainTextResponse)
async def security_txt() -> PlainTextResponse:
    return PlainTextResponse(SECURITY_TXT, media_type="text/plain; charset=utf-8")
