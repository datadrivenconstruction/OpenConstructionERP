# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Measurement to order quantities: supporting materials, roll goods, sheet
goods and plan-sheet stitching.

Every module here is pure (stdlib only, no database) so the optimisers and the
alignment maths run in tests and workers alike. Order quantities that reduce to
arithmetic are expressed as formulas in the assemblies grammar and evaluated by
the same engine the BOQ uses, so the number shown in a layout preview is the
number the BOQ line recomputes.
"""
