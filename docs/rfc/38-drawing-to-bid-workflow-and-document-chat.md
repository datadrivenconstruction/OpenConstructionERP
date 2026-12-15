# RFC 38: Drawing-to-Bid workflow and Document Chat

Status: Draft · Target: next minor release · Owner: core team

## 1. Why

A first-time user (2D-driven contractor, US units, no prior ERP, team on Mac, English UI) tried
the standard path *project → PDF → scale → takeoff → BOQ → subcontractor prices* on a small
4 GB instance. Every step was reachable, but the path broke in ways that cost trust:

| # | Observed | Impact |
|---|----------|--------|
| F1 | Area measured as 130, then 300 sq ft after reload; drawing states 375 sq ft | Wrong quantity = wrong bid. Blocking. |
| F2 | Only metric scales (1:50…); no 1/8" = 1'-0", no feet/inch input | US users cannot calibrate correctly |
| F3 | Changes visible only after F5; two users on one drawing overwrite each other silently | Users think data is lost |
| F4 | PDF upload hangs / HTTP 502 on 4 GB while background install runs | Session lost 15 min |
| F5 | "AI recognise" on a landscape plan returned unusable shapes | Users must click every area ("50 items = one day") |
| F6 | BOQ cannot be sent to a subcontractor and priced back inside the system | Work leaves the system via e-mail |
| F7 | No guided way from BOQ to client proposal, change orders, project hand-over | Value stops at the estimate |

Goal: in the next version, a new user does the whole path below without leaving the system, in
US or metric units, and every quantity is traceable to a shape on a drawing.

```
Project ─► Documents (PDF/DWG/DXF/RVT/IFC) ─► Scale ─► Takeoff (manual │ AI │ Chat)
       ─► BOQ (sections, positions, assemblies) ─► Bid packages ─► Subcontractor pricing
       ─► Bid levelling ─► Client proposal ─► Contract ─► Change orders ─► Progress / Issues
```

## 2. Scope

In: `takeoff`, `markups`, `dwg_takeoff`, `boq`, `assemblies`, `costs`, `bid_management`,
`tendering`, `changeorders`, `progress`, `tasks`, `bcf`, `erp_chat`, `ai_agents`, new
**Document Chat** (§4), units/scale settings, onboarding, deployment sizing.
Out: new cost databases for regions without open data (method doc only, see `docs/US_COST_DATABASE_METHODOLOGY.md`).

## 3. Requirements by module

### 3.1 Units and scale (`markups`, `takeoff`, `dwg_takeoff`, project settings)
- R1. Project unit system: **Imperial (ft-in)** or **Metric**, set in project wizard from region
  (US → Imperial), overridable per project and per user display.
- R2. Scale presets: architectural (1/16", 3/32", 1/8", 3/16", 1/4", 3/8", 1/2", 3/4", 1", 1 1/2",
  3" = 1'-0"), engineering (1" = 10'…100'), metric (1:1…1:5000). Read scale text from the title
  block when present ("SCALE: 1/8" = 1'-0"") and propose it.
- R3. Two-point calibration accepts `15'`, `15 ft`, `15'-6"`, `186 in`, `4.72 m`; shows the
  resulting scale and a **check measurement** prompt ("measure one more known dimension"); warns
  if the two disagree by > 1 %.
- R4. Calibration is per page and stored with the document version; pages without calibration
  are marked red, measurements on them are blocked.
- R5. Depth/thickness input for volume in the project unit (`8 in`, `0.2 m`); quantities shown in
  sq ft / cu yd / LF / EA for Imperial; conversions are exact (1 ft = 0.3048 m).

### 3.2 Measurement correctness (fixes F1)
- R6. Area = shoelace on calibrated page coordinates, holes subtracted; unit test with a polygon
  of known area at every preset scale (tolerance 0.1 %).
- R7. Every measurement stores: page, scale id, raw points, computed value, unit, author, time.
  Recompute on scale change, never on reload.
- R8. Root-cause the 130 → 300 → 375 case: reproduce with the saved points; add regression test.
  Likely suspects: stale scale cache, PDF render DPI vs. page units, concurrent writes.
- R9. "Compare to annotation": if the drawing text near the shape states an area/length
  (e.g. "375 SF"), show it beside the measured value and flag differences > 2 %.

### 3.3 Real-time collaboration (fixes F3)
- R10. Measurements, BOQ positions and links sync live (WebSocket/SSE) without reload; presence
  avatars per document/BOQ.
- R11. Optimistic locking with version numbers; on conflict show both values and let the user pick.

### 3.4 AI takeoff (fixes F5)
- R12. Pipeline: page render → vector extraction (if PDF has vectors) → LLM/vision proposal →
  user review. Vector geometry first; raster vision only as fallback.
- R13. Recognition profiles per trade (landscape: driveway, walkway, lawn, planting bed, wall,
  steps, deck, lighting; building: walls, doors, windows, slabs, rooms). Profile = classes,
  prompt, legend hints, default units/depths. Editable by admin, exportable.
- R14. Legend/keynote reading: match hatch/colour/keynote from the legend to areas on the plan.
- R15. Review UI: candidates listed with confidence, shape highlighted, accept/reject/edit in
  bulk; nothing enters the BOQ without acceptance. Undo for a whole AI run.
- R16. Bring-your-own key: OpenAI, Anthropic, Gemini, Azure OpenAI, local (Ollama) per tenant;
  key stored encrypted, test button, cost/usage counter per run. No vendor key shipped.
- R17. Quality gates per drawing class: "good" (own drafted, dimensioned) and "poor"
  (external, scanned). Target recall ≥ 90 % / area error ≤ 2 % on good plans; on poor plans
  the system must say it is unsure rather than guess.

### 3.5 BOQ (`boq`, `assemblies`, `costs`)
- R18. Wizard templates by trade: *Landscape* (Demolition, Hardscape, Softscape, Irrigation,
  Lighting), *Building* (CSI MasterFormat divisions), *DE* (DIN 276 / STLB). Sections and
  subsections, drag to reorder.
- R19. Position created from a measurement inherits quantity, unit and a short description;
  link stays live (shape changes → quantity changes, with history).
- R20. Two pricing depths per position: **lump/unit price** (from subcontractor) and
  **resource build-up** (labour h, equipment h, material) via assemblies. Switchable per
  position; client view hides hours.
- R21. Assemblies for typical US self-performed work (e.g. concrete driveway: base rock,
  concrete, rebar, forms, labour, equipment) seeded as examples; user can clone and edit.
- R22. Custom columns per company template (e.g. "Sub quote", "Markup %", "Alternate"),
  saved as a BOQ layout.

### 3.6 Subcontractor pricing (`bid_management`, `tendering`) (fixes F6)
- R23. Bid package from BOQ sections or selected positions, with drawings/excerpts attached.
- R24. Two channels, same data model:
  a) **Online link**: subcontractor opens a tokenised page (no account), fills unit prices,
     exclusions, notes, uploads quote PDF; deadline, reminders, version history.
  b) **File**: export Excel (locked structure, hidden IDs) and GAEB X83/X84 for DE; re-import
     matches by ID, reports unmatched rows.
- R25. Bid levelling: side-by-side per position, missing items highlighted, normalised totals,
  award per section; awarded prices written back to BOQ with source.

### 3.7 Client proposal, change orders, hand-over
- R26. Proposal document from BOQ: client-facing template (logo, scope text per section,
  inclusions/exclusions from `estimate_basis`, totals, terms), PDF + e-sign link.
- R27. After signature the BOQ is baselined; `changeorders` adds/removes items against the
  baseline with approval and client signature; running contract value visible.
- R28. Hand-over: one click creates project schedule items, `progress` per position and
  `tasks`; issues on drawings via `bcf`/markups.

### 3.8 Deployment and onboarding (fixes F4)
- R29. Minimum for hosted trial: 8 GB RAM, 4 vCPU; installer refuses heavy background jobs
  (pack import, index build) while a user session is active, or runs them throttled.
- R30. Upload must never 502: chunked upload, queue, progress bar, retry.
- R31. Native install packages for macOS (Apple Silicon + Intel) and Windows; same version as server.
- R32. Guided first project ("Focus mode: Cost estimation") with numbered steps in the menu
  and a sample project per trade; full UI in English by default for US region.

## 4. Document Chat (new): one chat for every document type

One consistent chat panel that works the same on PDF, DWG/DXF, RVT/IFC, spreadsheets and
text documents, and that **acts** in the current module, not only answers.

### 4.1 Layout
Document left, chat right (collapsible, resizable; full-screen on small displays). Same
component in Takeoff, DWG Takeoff, BIM viewer, Documents/CDE, BOQ, Bid levelling, Change orders.
Chat history is stored per document version and per project; can be exported.

### 4.2 Context the chat always has
- The open document: text layer, vectors, title block, legend, layers/blocks (DWG), element
  properties (BIM), current page and selection, calibration state.
- The module state: current BOQ, positions, assemblies, bid package, etc.
- Project settings: units, currency, region, templates.
Large documents are indexed (`search`, `retrieval`); answers cite page/element and highlight it.

### 4.3 What it does (tools, via the `erp_chat` actions registry)
| Module | Example request | Tool action |
|--------|-----------------|-------------|
| Takeoff (PDF) | "Measure all driveway and walkway areas on page 2" | proposes shapes, shows on page, waits for accept |
| Takeoff | "The driveway should be 375 sf, why 300?" | compares with annotation, re-checks scale, explains |
| DWG | "Count all light fixtures by block name" | counts blocks per layer, creates positions |
| BIM | "Concrete volume of all slabs on level 2" | filters elements, sums, links to BOQ |
| BOQ | "Group demolition items and add 10 % markup" | edits BOQ in a preview diff |
| Bid levelling | "Which sub left out irrigation?" | highlights gaps |
| Documents | "What depth does the spec give for the base rock?" | answers with page citation |
| Change orders | "Add 2 extra light fixtures as CO-003" | drafts CO with quantities and price |

### 4.4 Rules
- C1. Every write action is a **proposal with a diff**; applied only after the user confirms;
  one undo for the whole action; audit log entry (who, prompt, model, diff).
- C2. Answers cite sources (page/element/cell); no source → says it does not know.
- C3. Units/currency always from project settings; numbers shown with units.
- C4. Permissions: chat can only do what the user can do.
- C5. Provider and model selectable per tenant (§3.4 R16); works offline with local models at
  reduced quality; usage and cost visible.
- C6. Same visual style and keyboard shortcuts everywhere; suggested prompts per module
  ("Measure areas", "Find missing items", "Explain this number").

## 5. Tests (acceptance)

Fixtures (anonymised, in `tests/fixtures/drawing_to_bid/`): landscape demolition plan (good,
dimensioned, area labels), same plan scanned/poor, DWG of the same site, small IFC.

| ID | Test | Pass criteria |
|----|------|---------------|
| T1 | Unit: polygon area at every scale preset, Imperial & Metric | error ≤ 0.1 % |
| T2 | Calibration 15' two-point + check dimension | scale correct; mismatch > 1 % warns |
| T3 | Regression 130/300/375: replay stored points | equals annotation 375 sf ± 2 % |
| T4 | Reload stability: measure, reload ×3, change scale, revert | values identical |
| T5 | Two browsers on same page measure concurrently | both see each other live, no lost writes |
| T6 | Upload 2 MB and 100 MB PDF on 8 GB instance during pack import | no 5xx, progress shown |
| T7 | AI takeoff on good plan, landscape profile | recall ≥ 90 %, area error ≤ 2 %, nothing in BOQ before accept |
| T8 | AI takeoff on poor plan | flags low confidence; no silent wrong quantities |
| T9 | BYO key: invalid key, quota exceeded, provider switch | clear error, no data loss |
| T10 | Measurement → position link; edit shape | BOQ quantity updates with history |
| T11 | Bid package online link: sub prices 10 items, skips 1 | gap flagged in levelling; award writes back |
| T12 | Excel export → edit prices → import; GAEB X83 → X84 | 100 % ID match, unmatched rows reported |
| T13 | Proposal PDF hides labour hours; totals equal BOQ | exact match |
| T14 | Change order after baseline | contract value = baseline + approved COs |
| T15 | Document Chat: each row of §4.3 table as scripted E2E | proposal diff shown, apply/undo works, citation present |
| T16 | Chat permission test: read-only user asks to edit BOQ | refused |
| T17 | macOS & Windows desktop install, Safari/Chrome/Edge | full path T2→T13 passes |
| T18 | First-run onboarding, new user, US region | finishes project→proposal in ≤ 30 min without help |

Unit tests in `backend/tests` and `frontend` (vitest); E2E in `qa-tests` (Playwright),
added to the `qa-crawler` routes.

## 6. Delivery order
1. F1–F4 fixes: R1–R11, R29–R30, tests T1–T6 (release blocker).
2. BOQ templates, links, custom columns: R18–R22, T10.
3. Subcontractor pricing: R23–R25, T11–T12.
4. AI takeoff + Document Chat core (PDF, BOQ): R12–R17, §4, T7–T9, T15–T16.
5. Document Chat for DWG/BIM/Documents; proposal, COs, hand-over: R26–R28, T13–T14.
6. Desktop packages and onboarding: R31–R32, T17–T18.

## 7. Decisions
- Real-time transport: extend the existing WebSocket layer (`core/ws_auth.py`, `collaboration_locks`); no second transport.
- Default recognition model for vector PDFs vs. raster: vector geometry first, a model only labels
  what the vectors cannot name; raster vision is the fallback. A cost/quality benchmark stays open
  (`scripts/takeoff_ai_benchmark.py`).
- E-signature: built in (native signing), no integration required.
- Chat write actions need the module's write permission and an editing role; a viewer only reads.
