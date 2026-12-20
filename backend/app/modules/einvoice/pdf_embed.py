# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Factur-X / ZUGFeRD hybrid PDF builder.

A hybrid e-invoice is a human-readable PDF that carries the machine-readable
EN 16931 CII XML embedded inside it as an associated file, with the Factur-X
XMP metadata that lets a receiver find and trust the XML. ZUGFeRD 2.4 (Germany)
and Factur-X 1.08 (France) are the same thing under two names, and the hybrid
concept is used internationally.

This module renders the readable page with reportlab (already a dependency)
and embeds the CII with pypdf (already a dependency), setting the associated
-file relationship (/AF + /AFRelationship) and the Factur-X XMP that a hybrid
invoice needs. The embedded CII is the legally operative content and is fully
EN 16931 valid (see ``cii.py``).

PDF/A-3b: the page uses embedded font subsets, the catalog carries an sRGB
OutputIntent, the trailer has file identifiers and the XMP declares the
Factur-X extension schema, so the file passes the veraPDF PDF/A-3b profile
(checked with the Mustang validator, see docs/compliance). Text in a CJK face
comes from a non-embeddable CID font and keeps the file a valid hybrid invoice
but not PDF/A-3b for that document.
"""

from __future__ import annotations

import io
from decimal import Decimal

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
    create_string_object,
)
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from app.core import pdf_fonts as _pdf_fonts
from app.core.pdf_fonts import pdf_font_for_text, pdf_markup, pdf_shaping_for_text, pdf_style_for_text
from app.core.validation.address import format_address_lines
from app.modules.einvoice.bank import is_bic, is_iban
from app.modules.einvoice.cii import EInvoice, Party, SupportingDocument, build_cii_xml
from app.modules.einvoice.pdf_translations import (
    DEFAULT_PDF_LOCALE,
    fmt_date,
    fmt_money,
    fmt_number,
    fmt_price,
    normalize_pdf_locale,
    tr,
)
from app.modules.einvoice.profiles import get_profile
from app.modules.einvoice.ubl import is_credit_note

# Factur-X / ZUGFeRD attachment filename (2.1 uses factur-x.xml for both).
_ATTACHMENT_NAME = "factur-x.xml"
# ZUGFeRD 2.3 names the attachment of its XRECHNUNG profile differently.
_XRECHNUNG_ATTACHMENT_NAME = "xrechnung.xml"


def _attachment_name(profile_name: str) -> str:
    return _XRECHNUNG_ATTACHMENT_NAME if profile_name == "xrechnung" else _ATTACHMENT_NAME


# Conformance level written into the XMP per profile.
_CONFORMANCE = {
    "en16931": "EN 16931",
    "zugferd": "EN 16931",
    "facturx": "EN 16931",
    "xrechnung": "XRECHNUNG",
}


def party_address_lines(p: Party) -> list[str]:
    """The address block of one party, as the readable page should print it.

    The page carried the post code and the city and nothing else, so BT-35 and
    BT-50 reached the receiver's software inside the embedded CII and never
    reached the person reading the page. A hybrid invoice is one document in two
    representations, and the two stated different addresses for the same party
    on every invoice this product has issued, in every country.

    A field the party does not answer produces no line, which is what keeps the
    invoices that carry no street byte-identical to the pages they were before.

    The order is the country's own. The page used to write the post code before
    the city for everyone, which is right for the DACH countries and the rest of
    continental Europe and wrong for every party the ``peppol_aunz`` and
    ``peppol_sg`` profiles exist to serve. BT-40 / BT-55 already names the
    country on both parties, so the page had the answer and was not asking.

    ``state`` is not passed because :class:`Party` has no field to carry it:
    BT-39 / BT-54 CountrySubentity is absent from the model, so a US or
    Australian party prints "Boston 02108" where it should print
    "Boston, MA 02108". The shape is right and one part is missing, which is a
    question about the party model rather than about this renderer.

    Args:
        p: the seller or buyer trade party.

    Returns:
        The address lines, top to bottom, with nothing empty in them.
    """
    lines, _jurisdiction = format_address_lines(
        {"street": p.line1, "postcode": p.postcode, "city": p.city},
        p.country_code,
    )
    return lines


def _readable_pdf(inv: EInvoice, locale: str = DEFAULT_PDF_LOCALE) -> bytes:
    """Render the compact one-page invoice PDF (reportlab) in ``locale``.

    Only the page is localised - labels, date shape, decimal separators and
    thousands grouping. The embedded CII is standard-prescribed and never
    changes with the reader's language.
    """
    # PDF/A-3 forbids unembedded fonts, so the page is set in the bundled
    # faces (embedded as subsets), never in the base-14 Helvetica.
    _pdf_fonts.register_pdf_fonts()
    # Face selection keeps its Helvetica-based ladder (which decides when a
    # string needs another script's face); the canvas then draws the embedded
    # equivalent of whichever base-14 face was chosen.
    _F_REG, _F_BOLD = "Helvetica", "Helvetica-Bold"
    embedded = {_F_REG: _pdf_fonts.BODY_FONT, _F_BOLD: _pdf_fonts.BOLD_FONT}
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, initialFontName=embedded[_F_REG])
    _set_font = c.setFont
    c.setFont = lambda name, size, *a, **k: _set_font(embedded.get(name, name), size, *a, **k)  # type: ignore[method-assign]
    width, height = A4
    left = 20 * mm
    top = height - 25 * mm

    def put(x: float, y: float, text: str, *, base: str, size: int, align_right: bool = False) -> None:
        """Draw one string, using Paragraph for complex-script shaping.

        The page is set in Helvetica and stays set in Helvetica. When a string
        needs a different face - a Chinese company name, a squared-metre unit -
        or complex-script shaping (Thai tone marks, Devanagari reordering), the
        text is drawn through a Paragraph so reportlab's shaper can act on it.
        canvas.drawString bypasses shaping entirely (reportlab drops the
        argument without rlbidi), so the Paragraph path is the only route that
        renders Thai and Devanagari correctly.

        The test is which face can draw the characters, not which script they
        belong to, so an invoice that was already all-Latin takes the early
        return on every string and emits exactly the operators it emitted
        before any of this existed. That matters more than it looks: reportlab
        writes a Tf operator for every setFont call without checking whether
        the font actually changed, so selecting a face per string
        unconditionally would move the bytes of every invoice we have ever
        issued, and the two faces do not share a width table.
        """
        face = pdf_font_for_text(text, base=base)
        if face == base and not pdf_shaping_for_text(text, base=base):
            c.setFont(base, size)
            draw = c.drawRightString if align_right else c.drawString
            draw(x, y, text)
            return
        # Paragraph path: needed when the base face cannot draw the text or
        # when the text needs complex-script shaping (Thai, Devanagari).
        style = ParagraphStyle("_put", fontName=base, fontSize=size, leading=size)  # Paragraph faces map below
        styled = pdf_style_for_text(style, text)
        p = Paragraph(pdf_markup(text, style), styled)
        pw, ph = p.wrapOn(c, 9999, size * 2)
        if align_right:
            p.drawOn(c, x - pw, y - ph + size * 0.22)
        else:
            p.drawOn(c, x, y - ph + size * 0.22)
        c.setFont(base, size)

    def fit(text: str, *, base: str, size: int, budget: float, cap: int | None = None) -> str:
        """Clip a string to the narrower of its character cap and its width.

        The character cap is applied first, so this can only ever shorten what
        the page drew before and never lengthen it. A Latin string that fits
        its column comes back untouched, byte for byte; one that already
        overran is now cut at the column edge instead of running across the
        columns to its right.

        The width is measured in the face that will actually draw the string,
        which is the whole point: the two faces do not share a width table, and
        a Han character is close to a full em where a Latin one is about half.
        Measuring in Helvetica would under-count a Chinese name by nearly half
        and clip it in the wrong place.

        No ellipsis is appended. Adding one would move the bytes of any Latin
        invoice whose description is cut at the character cap but still fits
        its column, and that is exactly the case that has to stay identical.

        Args:
            text: the string as it would be drawn.
            base: the face the page is currently set in.
            size: point size the string is drawn at.
            budget: horizontal space to the next fixed offset, in points.
            cap: existing character cap, applied before the width test.

        Returns:
            ``text`` unchanged, or the longest leading run of it that fits.
        """
        clipped = text[:cap] if cap is not None else text
        face = pdf_font_for_text(clipped, base=base)
        if pdfmetrics.stringWidth(clipped, embedded.get(face, face), size) <= budget:
            return clipped
        # Narrow from the right; the face can change as characters leave, so
        # it is re-asked rather than assumed to stay what it started as.
        while clipped:
            clipped = clipped[:-1]
            face = pdf_font_for_text(clipped, base=base)
            if pdfmetrics.stringWidth(clipped, embedded.get(face, face), size) <= budget:
                break
        return clipped

    def line(y: float, text: str, *, size: int = 9, bold: bool = False) -> None:
        base = _F_BOLD if bold else _F_REG
        c.setFont(base, size)
        put(left, y, text, base=base, size=size)

    def right(y: float, text: str, *, size: int = 9, bold: bool = False) -> None:
        base = _F_BOLD if bold else _F_REG
        c.setFont(base, size)
        put(width - 20 * mm, y, text, base=base, size=size, align_right=True)

    # BT-3 decides the heading: a credit note printed as INVOICE reads as a demand for payment.
    title_key = "doc_title_credit_note" if is_credit_note(inv.type_code) else "doc_title"
    line(top, tr(locale, title_key), size=16, bold=True)
    right(top, f"{inv.invoice_number}", size=12, bold=True)
    y = top - 8 * mm
    right(y, tr(locale, "date", value=fmt_date(inv.issue_date, locale)))
    if inv.due_date:
        right(y - 5 * mm, tr(locale, "due", value=fmt_date(inv.due_date, locale)))

    # Parties
    y = top - 20 * mm
    line(y, tr(locale, "from"), bold=True)
    # The seller block runs to the bill-to column at left + 90mm, the buyer
    # block from there to the right margin, and the description column to the
    # quantity figure at left + 95mm. Those are the three strings a party can
    # make arbitrarily long, so each is clipped at the offset that follows it.
    seller_budget = 90 * mm
    sy = y - 5 * mm
    line(sy, fit(inv.seller.name, base=_F_REG, size=9, budget=seller_budget))
    for text in party_address_lines(inv.seller):
        sy -= 5 * mm
        line(sy, fit(text, base=_F_REG, size=9, budget=seller_budget))
    if inv.seller.vat_id:
        sy -= 5 * mm
        line(sy, tr(locale, "vat_id", value=inv.seller.vat_id))

    c.setFont(_F_BOLD, 9)
    put(left + 90 * mm, y, tr(locale, "bill_to"), base=_F_BOLD, size=9)
    c.setFont(_F_REG, 9)
    buyer_budget = (width - 20 * mm) - (left + 90 * mm)
    by = y - 5 * mm
    put(
        left + 90 * mm,
        by,
        fit(inv.buyer.name, base=_F_REG, size=9, budget=buyer_budget),
        base=_F_REG,
        size=9,
    )
    for text in party_address_lines(inv.buyer):
        by -= 5 * mm
        put(
            left + 90 * mm,
            by,
            fit(text, base=_F_REG, size=9, budget=buyer_budget),
            base=_F_REG,
            size=9,
        )
    if inv.buyer_reference:
        by -= 5 * mm
        put(left + 90 * mm, by, tr(locale, "ref", value=inv.buyer_reference), base=_F_REG, size=9)

    # Line table header. The party blocks used to be three lines each and the
    # header sat at a fixed offset below them; an address is as many lines as
    # its country writes, so the header takes whichever is lower, its old place
    # or one line under the deeper of the two blocks. A party that answers what
    # it answered before puts the header back exactly where it was.
    ty = min(y - 30 * mm, min(sy, by) - 5 * mm)
    footer_y = 20 * mm

    def new_page() -> None:
        """Close the page under the footer and start the next one at the top."""
        c.setFont(_F_REG, 7)
        c.setFillColor(colors.grey)
        put(left, footer_y, tr(locale, "footer"), base=_F_REG, size=7)
        c.showPage()

    def table_header(ty: float) -> None:
        c.setFont(_F_BOLD, 8)
        put(left, ty, tr(locale, "th_description"), base=_F_BOLD, size=8)
        put(left + 95 * mm, ty, tr(locale, "th_qty"), base=_F_BOLD, size=8, align_right=True)
        put(left + 100 * mm, ty, tr(locale, "th_unit"), base=_F_BOLD, size=8)
        put(left + 140 * mm, ty, tr(locale, "th_unit_price"), base=_F_BOLD, size=8, align_right=True)
        put(
            width - 20 * mm,
            ty,
            tr(locale, "th_net", currency=inv.currency),
            base=_F_BOLD,
            size=8,
            align_right=True,
        )
        c.setLineWidth(0.4)
        c.line(left, ty - 2 * mm, width - 20 * mm, ty - 2 * mm)
        c.setFont(_F_REG, 8)

    table_header(ty)
    ry = ty - 7 * mm
    for ln in inv.lines:
        # Every line the XML carries is printed: a page that stopped early
        # stated a net total its own rows did not add up to.
        if ry < 30 * mm:
            new_page()
            table_header(top)
            ry = top - 7 * mm
        put(
            left,
            ry,
            fit(ln.name or "-", base=_F_REG, size=8, budget=95 * mm, cap=60),
            base=_F_REG,
            size=8,
        )
        put(left + 95 * mm, ry, fmt_number(ln.quantity, locale), base=_F_REG, size=8, align_right=True)
        put(left + 100 * mm, ry, (ln.unit or "")[:8], base=_F_REG, size=8)
        put(
            left + 140 * mm,
            ry,
            fmt_price(ln.net_unit_price, inv.currency, locale),
            base=_F_REG,
            size=8,
            align_right=True,
        )
        put(
            width - 20 * mm,
            ry,
            fmt_money(ln.line_net_amount, inv.currency, locale),
            base=_F_REG,
            size=8,
            align_right=True,
        )
        ry -= 5 * mm

    # Totals, kept whole on one page and clear of the footer.
    # BG-23 is spelled out when the VAT total alone hides it: several groups,
    # or a group that charges no VAT and must say why (BT-120).
    reasons = list(dict.fromkeys(g.exemption_reason for g in inv.tax_subtotals if g.exemption_reason))
    groups = inv.tax_subtotals if len(inv.tax_subtotals) > 1 or reasons else []
    total_rows = (5 if inv.prepaid_amount else 4) + len(groups)
    needed = (
        7 * mm
        + total_rows * 5 * mm
        + (len(reasons) * 5 * mm + 4 * mm if reasons else 0)
        + (19 * mm if inv.payee_iban else 0)
    )
    if ry - needed < footer_y + 5 * mm:
        new_page()
        ry = top
    c.setLineWidth(0.4)
    c.line(left + 100 * mm, ry - 1 * mm, width - 20 * mm, ry - 1 * mm)
    ry -= 6 * mm

    def total_row(label: str, amount: Decimal, *, bold: bool = False) -> None:
        nonlocal ry
        base = _F_BOLD if bold else _F_REG
        c.setFont(base, 9)
        put(left + 140 * mm, ry, label, base=base, size=9, align_right=True)
        amount_text = f"{fmt_money(amount, inv.currency, locale)} {inv.currency}"
        put(width - 20 * mm, ry, amount_text, base=base, size=9, align_right=True)
        ry -= 5 * mm

    total_row(tr(locale, "net_total"), inv.tax_basis_total)
    for grp in groups:
        label = tr(
            locale,
            "vat_group",
            category=grp.category,
            rate=fmt_number(grp.rate, locale),
            basis=f"{fmt_money(grp.basis, inv.currency, locale)} {inv.currency}",
        )
        total_row(label, grp.tax_amount)
    total_row(tr(locale, "vat_total"), inv.tax_total)
    total_row(tr(locale, "grand_total"), inv.grand_total, bold=True)
    if inv.prepaid_amount:
        total_row(tr(locale, "retention_prepaid"), inv.prepaid_amount)
    total_row(tr(locale, "amount_due"), inv.due_payable, bold=True)

    if reasons:
        ry -= 4 * mm
        c.setFont(_F_REG, 8)
        for reason in reasons:
            text = tr(locale, "vat_exemption", value=reason)
            put(left, ry, fit(text, base=_F_REG, size=8, budget=(width - 20 * mm) - left), base=_F_REG, size=8)
            ry -= 5 * mm

    # Where to pay. The embedded XML carries BT-84 for the buyer's software;
    # a person reading the page needs to see the same account.
    if inv.payee_iban:
        ry -= 4 * mm
        c.setFont(_F_BOLD, 8)
        put(left, ry, tr(locale, "payment"), base=_F_BOLD, size=8)
        c.setFont(_F_REG, 8)
        ry -= 5 * mm
        # Label what the value actually is. A seller outside the IBAN area
        # stores a domestic account identifier in the same business term, and
        # calling it an IBAN on the page tells the person paying to look for a
        # field their bank will not offer them.
        account_key = "iban" if is_iban(inv.payee_iban) else "account_number"
        put(left, ry, tr(locale, account_key, value=inv.payee_iban), base=_F_REG, size=8)
        if inv.payee_bic:
            provider_key = "bic" if is_bic(inv.payee_bic) else "bank_code"
            put(left + 70 * mm, ry, tr(locale, provider_key, value=inv.payee_bic), base=_F_REG, size=8)
        if inv.payee_account_name:
            ry -= 5 * mm
            # The fourth party-controlled string, and the widest budget on the
            # page: this row is alone, so it runs from the left margin to the
            # right one. The label is ours and stays whole, only the name the
            # payee supplied is clipped.
            holder_budget = (width - 20 * mm) - left
            put(
                left,
                ry,
                fit(
                    tr(locale, "account_holder", value=inv.payee_account_name),
                    base=_F_REG,
                    size=8,
                    budget=holder_budget,
                ),
                base=_F_REG,
                size=8,
            )

    new_page()
    c.save()
    return buf.getvalue()


def _xmp(profile_name: str) -> bytes:
    """Factur-X XMP metadata packet (identifies the embedded CII).

    PDF/A-3 only admits XMP properties from a declared schema, so the Factur-X
    namespace comes with its pdfaExtension definition.
    """
    conformance = _CONFORMANCE.get(profile_name, "EN 16931")
    props = "".join(
        f"""
        <rdf:li rdf:parseType="Resource">
         <pdfaProperty:name>{name}</pdfaProperty:name>
         <pdfaProperty:valueType>Text</pdfaProperty:valueType>
         <pdfaProperty:category>external</pdfaProperty:category>
         <pdfaProperty:description>{desc}</pdfaProperty:description>
        </rdf:li>"""
        for name, desc in (
            ("DocumentFileName", "Name of the embedded XML invoice file"),
            ("DocumentType", "INVOICE"),
            ("Version", "The actual version of the Factur-X XML schema"),
            ("ConformanceLevel", "The conformance level of the embedded Factur-X data"),
        )
    )
    return (
        f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">
   <pdfaid:part>3</pdfaid:part>
   <pdfaid:conformance>B</pdfaid:conformance>
  </rdf:Description>
  <rdf:Description rdf:about=""
      xmlns:pdfaExtension="http://www.aiim.org/pdfa/ns/extension/"
      xmlns:pdfaSchema="http://www.aiim.org/pdfa/ns/schema#"
      xmlns:pdfaProperty="http://www.aiim.org/pdfa/ns/property#">
   <pdfaExtension:schemas>
    <rdf:Bag>
     <rdf:li rdf:parseType="Resource">
      <pdfaSchema:schema>Factur-X PDFA Extension Schema</pdfaSchema:schema>
      <pdfaSchema:namespaceURI>urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#</pdfaSchema:namespaceURI>
      <pdfaSchema:prefix>fx</pdfaSchema:prefix>
      <pdfaSchema:property>
       <rdf:Seq>{props}
       </rdf:Seq>
      </pdfaSchema:property>
     </rdf:li>
    </rdf:Bag>
   </pdfaExtension:schemas>
  </rdf:Description>
  <rdf:Description rdf:about=""
      xmlns:fx="urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#">
   <fx:DocumentType>INVOICE</fx:DocumentType>
   <fx:DocumentFileName>{_attachment_name(profile_name)}</fx:DocumentFileName>
   <fx:Version>1.0</fx:Version>
   <fx:ConformanceLevel>{conformance}</fx:ConformanceLevel>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
    ).encode()


def _srgb_profile() -> bytes:
    """An sRGB ICC profile generated by the colour engine, so no profile file is bundled."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _add_file(writer: PdfWriter, name: str, data: bytes, subtype: str, relationship: str, desc: str):
    """Add one embedded file + filespec; returns the filespec reference."""
    ef = DecodedStreamObject()
    ef.set_data(data)
    ef[NameObject("/Type")] = NameObject("/EmbeddedFile")
    ef[NameObject("/Subtype")] = NameObject(subtype)
    ef_ref = writer._add_object(ef)

    filespec = DictionaryObject()
    filespec[NameObject("/Type")] = NameObject("/Filespec")
    filespec[NameObject("/F")] = create_string_object(name)
    filespec[NameObject("/UF")] = create_string_object(name)
    filespec[NameObject("/AFRelationship")] = NameObject(relationship)
    filespec[NameObject("/Desc")] = create_string_object(desc)
    ef_dict = DictionaryObject()
    ef_dict[NameObject("/F")] = ef_ref
    ef_dict[NameObject("/UF")] = ef_ref
    filespec[NameObject("/EF")] = ef_dict
    return writer._add_object(filespec)


def _pdf_mime_name(mime: str | None) -> str:
    """A MIME type as a PDF name object (pypdf escapes the slash on write)."""
    return "/" + (mime or "application/octet-stream")


def _embed_cii(
    pdf_bytes: bytes, xml_bytes: bytes, profile_name: str, supplements: list[SupportingDocument] | None = None
) -> bytes:
    """Embed the CII XML as a Factur-X associated file and add the XMP.

    ``supplements`` (BG-24 documents with content, e.g. a GAEB X31) are
    embedded beside it with /AFRelationship /Supplement, the relationship
    Factur-X reserves for additional files that support the invoice.
    """
    name = _attachment_name(profile_name)
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    writer.append(reader)

    # /Alternative, not /Data: Factur-X 1.08 and ZUGFeRD 2.4 both require it,
    # because the XML is another rendering of the same invoice rather than a
    # supplement to it. A receiver that selects associated files by
    # relationship finds nothing under /Data, and the failure is silent: the
    # attachment is still present, still named correctly, and still parses.
    files = [(name, _add_file(writer, name, xml_bytes, "/text/xml", "/Alternative", "Factur-X/ZUGFeRD invoice"))]
    for doc in supplements or []:
        if not doc.content:
            continue
        fname = doc.filename or doc.id
        if fname == name:
            continue
        ref = _add_file(
            writer, fname, doc.content, _pdf_mime_name(doc.mime_code), "/Supplement", doc.description or fname
        )
        files.append((fname, ref))

    # Catalog: /Names /EmbeddedFiles (keys sorted, as a name tree requires) and /AF.
    root = writer._root_object
    names_arr = ArrayObject()
    for fname, ref in sorted(files, key=lambda item: item[0].encode("utf-8")):
        names_arr.extend([create_string_object(fname), ref])
    ef_tree = DictionaryObject()
    ef_tree[NameObject("/Names")] = names_arr
    names_dict = DictionaryObject()
    names_dict[NameObject("/EmbeddedFiles")] = ef_tree
    root[NameObject("/Names")] = names_dict
    root[NameObject("/AF")] = ArrayObject([ref for _, ref in files])

    # XMP metadata stream on the catalog.
    meta = StreamObject()
    meta.set_data(_xmp(profile_name))
    meta[NameObject("/Type")] = NameObject("/Metadata")
    meta[NameObject("/Subtype")] = NameObject("/XML")
    root[NameObject("/Metadata")] = writer._add_object(meta)

    # PDF/A: device colours need an OutputIntent that names the output profile.
    icc = StreamObject()
    icc.set_data(_srgb_profile())
    icc[NameObject("/N")] = NumberObject(3)
    intent = DictionaryObject()
    intent[NameObject("/Type")] = NameObject("/OutputIntent")
    intent[NameObject("/S")] = NameObject("/GTS_PDFA1")
    intent[NameObject("/OutputConditionIdentifier")] = create_string_object("sRGB IEC61966-2.1")
    intent[NameObject("/Info")] = create_string_object("sRGB IEC61966-2.1")
    intent[NameObject("/DestOutputProfile")] = writer._add_object(icc)
    root[NameObject("/OutputIntents")] = ArrayObject([writer._add_object(intent)])

    # PDF/A: the trailer must carry file identifiers.
    writer.generate_file_identifiers()

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def build_facturx_pdf(inv: EInvoice, *, strict: bool = True, locale: str = DEFAULT_PDF_LOCALE) -> bytes:
    """Build a Factur-X / ZUGFeRD hybrid PDF for a CII-profile invoice.

    Args:
        inv: the fully populated invoice.
        strict: refuse to render an invoice that fails validation.
        locale: language of the readable page (``"en"`` or ``"de"``); the
            embedded CII XML is locale-independent by design.
    """
    profile = get_profile(inv.profile)
    if profile is None or profile.syntax != "cii":
        from app.modules.einvoice.cii import EInvoiceError

        raise EInvoiceError(f"hybrid PDF needs a CII profile (zugferd/facturx/xrechnung/en16931), got {inv.profile!r}")
    xml_bytes = build_cii_xml(inv, strict=strict)
    pdf_bytes = _readable_pdf(inv, normalize_pdf_locale(locale))
    return _embed_cii(pdf_bytes, xml_bytes, inv.profile, inv.supporting_documents)
