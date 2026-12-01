# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchor events.

Published (after commit, ``source_module="oe_issue_anchors"``):

* ``issues.anchor.created`` - a record was pinned (new issue at a place, from a
  markup or a model selection, or an existing record pinned for the first time).
* ``issues.anchor.updated`` - a pin moved (re-pinned, or its markup moved or was
  deleted and the link dropped).
* ``issues.anchor.removed`` - a record was unpinned.

Payload: ``kind, record_id, project_id, document_id, page, file_version_id,
bim_model_id, element_count, markup_id, origin, user_id``.

No subscriptions: carry-over of pins to a newer revision is computed when a
sheet is read, so ``cde.revision.published`` needs no handler here.
"""

from app.modules.issue_anchors.service import EVENT_CREATED, EVENT_REMOVED, EVENT_UPDATED

PUBLISHED_EVENTS = (EVENT_CREATED, EVENT_UPDATED, EVENT_REMOVED)

__all__ = ["PUBLISHED_EVENTS"]
