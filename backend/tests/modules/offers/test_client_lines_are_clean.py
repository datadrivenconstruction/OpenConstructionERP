"""What the customer reads on an offer line: no internal code, units as people write them."""

from app.modules.offers.service import client_description, client_unit


def test_a_trailing_assembly_code_is_dropped() -> None:
    assert client_description("Concrete pavers on sand bed [QA-PAV-SF]") == "Concrete pavers on sand bed"
    assert client_description("Wall [type A] finish") == "Wall [type A] finish"


def test_a_stored_unit_token_prints_as_people_write_it() -> None:
    assert client_unit("ft2") == "sq ft"
    assert client_unit("m2") == "m2"
