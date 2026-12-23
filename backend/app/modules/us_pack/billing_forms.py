# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""US billing forms: the G702/G703 payment application.

Registered with the core hook :mod:`app.modules.contracts.pay_application_forms`
on import. The figures come from the neutral payment-application builder; this
pack only decides who may use the form and draws it. It supplies no lien-waiver
forms or wording: the user uploads their own.

The G702/G703 layout is also the usual progress-billing form in Canada and
Australia, so the project gate admits US, CA and AU as it always has.
"""

from __future__ import annotations

from typing import Any

from app.modules.contracts.pay_application_forms import (
    PayApplicationForm,
    register_form,
)
from app.modules.us_pack.aia_wording import SUPPORTED_LOCALES

#: ISO 3166-1 alpha-2 codes whose projects may use the G702/G703 form.
AIA_COUNTRY_CODES: frozenset[str] = frozenset({"US", "CA", "AU"})

#: URL segment the form has always been served under; kept for existing clients.
AIA_FORM_SLUG = "aia-application"

#: Full-name aliases (project.address["country"] stores display names like
#: "United States"). Lower-cased keys; lookup lower-cases the input.
_AIA_COUNTRY_ALIASES: dict[str, str] = {
    "us": "US",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "united states": "US",
    "united states of america": "US",
    "ca": "CA",
    "can": "CA",
    "canada": "CA",
    "au": "AU",
    "aus": "AU",
    "australia": "AU",
}


def normalise_country(value: str | None) -> str | None:
    """Map a country code or display name to its ISO alpha-2 code.

    Accepts an alpha-2 code (``"US"``), a three-letter code (``"USA"``) or a
    display name (``"United States"``). Returns the alpha-2 code, or ``None``
    when the input is empty or unrecognised.
    """
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    upper = raw.upper()
    if len(upper) == 2 and upper.isalpha():
        return upper
    return _AIA_COUNTRY_ALIASES.get(raw.lower())


def _project_country(country_code: str | None, address: Any) -> str | None:
    resolved = normalise_country(country_code)
    if resolved is None and isinstance(address, dict):
        resolved = normalise_country(address.get("country"))
    return resolved


def is_aia_eligible(country_code: str | None, address: Any = None) -> bool:
    """Return True when a project may use G702/G703.

    The project's ``country_code`` column is checked first; when it is empty
    or not a clean alpha-2 the fallback is ``address["country"]`` (a display
    name). Eligible only when the resolved country is US, CA or AU.
    """
    return _project_country(country_code, address) in AIA_COUNTRY_CODES


def _render_pdf(payload: dict[str, Any], locale: str = "en") -> bytes:
    from app.modules.us_pack.aia_pdf import render_aia_application_pdf  # noqa: PLC0415 - reportlab is heavy

    return render_aia_application_pdf(payload, locale)


def _render_xlsx(payload: dict[str, Any], locale: str = "en") -> bytes:
    from app.modules.us_pack.aia_xlsx import render_aia_application_xlsx  # noqa: PLC0415 - openpyxl is heavy

    return render_aia_application_xlsx(payload, locale)


def register() -> None:
    """Register the G702/G703 form with core."""
    register_form(
        PayApplicationForm(
            slug=AIA_FORM_SLUG,
            module="oe_us_pack",
            title="Application and Certificate for Payment (G702/G703)",
            markets=tuple(sorted(AIA_COUNTRY_CODES)),
            is_eligible=is_aia_eligible,
            render_pdf=_render_pdf,
            filename_prefix="AIA_G702",
            language="en",
            render_xlsx=_render_xlsx,
            languages=SUPPORTED_LOCALES,
        )
    )


register()
