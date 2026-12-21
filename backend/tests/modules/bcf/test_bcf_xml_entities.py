"""Archive XML with a DTD must be refused, never expanded into topic fields."""

import io
import zipfile

from app.modules.bcf.bcf_xml import parse_bcfzip


def _zip_with_markup(markup: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("bcf.version", b'<?xml version="1.0"?><Version VersionId="3.0"/>')
        zf.writestr("0f1e2d3c-0000-4000-8000-000000000001/markup.bcf", markup)
    return buf.getvalue()


def test_internal_entity_is_not_expanded() -> None:
    markup = (
        b'<?xml version="1.0"?><!DOCTYPE Markup [<!ENTITY x "EXPANDED">]>'
        b'<Markup><Topic Guid="0f1e2d3c-0000-4000-8000-000000000001" TopicStatus="Open">'
        b"<Title>&x;</Title><CreationDate>2026-05-21T10:00:00Z</CreationDate>"
        b"<CreationAuthor>a@example.com</CreationAuthor></Topic></Markup>"
    )
    result = parse_bcfzip(_zip_with_markup(markup))
    assert all("EXPANDED" not in t.title for t in result.topics)
    assert result.topics == []
    assert result.issues
