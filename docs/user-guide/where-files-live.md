# Where your files live

Budgets, measurement sheets, drawings and photos each have one place in the platform. This page says where, and how to link them to a BOQ.

## Inside the platform

- **Documents**: the project's file store. Upload drawings, specifications, spreadsheets and photos here. Everything is project-scoped, so only people on the project see it.
- **Takeoff**: PDF sheets and the measurements drawn on them. Each measurement can be linked to a BOQ position, and the linked quantity follows the measurement. Export the measurements as CSV or JSON with `GET /api/v1/takeoff/measurements/export/` (see [Takeoff dataset](../TAKEOFF_DATASET.md)).
- **Submittals, inspections, transmittals**: the files of each record stay on that record.

## Outside the platform

- **Project folder link**: on the project page, the folder card stores a link to the project's folder on your shared drive or cloud storage (http, https, file, smb or a UNC path). It is a link, not a sync: files stay where they are.

## Sharing a file without an account

Documents can be shared by signed link. A link expires, can be limited to one use, and can be revoked at once; revoking a file kills every link issued earlier.

## Linking files to a BOQ line

Link through the document the number comes from: measure on the sheet in Takeoff and link the measurement to the position, or reference the document in the position's description. A general file attachment on every BOQ line is not available yet.
