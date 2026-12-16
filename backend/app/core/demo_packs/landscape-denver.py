# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
from __future__ import annotations

from app.core.demo_projects import DemoTemplate

# ---------------------------------------------------------------------------
# Sample project per trade, landscape: a residential front and back yard in the
# United States. Imperial drawing (1/4 in = 1 ft), the driveway is 375 sf, so a
# new user can walk drawing -> takeoff -> bill -> bid on numbers they can check.
# Quantities are metric in storage and shown in sf, lf and cy for a US project.
# All names are invented.
# ---------------------------------------------------------------------------

TEMPLATE = DemoTemplate(
    demo_id="landscape-denver",
    project_name="Maple Court Yard Renovation (landscape sample)",
    project_description=(
        "Sample landscape project for a first walk through the whole path: replace a "
        "375 sf driveway and a walkway, add a flagstone patio, fence, lawn, planting beds, "
        "irrigation and path lighting on a residential lot in Denver, Colorado. Drawn at "
        "1/4 in = 1 ft, priced to division numbering with 2026 Denver rates."
    ),
    region="US",
    classification_standard="masterformat",
    currency="USD",
    locale="en-US",
    address={
        "street": "2210 Maple Court",
        "city": "Denver",
        "postcode": "CO 80206",
        "country": "United States",
        "lat": 39.7392,
        "lng": -104.9503,
    },
    validation_rule_sets=["masterformat", "boq_quality"],
    boq_name="Maple Court - Landscape Estimate",
    boq_description="Demolition, earthwork, hardscape, softscape, irrigation and lighting for a residential yard.",
    boq_metadata={
        "phase": "Bid estimate",
        "base_date": "2026-Q1",
        "price_level": "Denver, CO 2026",
        "trade": "landscape",
        "drawing_scale": "1/4 in = 1 ft",
    },
    sections=[
        (
            "02",
            "02 - Demolition, site assessment and existing structures",
            {"masterformat": "02"},
            [
                (
                    "02.010",
                    "Saw-cut and remove existing concrete driveway (Driveway demolition)",
                    "m2",
                    34.84,
                    45.21,
                    {"masterformat": "02 41 13"},
                ),
                (
                    "02.020",
                    "Remove existing flagstone walkway (Walkway demolition)",
                    "m2",
                    19.51,
                    33.37,
                    {"masterformat": "02 41 13"},
                ),
                (
                    "02.030",
                    "Remove lawn and top 4 in of soil (Sod stripping)",
                    "m2",
                    222.97,
                    5.92,
                    {"masterformat": "02 41 00"},
                ),
                (
                    "02.040",
                    "Remove existing wood fence (Fence removal)",
                    "m",
                    36.58,
                    19.69,
                    {"masterformat": "02 41 00"},
                ),
                (
                    "02.050",
                    "Haul-off and disposal of demolition debris (Debris disposal)",
                    "lsum",
                    1,
                    1850.0,
                    {"masterformat": "02 41 00"},
                ),
            ],
        ),
        (
            "31",
            "31 - Excavation, grading and earth support",
            {"masterformat": "31"},
            [
                (
                    "31.010",
                    "Excavate and grade for new hardscape (Excavation)",
                    "m3",
                    35.17,
                    49.7,
                    {"masterformat": "31 23 00"},
                ),
                (
                    "31.020",
                    "Import and compact 4 in aggregate base, drive and walk (Base rock)",
                    "m3",
                    16.06,
                    81.09,
                    {"masterformat": "31 23 23"},
                ),
                (
                    "31.030",
                    "Finish grade planting beds with amended soil (Soil amendment)",
                    "m3",
                    29.05,
                    71.94,
                    {"masterformat": "31 22 00"},
                ),
            ],
        ),
        (
            "32",
            "32 - Paving, landscaping and site amenities",
            {"masterformat": "32"},
            [
                (
                    "32.010",
                    "Concrete driveway, 5 in with fibre mesh and forms (Driveway)",
                    "m2",
                    34.84,
                    105.49,
                    {"masterformat": "32 13 13"},
                ),
                (
                    "32.020",
                    "Concrete walkway, 4 in broom finish (Walkway)",
                    "m2",
                    19.51,
                    92.57,
                    {"masterformat": "32 13 13"},
                ),
                (
                    "32.030",
                    "Flagstone patio on compacted base (Patio)",
                    "m2",
                    16.72,
                    236.81,
                    {"masterformat": "32 14 00"},
                ),
                (
                    "32.040",
                    "Cedar fence, 6 ft, with posts in concrete (Fence)",
                    "m",
                    36.58,
                    157.48,
                    {"masterformat": "32 31 00"},
                ),
                ("32.050", "Sod, bluegrass blend, installed (Lawn)", "m2", 167.23, 12.38, {"masterformat": "32 92 23"}),
                (
                    "32.060",
                    "Planting beds: shrubs, perennials and mulch (Planting)",
                    "m2",
                    55.74,
                    102.26,
                    {"masterformat": "32 93 00"},
                ),
                ("32.070", "Shade trees, 2 in caliper, staked (Trees)", "pcs", 8, 420.0, {"masterformat": "32 93 00"}),
                (
                    "32.080",
                    "Drip and spray irrigation with controller (Irrigation)",
                    "lsum",
                    1,
                    7900.0,
                    {"masterformat": "32 84 00"},
                ),
            ],
        ),
        (
            "26",
            "26 - Power distribution and lighting systems",
            {"masterformat": "26"},
            [
                (
                    "26.010",
                    "Low-voltage path light fixtures, installed (Path lights)",
                    "pcs",
                    14,
                    165.0,
                    {"masterformat": "26 56 00"},
                ),
                (
                    "26.020",
                    "Transformer, wiring and trenching (Lighting power)",
                    "lsum",
                    1,
                    2300.0,
                    {"masterformat": "26 56 00"},
                ),
            ],
        ),
    ],
    markups=[
        ("Overhead", 8.0, "overhead", "direct_cost"),
        ("Profit", 10.0, "profit", "direct_cost"),
        ("Contingency", 5.0, "contingency", "direct_cost"),
    ],
    total_months=3,
    tender_name="Hardscape and irrigation subcontract",
    tender_companies=[
        ("Brightfield Concrete", "bids@brightfield.example", 0.97),
        ("Sagewood Landscapes", "estimating@sagewood.example", 1.02),
        ("Highline Paving", "quotes@highline.example", 1.05),
    ],
    project_metadata={
        "trade": "landscape",
        "sample_project": True,
        "unit_system": "imperial",
        "drawing_scale": "1/4 in = 1 ft",
    },
)
