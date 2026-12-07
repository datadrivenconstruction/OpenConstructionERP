# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet graph, schedule tables and tag matching for drawing sets.

Reads what a drawing set already says about itself: the title block of each
sheet, the references between sheets, and the tables (door, window, finish,
room and hardware schedules, legends, keynotes) with the box of every cell so a
value can always be shown on the sheet it came from. Everything here is a
proposal for a person to confirm; nothing writes to a bill of quantities.

The pure layers (``geometry``, ``grid``, ``dims``, ``lexicon``, ``classify``,
``sheets``, ``tags``, ``hardware``, ``proposals``) work on plain word and
segment records, so a scan read by OCR plugs in through ``Page`` exactly like a
vector page does. ``reader`` is the only file that touches a PDF library.
"""
