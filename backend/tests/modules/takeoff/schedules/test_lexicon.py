# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Headers and captions in several languages."""

from __future__ import annotations

import pytest

from app.modules.takeoff.schedules.lexicon import match_kind, match_roles, norm


@pytest.mark.parametrize(
    ("header", "role"),
    [
        ("HARDWARE SET", "hardware_set"),
        ("Türbreite", "width"),
        ("TURBREITE", "width"),
        ("Breite (mm)", "width"),
        ("Höhe", "height"),
        ("Largeur", "width"),
        ("Hauteur", "height"),
        ("Ancho", "width"),
        ("Altura", "height"),
        ("Larghezza", "width"),
        ("Ширина, мм", "width"),
        ("Высота", "height"),
        ("Количество", "qty"),
        ("Anzahl", "qty"),
        ("Brandschutzklasse", "fire_rating"),
        ("Огнестойкость", "fire_rating"),
        ("Résistance au feu", "fire_rating"),
        ("Fläche m²", "area"),
        ("Bodenbelag", "floor_finish"),
        ("Revêtement de sol", "floor_finish"),
        ("Plafond", "ceiling_finish"),
        ("Rodapié", "base_finish"),
        ("W", "width"),
        ("H", "height"),
        ("No.", "mark"),
        ("Nr.", "mark"),
        ("Марка", "mark"),
        ("SILL HT", "sill"),
    ],
)
def test_header_roles(header: str, role: str) -> None:
    got = match_roles(header)
    assert got, header
    assert got[0][0] == role or role in [r for r, _ in got[:2]]


@pytest.mark.parametrize(
    ("caption", "kind"),
    [
        ("DOOR SCHEDULE", "door"),
        ("Window schedule - Level 1", "window"),
        ("TÜRLISTE", "door"),
        ("Liste des portes", "door"),
        ("Cuadro de puertas", "door"),
        ("Ведомость дверей", "door"),
        ("Fensterliste", "window"),
        ("ROOM FINISH SCHEDULE", "finish"),
        ("Cuadro de acabados", "finish"),
        ("Door Hardware Schedule", "hardware"),
        ("Beschlagliste", "hardware"),
        ("LEGEND", "legend"),
        ("KEYNOTES", "keynote"),
        ("Raumliste", "room"),
    ],
)
def test_caption_kind(caption: str, kind: str) -> None:
    got = match_kind(caption)
    assert got is not None and got[0] == kind


def test_no_kind_for_plain_text() -> None:
    assert match_kind("FIRST FLOOR PLAN") is None
    assert match_kind("") is None


def test_norm_folds_accents_and_case() -> None:
    assert norm("Türbreite (mm)") == "turbreite mm"
    assert norm("ÉPAISSEUR") == "epaisseur"
    assert norm("Ширина, мм") == "ширина мм"
