"""Catalogue CSV rows carry no currency column; the region decides it."""

import pytest

from app.modules.catalog.router import _catalog_resource_from_row


@pytest.mark.parametrize(("region", "expected"), [("USA_USD", "USD"), ("UK_GBP", "GBP"), ("DE_BERLIN", "EUR")])
def test_row_without_currency_takes_region_currency(region: str, expected: str) -> None:
    row = {"resource_code": "M-1", "name": "Cement", "price_avg": "10"}
    resource = _catalog_resource_from_row(row, region, "github_import")
    assert resource.currency == expected


def test_row_currency_wins_and_is_normalised() -> None:
    row = {"resource_code": "M-1", "currency": " chf ", "price_avg": "10"}
    assert _catalog_resource_from_row(row, "DE_BERLIN", "github_import").currency == "CHF"


def test_unknown_region_stays_blank() -> None:
    row = {"resource_code": "M-1", "price_avg": "10"}
    assert _catalog_resource_from_row(row, "XX_NOWHERE", "github_import").currency == ""
