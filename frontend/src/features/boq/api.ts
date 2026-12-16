// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet, apiPost, apiPut, apiPatch, apiDelete, downloadWithAuth, API_BASE } from '@/shared/lib/api';
import type { CostVariant, VariantStats } from '@/features/costs/api';
import { resourceAwareTotalInBase, isExcludedFromTotal } from './boqHelpers';
import { toNum } from '@/shared/lib/money';

/* ── Core BOQ types ──────────────────────────────────────────────────── */

/** Optional columns of the printed estimate; description, position and total always print. */
export type PdfOptionalColumn = 'qty_unit' | 'rate';

export interface PdfDetails {
  client_name: string;
  client_address: string;
  client_tax_id: string;
  project_number: string;
  site_address: string;
  payment_terms: string;
  footer_note: string;
  hidden_columns: PdfOptionalColumn[];
}

export interface BOQ {
  id: string;
  project_id: string;
  name: string;
  description: string;
  status: string;
  estimate_type: string | null;
  is_locked: boolean;
  /** Free-form bill settings, e.g. `export_embed_markups`, `export_embed_tolerance`. */
  metadata?: Record<string, unknown>;
  /** Set when this BOQ was created via "Create revision" — points at the
   *  BOQ it was cloned from. Drives the baseline pick in the compare UI. */
  parent_estimate_id?: string | null;
  /**
   * Issue #435 - the variation request this bill was raised for, when it is a
   * variation's own bill rather than a bill of the project at large. The
   * editor reads it to offer the per-line trace control, which makes no
   * sense on an estimating bill and is not shown there. Null for every bill
   * that existed before variation bills did.
   */
  variation_request_id?: string | null;
  /** Set when this bill is a branch (variant) of a main estimate. */
  branch_of_id?: string | null;
  /** Price level reference (a day, month, quarter or year), or null. */
  base_date?: string | null;
  /**
   * The date the bill's VAT is resolved on. Null means the bill is taxed on
   * its `base_date`, which is every bill created before the field existed.
   */
  tax_date?: string | null;
  /** The user who started the bill; null for bills older than the field. */
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

/** One bill as the bill register lists it, with its money and line count. */
export interface BOQListRow {
  id: string;
  project_id: string;
  name: string;
  description: string;
  status: string;
  /** The user who started the bill; null for bills older than the field. */
  created_by?: string | null;
  created_at: string;
  updated_at: string;
  /** Money arrives as a Decimal string (v3 §10); coerce before arithmetic. */
  direct_cost_total: number | string;
  markups_total: number | string;
  grand_total: number | string | null;
  position_count: number;
}

/**
 * The projects a refused `boqApi.listForProjects` call named, in request order:
 * ids that name no project at all. Empty for any other error, such as a network
 * failure or a missing permission, which name no project.
 */
export function failedBoqListProjectIds(error: unknown): string[] {
  const detail = (error as { body?: { detail?: { project_ids?: unknown } } } | null)?.body?.detail;
  const ids = detail && typeof detail === 'object' ? detail.project_ids : undefined;
  return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : [];
}

/**
 * The projects a `boqApi.listForProjects` answer left out, in request order.
 * The server leaves out a project that is archived or no longer readable by
 * this user, and answers every other one as a key, with an empty list when it
 * has no bills, so a missing key is the only sign of a skipped project.
 */
export function skippedBoqListProjectIds(
  requested: readonly string[],
  register: Record<string, unknown>,
): string[] {
  return requested.filter((id) => !Object.prototype.hasOwnProperty.call(register, id));
}

/**
 * Linked-position role (Issue #127 — reuse the same code across a project).
 *  - `master`   — the definition-of-record for a shared `reference_code`.
 *  - `instance` — a linked copy that follows the master's definition
 *                 (description/unit/unit_rate/classification/subtree) but
 *                 keeps its OWN ordinal and OWN editable quantity.
 *  - `peer`     — an occurrence of a recurring line (issue #593). Peers
 *                 share the definition with no master: an edit of any of
 *                 them reaches the others, each keeps its own quantity.
 *  - `null`     — a plain standalone position (not part of any link group).
 */
export type LinkRole = 'master' | 'instance' | 'peer' | null;

export interface Position {
  id: string;
  boq_id: string;
  parent_id: string | null;
  ordinal: string;
  description: string;
  unit: string;
  quantity: number;
  /** Measured net quantity; null = quantity entered directly, no factor applied. */
  net_quantity?: string | null;
  /** The line's own factor; null inherits section, then bill default, then 1. */
  quantity_factor?: string | null;
  quantity_factor_note?: string | null;
  unit_rate: number;
  total: number;
  net_cost_rate?: string | null;
  target_rate?: string | null;
  sale_rate?: string | null;
  classification: Record<string, string>;
  source: string;
  confidence: number | null;
  /**
   * Issue #453 - the estimating standard deviation for this line, as a
   * fraction of its own amount. `confidence` says how sure the estimator is;
   * this says how wrong the line could be, which is the number an offer is
   * tested against. Null means nobody has judged it, which is not zero: a
   * zero here is a claim of certainty.
   */
  risk_dispersion?: number | null;
  /**
   * Issue #453 - what the price stands on, not how the row was entered.
   * `source` answers the second question, defaults to `manual` and is written
   * literally by every ordinary create path, so grouping money by it looks
   * like a price-evidence report and is a provenance report with one bar.
   * One of invoice, quotation, price_list, contract_rate, norm, historic,
   * judgement. Null means nobody has said, which is not `judgement`.
   */
  price_basis?: string | null;
  sort_order: number;
  validation_status: string;
  /** Optimistic concurrency token; the sheet edit sends it back unchanged. */
  version?: number;
  /** Representative image of a commercial position; null or absent = none. */
  image_document_id?: string | null;
  /** BIM element IDs linked to this position (cross-highlight source). */
  cad_element_ids?: string[];
  /**
   * Issue #347 - the BIM model that owns the elements in `cad_element_ids`.
   * Threaded to the grid so the "pick quantity from BIM" picker and mini 3D
   * preview resolve each row against its own model in a multi-model project.
   * null/undefined for legacy or manual rows: callers fall back to the
   * project-level "first ready" model (safe for single-model projects).
   */
  cad_model_id?: string | null;
  /**
   * Issue #127 — reusable code, distinct from `ordinal`. When two positions
   * in the SAME project share a `reference_code` they form a link group: one
   * `master` plus N `instance`s that inherit its definition.
   */
  reference_code?: string | null;
  /** Role within the link group (see {@link LinkRole}). */
  link_role?: LinkRole;
  /** Stable id shared by every member of the link group. */
  link_group_id?: string | null;
  /** Number of linked instances — populated for masters on single-position
   *  GET/PATCH/create/unlink responses (absent on the bulk BOQ fetch). */
  linked_instance_count?: number | null;
  /** Backend returns `metadata_` (aliased) — normalize to `metadata` in fetch layer */
  metadata: Record<string, unknown>;
  metadata_?: Record<string, unknown>;
}

/**
 * Stamped onto `metadata.link_propagation` by the backend AFTER a master
 * definition edit (Issue #127). `propagated_to` counts the linked instances
 * the change was fanned out to; `unlinked` is true when the edited row was an
 * instance whose definition diverged → the backend auto-detached it.
 */
export interface LinkPropagationMeta {
  propagated_to: number;
  unlinked: boolean;
  /** Issue #133 — count of linked RESOURCE instances a master resource
   *  definition edit was fanned out to (separate from position links). */
  resource_propagated_to?: number;
  /** Issue #593 — other occurrences of a linked recurring line the edit reached. */
  peer_propagated_to?: number;
  /** Linked lines (positions or resources) that live in LOCKED bills and so
   *  kept the old definition. Absent when nothing was skipped. */
  locked_skipped?: number;
  /** The locked bills those lines are in, sorted by name. */
  locked_boqs?: { id: string; name: string }[];
}

/** One member of a reference-code link group. */
export interface PositionLinkMember {
  id: string;
  boq_id: string;
  ordinal: string;
  description: string;
  quantity: number;
  total: number;
  link_role: LinkRole;
  is_master: boolean;
}

/** Response of `GET /v1/boq/positions/{id}/links/`. */
export interface PositionLinksResponse {
  reference_code: string | null;
  link_group_id: string | null;
  linked: boolean;
  master_id: string | null;
  total_count: number;
  instance_count: number;
  /** Issue #593 — occurrences linked without a master. */
  peer_count?: number;
  members: PositionLinkMember[];
}

/** Result of `POST /v1/boq/boqs/{id}/positions/link-peers/` (issue #593). */
export interface PeerLinkResult {
  link_group_id: string | null;
  linked: number;
  member_count: number;
}

/**
 * Issue #136 — server-enforced BOQ structural limits. The editor reads
 * `max_nesting_depth` so it can disable "add child" / "add sub-section"
 * once the configurable cap is reached and surface an i18n tooltip,
 * keeping the UI in lock-step with the backend validation.
 */
export interface BOQLimits {
  max_nesting_depth: number;
}

/**
 * Conservative client-side fallback for {@link BOQLimits.max_nesting_depth}
 * — mirrors `service.MAX_NESTING_DEPTH`. Used only until the `/limits/`
 * fetch resolves (or if it fails) so the UI never blocks nesting that the
 * backend would actually accept.
 */
export const DEFAULT_MAX_NESTING_DEPTH = 8;

/** Issue #133 — one existing resource that already uses a given code. */
export interface ResourceCodeMatch {
  code: string;
  name: string;
  type: string;
  unit: string;
  unit_rate: number;
  currency: string;
  position_id: string;
  position_ordinal: string;
  position_description: string;
}

/** Response of `GET /v1/boq/projects/{id}/resource-by-code/`. */
export interface ResourceCodeLookupResponse {
  found: boolean;
  code: string;
  match: ResourceCodeMatch | null;
}

export interface BOQWithPositions extends BOQ {
  positions: Position[];
  /**
   * v3 §10 contract: money fields serialise as Decimal-as-string
   * (e.g. ``"634204086.52"``). Keep the type honest so call-sites coerce
   * with ``Number()`` at the boundary instead of string-concatenating
   * ("123" + "456" → "123456") or comparing strings.
   */
  grand_total: number | string;
}

/* ── Markup types ────────────────────────────────────────────────────── */

export interface Markup {
  id: string;
  boq_id: string;
  name: string;
  /**
   * ``banded`` charges each tranche of its base at its own rate off a card in
   * ``metadata.bands`` (a surety's quote for a bond). ``escalation`` indexes
   * its base from one month to another and carries no percentage of its own;
   * the ratio arrives as ``escalation_factor``.
   */
  markup_type: 'percentage' | 'fixed' | 'banded' | 'escalation';
  category: 'overhead' | 'profit' | 'tax' | 'contingency' | 'insurance' | 'bond' | 'tender_adjustment' | 'other';
  percentage: number;
  /**
   * v3 §10 contract: the backend serialises this Decimal money field as a
   * JSON *string* (e.g. ``"500.00"``), so keep the type honest and coerce
   * with ``toNum`` from ``@/shared/lib/money`` before any arithmetic — a bare
   * ``+`` string-concatenates ("1000" + "500.00" → "1000500.00").
   */
  fixed_amount: number | string;
  apply_to: 'direct_cost' | 'subtotal' | 'cumulative';
  sort_order: number;
  is_active: boolean;
  /**
   * Null means bill-wide: the company standard, inherited by everything. A
   * position id confines the line to that position and its descendants, and
   * ``overrides_id`` names the bill-wide line it stands in for there. The two
   * together are what separates an exception from an ordinary extra row on
   * screen.
   */
  scope_position_id?: string | null;
  overrides_id?: string | null;
  /**
   * Only ever set on an ``escalation`` line, resolved server-side against the
   * stored cost-index series and serialised as a Decimal string. The browser
   * holds no index series, so it multiplies by this rather than working out a
   * factor of its own. Null when the series or periods could not be resolved,
   * in which case the line is worth nothing and says so.
   */
  escalation_factor?: number | string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface MarkupsResponse {
  markups: Markup[];
}

export interface CreateMarkupData {
  name: string;
  markup_type?: string;
  category?: string;
  percentage?: number;
  fixed_amount?: number;
  apply_to?: string;
  sort_order?: number;
  is_active?: boolean;
  /** Confines the line to one position and its descendants. Omit for bill-wide. */
  scope_position_id?: string | null;
  /** The bill-wide line this scoped line stands in for. Needs a scope as well. */
  overrides_id?: string | null;
  /**
   * Carries the configuration the type needs: `bands` for a banded line,
   * `escalation` (series_id, base_period, target_period) for an escalation
   * one. The server refuses either type without it rather than storing a line
   * that would price at zero.
   */
  metadata?: Record<string, unknown>;
}

export interface UpdateMarkupData {
  name?: string;
  markup_type?: string;
  category?: string;
  percentage?: number;
  fixed_amount?: number;
  apply_to?: string;
  sort_order?: number;
  is_active?: boolean;
  /** Send explicitly null to clear, i.e. to promote an exception to bill-wide. */
  scope_position_id?: string | null;
  overrides_id?: string | null;
  metadata?: Record<string, unknown>;
}

/* ── Create / Update payloads ────────────────────────────────────────── */

export interface CreateBOQData {
  project_id: string;
  name: string;
  description?: string;
  /** Price level reference: the date the unit rates are current at. */
  base_date?: string | null;
  /** The date VAT is resolved on. Null or omitted means "same as base_date". */
  tax_date?: string | null;
}

/**
 * What-if scenario request. A scenario is a cloned BOQ linked back to its
 * baseline via `parent_estimate_id`. When `rate_factor` is supplied (and not
 * 1.0) the server multiplies every position's unit_rate by it on the clone,
 * leaving the baseline untouched. `region` and `note` are recorded in the new
 * BOQ's scenario metadata for provenance.
 */
export interface ScenarioCreateData {
  name: string;
  rate_factor?: number | null;
  region?: string | null;
  note?: string | null;
}

/** Minimal tender-package shape returned by the create-from-BOQ endpoint. */
export interface TenderPackageRef {
  id: string;
  name: string;
  status: string;
}

/** Payload for creating a tender package straight from BOQ sections. */
export interface CreateTenderFromBoqData {
  project_id: string;
  boq_id: string;
  section_ids: string[];
  package_name: string;
  package_description?: string;
  deadline?: string | null;
}

/**
 * Issue #127 — how a create/update should resolve when its `reference_code`
 * collides with an existing code in the project:
 *  - `link`       — (default) attach as a linked instance of the master.
 *  - `copy`       — one-time unlinked clone (snapshot, does not follow master).
 *  - `standalone` — force a plain new position, bypass reuse entirely.
 */
export type LinkMode = 'link' | 'copy' | 'standalone';

export interface CreatePositionData {
  boq_id: string;
  ordinal: string;
  description: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  classification?: Record<string, string>;
  parent_id?: string;
  /** Issue #127 — reusable code. When it collides with an existing project
   *  code AND `link_mode` != "standalone", the backend returns 201 with a
   *  linked instance (own ordinal + own quantity) instead of a 409. */
  reference_code?: string | null;
  link_mode?: LinkMode | null;
  image_document_id?: string | null;
  /** Issue #139 — UUID of the row the user had selected when they hit
   *  "Add position". The new partida slots in directly *after* that
   *  sibling (sort_order = anchor + 1, later rows shift down) instead of
   *  at the end of the section. Ignored on the reuse/linked-instance path. */
  after_position_id?: string | null;
}

/**
 * One take-off line: a signed, repeatable partial quantity with its arithmetic
 * left visible.
 *
 * `formula` is what makes a measurement sheet a document rather than a number.
 * REB 23.003 and OENORM A 2063 both exist because a checker has to be able to
 * see how a quantity was arrived at, so the expression and the dimensions that
 * fed it are stored beside the result instead of being collapsed into it.
 *
 * The panel writes `L`, `B` and `H` into `variables` and a product of exactly
 * the ones the user filled in into `formula`, so a line measured by length
 * alone reads `L` rather than `L * 1 * 1`. The server evaluates the expression
 * itself, case-insensitively, and accepts anything its safe evaluator accepts,
 * which is why a sheet written through the API with a formula of its own reads
 * back here unchanged.
 */
export interface MeasurementLineInput {
  description?: string;
  formula: string;
  variables?: Record<string, string | number>;
  /** How many times this line repeats. The "units" column. */
  factor?: string | number;
  /** '+' adds, '-' deducts. Deductions are how openings and voids are measured. */
  sign?: '+' | '-';
  ref?: string;
  unit?: string;
  /** Dimension-based measurement fields (NRM/SMM style). */
  nos?: number | null;
  length?: number | null;
  breadth?: number | null;
  depth?: number | null;
}

/** One line as the server hands it back, with its own quantity worked out. */
export interface MeasurementLineResult extends MeasurementLineInput {
  variables: Record<string, string>;
  factor: string;
  sign: '+' | '-';
  unit: string;
  /** The signed contribution of this line, already rounded by the preset. */
  quantity: string;
  /** Non-empty when this line's formula could not be evaluated. */
  error: string;
}

/**
 * A whole sheet: the lines, their total, and how that total compares with the
 * quantity the position currently carries.
 *
 * Quantities arrive as strings because the server works in decimals and a
 * round trip through a JavaScript number is exactly where a measured 0.1 + 0.2
 * stops being 0.3. They are formatted for display and parsed only when one is
 * about to be written back as the position's quantity.
 */
export interface MeasurementSheet {
  item_ref: string;
  description: string;
  unit: string;
  lines: MeasurementLineResult[];
  total_quantity: string;
  line_count: number;
  has_errors: boolean;
  /** Only on a read: false when the position has no saved sheet yet. */
  stored?: boolean;
  /**
   * Decimals every line is rounded to before the lines are added, or null when
   * the sheet adds the lines as measured. Each line's `quantity` is already
   * the rounded figure.
   */
  row_decimals?: number | null;
  /**
   * Only on a compute: how the measured total compares with the quantity the
   * position carries right now. `matches` is true when they agree within
   * `tolerance`, which the server sets and does not take from the caller.
   */
  reconciliation?: {
    measured_quantity: string;
    target_quantity: string;
    difference: string;
    tolerance: string;
    matches: boolean;
  };
}

export interface UpdatePositionData {
  ordinal?: string;
  description?: string;
  unit?: string;
  quantity?: number;
  net_quantity?: string | null;
  quantity_factor?: string | null;
  quantity_factor_note?: string | null;
  unit_rate?: number;
  classification?: Record<string, string>;
  parent_id?: string | null;
  source?: string;
  /** Rewrites the line's mirrored BIM element ids (the unlink action sends []). */
  cad_element_ids?: string[];
  metadata?: Record<string, unknown>;
  sort_order?: number;
  /** Issue #127 — set/change the reusable code on an existing position. */
  reference_code?: string | null;
  link_mode?: LinkMode | null;
  /** Omitted = unchanged, null = remove the image. */
  image_document_id?: string | null;
  /** Langtext of a position or section, stored as metadata.gaeb_long_text;
   *  an empty string removes it. */
  long_text?: string;
}

/**
 * Find-and-replace mutation for the bulk endpoint. Currently scoped to the
 * `description` field. The server rewrites each selected row's description,
 * counting only the rows whose text actually changed (no-match rows skip).
 */
export interface FindReplaceSpec {
  field: 'description';
  find: string;
  replace: string;
  case_sensitive: boolean;
}

/**
 * v3.12.0 Stream A — bulk update payload.
 * Exactly one of `updates` / `rate_factor` / `quantity_factor` / `find_replace`
 * must be supplied; the server rejects mixed payloads with 422.
 */
export interface BulkPositionUpdateData {
  ids: string[];
  /** Allow-listed keys only: 'unit' | 'classification' | 'validation_status' | 'source' | 'quantity_factor' | 'quantity_factor_note'. */
  updates?: Record<string, unknown>;
  rate_factor?: number;
  quantity_factor?: number;
  /** Rewrite the description text across every selected row. */
  find_replace?: FindReplaceSpec;
  /** One unit rate written to every row (a recurring line priced once). */
  set_rate?: string;
}

export interface RestructureRow {
  position_id: string;
  /** 0 = position, n = section of level n. */
  level: number;
}

export interface RestructureResult {
  sections: number;
  positions: number;
  converted_to_section: number;
  converted_to_position: number;
}

export interface BulkUpdateResult {
  updated: number;
  /** Rows that could not be updated (errors); same rows as `failed_ids`. */
  skipped: number;
  /** Rows left untouched on purpose, e.g. find-and-replace with no match. */
  unchanged: number;
  failed_ids: string[];
  log_id: string | null;
}

export interface RestoreFieldData {
  field: string;
  value: unknown;
  log_id: string;
}

export interface RestoreFieldResponse {
  position_id: string;
  field: string;
  restored_value: unknown;
  source_log_id: string;
  new_log_id: string | null;
}

/** Sale-rate export preview (issue #535). Money arrives as decimal strings. */
export interface EmbeddingPreview {
  buckets: {
    scope_position_ids: string[];
    direct_cost: string;
    embedded_amount: string;
    k: string;
    sale_net: string;
    position_count: number;
  }[];
  editor_net: string;
  sale_net: string;
  rounding_gap: string;
  tolerance: string;
  within_tolerance: boolean;
  visible_markups: { id: string; name: string; category: string; amount: string }[];
  grand_total: string;
  markups: { id: string; name: string; category: string; include_in_unit_rates: boolean }[];
}

/* ── Normalize backend metadata_ → metadata ─────────────────────── */

/**
 * Coerce a backend numeric value into a finite JS number.
 *
 * Money / quantity columns are SQLAlchemy ``Numeric`` and the API
 * serialises them as exact decimal *strings* (e.g. ``"1234.5600"``) so
 * large totals round-trip without float drift. Untouched, those strings
 * poison the grid: ``0 + "1234.56"`` string-concatenates into a section
 * subtotal that renders as ``NaN``, and ``Number.isFinite("1234.56")``
 * is ``false`` so ``convertToBase`` zeroes resource-driven position
 * totals (Issue #131 — "total shows for <1s then drops to 0"). Coercing
 * at the fetch boundary makes the runtime match the ``number`` contract
 * the rest of the editor already assumes.
 */
function toFiniteNumber(v: unknown, fallback = 0): number {
  if (typeof v === 'number') return Number.isFinite(v) ? v : fallback;
  if (typeof v === 'string') {
    const trimmed = v.trim();
    if (trimmed === '') return fallback;
    const n = Number(trimmed);
    return Number.isFinite(n) ? n : fallback;
  }
  return fallback;
}

/**
 * Backend returns `metadata_` (SQLAlchemy alias) and serialises Decimal
 * money/qty fields as strings. Normalize to `metadata` AND coerce every
 * numeric field — position-level and per-resource — to a real number so
 * totals/subtotals never string-concatenate or zero out (Issue #131).
 */
export function normalizePosition(p: Position): Position {
  // Preserve the original metadata-resolution semantics exactly:
  //   metadata missing + metadata_ present → metadata_
  //   metadata missing (no metadata_)      → {}
  //   metadata present                     → metadata
  const resolvedMeta: Record<string, unknown> =
    !p.metadata && p.metadata_ ? p.metadata_ : (p.metadata ?? {});

  // Resource components carry the same string-Decimal money fields and
  // BOQGrid sums them for the per-position unit_rate rollup + resource
  // rows — coerce them too so that rollup stays numeric.
  let normMeta = resolvedMeta;
  const res = (resolvedMeta as { resources?: unknown }).resources;
  if (Array.isArray(res)) {
    normMeta = {
      ...resolvedMeta,
      resources: res.map((r) => {
        if (!r || typeof r !== 'object') return r;
        const rr = r as Record<string, unknown>;
        const quantity = toFiniteNumber(rr.quantity);
        const unit_rate = toFiniteNumber(rr.unit_rate);
        // Issue #131 contract: resources that DO carry a stored `total`
        // (string-Decimal from the API) are coerced to a number. Resources
        // WITHOUT a total key (most seed/import data) must NOT get a literal
        // 0 injected - that fake 0 made the M/L/E split columns read "all
        // totals are zero" and render blank. Derive quantity * unit_rate
        // instead, the same rollup the backend and the grid use.
        const hasStoredTotal = rr.total != null && rr.total !== '';
        return {
          ...rr,
          quantity,
          unit_rate,
          total: hasStoredTotal ? toFiniteNumber(rr.total) : quantity * unit_rate,
        };
      }),
    };
  }

  return {
    ...p,
    quantity: toFiniteNumber(p.quantity),
    unit_rate: toFiniteNumber(p.unit_rate),
    total: toFiniteNumber(p.total),
    sort_order: toFiniteNumber(p.sort_order),
    metadata: normMeta,
  };
}

export function normalizePositions(positions: Position[]): Position[] {
  return positions.map(normalizePosition);
}

/* ── Section helpers (used on the frontend to group positions) ────── */

/** A section is a position with no unit (acts as a group header).
 *
 * Accepts anything carrying a `unit` so row shapes outside this feature
 * (e.g. the GAEB exchange module's export rows) can apply the SAME rule
 * instead of re-deriving it — the API never serves an `is_section` flag,
 * and a re-derived rule is how the export summary ended up counting zero
 * sections for every BOQ.
 */
export function isSection(pos: Pick<Position, 'unit'>): boolean {
  return !pos.unit || pos.unit.trim() === '' || pos.unit.trim().toLowerCase() === 'section';
}

/** Direct cost of a bill: the sum of its line items in the base currency.
 *
 * Section rows are headers and are skipped. Most carry a zero total, but a
 * section written by an approved change order stores the sum of its lines on
 * the header itself, so a sum over every row counted that change twice in the
 * editor footer and everything read from it. The server's rollups skip
 * sections the same way.
 */
export function billDirectCost(
  positions: ReadonlyArray<Pick<Position, 'unit' | 'total' | 'quantity' | 'unit_rate' | 'metadata'>>,
  baseCurrency: string | undefined | null,
  fxRates: Array<{ currency: string; rate: number }> | undefined | null,
): number {
  // Same rule as the server's ``_is_section``: a header unit AND no quantity
  // AND no rate. A priced line imported without a unit is still a line.
  const isHeader = (p: Pick<Position, 'unit' | 'quantity' | 'unit_rate'>) =>
    isSection(p) && !Number(p.quantity) && !Number(p.unit_rate);
  return positions.reduce(
    (sum, p) =>
      isHeader(p) || isExcludedFromTotal(p) ? sum : sum + resourceAwareTotalInBase(p, baseCurrency, fxRates),
    0,
  );
}

/** The part of the direct cost priced with its tax already in it.
 *
 * A line whose ``metadata.tax_inclusive`` is true (a specialist prime-cost
 * sum, for one) stays in the direct cost and out of the base of every
 * ``tax`` markup, which is what the server's markup cascade does too.
 */
export function billTaxInclusiveCost(
  positions: ReadonlyArray<Pick<Position, 'unit' | 'total' | 'quantity' | 'unit_rate' | 'metadata'>>,
  baseCurrency: string | undefined | null,
  fxRates: Array<{ currency: string; rate: number }> | undefined | null,
): number {
  return billDirectCost(
    positions.filter((p) => (p.metadata as Record<string, unknown> | null | undefined)?.tax_inclusive === true),
    baseCurrency,
    fxRates,
  );
}

/** A position nobody has typed into yet: no description and no quantity.
 *
 * "Add Position" creates the row on the server straight away and opens its
 * description cell, so a bill legitimately holds rows carrying nothing yet.
 * They are not lines of the bill: the server leaves them out of its position
 * counts and out of every export it renders, and the client-side Excel / PDF
 * exports apply this same rule so a file downloaded from the browser matches
 * one downloaded from the API.
 *
 * A section header carries no quantity by definition, so it is never empty in
 * this sense — without that guard every header would be dropped and the
 * exports would lose their structure.
 */
export function isEmptyPosition(
  pos: Pick<Position, 'unit' | 'description' | 'quantity'>,
): boolean {
  if (isSection(pos)) return false;
  const described = (pos.description ?? '').trim() !== '';
  // A quantity that will not parse counts as no quantity, matching what the
  // server's `_str_to_float` does with the same value — the two exports must
  // not disagree about which rows a bill has.
  const qty = Number(pos.quantity ?? 0);
  return !described && (!Number.isFinite(qty) || qty === 0);
}

/** Narrow a position list to the rows an export may emit. Keeps section headers. */
export function exportablePositions<T extends Pick<Position, 'unit' | 'description' | 'quantity'>>(
  positions: T[],
): T[] {
  return positions.filter((p) => !isEmptyPosition(p));
}

/**
 * Organizes a flat positions list into sections with children.
 * A section is any position where `unit` is empty.
 * Positions with a `parent_id` pointing to a section go under that section.
 * Positions without a parent that are not sections go into an "Ungrouped" virtual bucket.
 */
export interface SectionGroup {
  section: Position;
  children: Position[];
  subtotal: number;
}

export function groupPositionsIntoSections(
  positions: Position[],
  /**
   * Optional FX context (Issue #111 / #150). When supplied, child positions
   * priced in a non-base currency are converted into ``baseCurrency`` before
   * being added to the section subtotal. This covers BOTH a position-level
   * ``metadata.currency`` AND the harder case the contributor's data hits:
   * a position with NO ``metadata.currency`` but whose ``metadata.resources``
   * are priced in a foreign currency (its stored ``total`` was built from
   * ``Σ(r.qty × r.rate)`` with no FX applied). Without this, mixed-currency
   * BOQs sum foreign-currency totals directly into base subtotals, producing
   * nonsensical figures — and the Excel/PDF exports + version-compare were
   * doing exactly that because they called this helper with no fxOpts.
   */
  fxOpts?: {
    baseCurrency?: string;
    fxRates?: Array<{ currency: string; rate: number }>;
  },
): {
  sections: SectionGroup[];
  ungrouped: Position[];
} {
  const sections: SectionGroup[] = [];
  const ungrouped: Position[] = [];
  const sectionMap = new Map<string, SectionGroup>();
  const baseCurrency = fxOpts?.baseCurrency;
  const fxRates = fxOpts?.fxRates;

  const rebase = (pos: Position): number => {
    // Backward-compatible: with no FX context, return the raw (coerced)
    // position total exactly as before. ``toFiniteNumber`` guards against a
    // decimal string slipping through unnormalized (adding a raw string into
    // ``subtotal`` concatenates → NaN, #131).
    if (!baseCurrency) return toFiniteNumber(pos.total);
    // Resource-currency-aware roll-up — the SAME conversion the editor grid
    // (columnDefs ``totalFormatter`` / ``directCost``) uses, so exported and
    // compared subtotals match what the user sees on screen (#150).
    return resourceAwareTotalInBase(
      pos as unknown as {
        total?: number | string | null;
        quantity?: number | string | null;
        metadata?: Record<string, unknown> | null;
        metadata_?: Record<string, unknown> | null;
      },
      baseCurrency,
      fxRates,
    );
  };

  // First pass: identify sections
  const sortedPositions = [...positions].sort((a, b) => {
    if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
    return a.ordinal.localeCompare(b.ordinal, undefined, { numeric: true });
  });

  for (const pos of sortedPositions) {
    if (isSection(pos)) {
      const group: SectionGroup = { section: pos, children: [], subtotal: 0 };
      sectionMap.set(pos.id, group);
      sections.push(group);
    }
  }

  // Second pass: assign children to sections
  for (const pos of sortedPositions) {
    if (isSection(pos)) continue;

    if (pos.parent_id && sectionMap.has(pos.parent_id)) {
      const group = sectionMap.get(pos.parent_id)!;
      group.children.push(pos);
      if (!isExcludedFromTotal(pos)) group.subtotal += rebase(pos);
    } else {
      ungrouped.push(pos);
    }
  }

  return { sections, ungrouped };
}

/* ── Hierarchical tree builder (multi-level BOQ) ─────────────────────── */

export interface HierarchyNode {
  position: Position;
  level: number;
  children: HierarchyNode[];
  subtotal: number;
}

/**
 * Build a recursive tree from flat positions list.
 * Supports unlimited nesting depth via parent_id references.
 * Sections and positions can appear at any level.
 */
export function buildHierarchy(positions: Position[]): HierarchyNode[] {
  const sorted = [...positions].sort((a, b) => {
    if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
    return a.ordinal.localeCompare(b.ordinal, undefined, { numeric: true });
  });

  const posMap = new Map<string, Position>();
  for (const p of sorted) posMap.set(p.id, p);

  function buildChildren(parentId: string | null, level: number): HierarchyNode[] {
    const children = sorted.filter((p) => p.parent_id === parentId);
    return children.map((pos) => {
      const childNodes = buildChildren(pos.id, level + 1);
      const subtotal = isSection(pos)
        ? childNodes.reduce((sum, c) => sum + (Number(c.subtotal) || 0), 0)
        : Number(pos.total) || 0;
      return { position: pos, level, children: childNodes, subtotal };
    });
  }

  return buildChildren(null, 0);
}

/**
 * Get the depth (level) of a position in the hierarchy.
 * Follows parent_id chain up to root.
 */
export function getPositionDepth(pos: Position, posMap: Map<string, Position>): number {
  let depth = 0;
  let current = pos;
  while (current.parent_id && posMap.has(current.parent_id)) {
    depth++;
    current = posMap.get(current.parent_id)!;
  }
  return depth;
}

/* ── Activity types ──────────────────────────────────────────────────── */

export type ActivityAction =
  | 'position_added'
  | 'position_updated'
  | 'position_deleted'
  | 'quantity_updated'
  | 'rate_updated'
  | 'section_added'
  | 'section_deleted'
  | 'validation_run'
  | 'excel_imported'
  | 'csv_imported'
  | 'boq_created'
  | 'template_applied'
  | 'markup_added'
  | 'markup_updated'
  | 'status_changed';

export interface ActivityEntry {
  id: string;
  boq_id: string;
  action: ActivityAction;
  description: string;
  details: Record<string, unknown>;
  created_at: string;
  /** The actor recorded on the entry; null when the log has none. */
  user_id?: string | null;
  /** Display name resolved by the server; absent when the actor is unknown. */
  user_name?: string;
  /** v3.12.0 — target_type (position / markup / boq) for the restore UI. */
  target_type?: string;
  /** v3.12.0 — target_id (position UUID) for the per-field restore endpoint. */
  target_id?: string | null;
}

export interface ActivityResponse {
  activities: ActivityEntry[];
  total: number;
}

export interface ProjectActivityEntry {
  id: string;
  project_id: string | null;
  boq_id: string | null;
  user_id: string;
  action: string;
  target_type: string;
  target_id: string | null;
  description: string;
  changes: Record<string, unknown>;
  metadata: Record<string, unknown>;
  created_at: string;
}

/* ── Cost autocomplete types ─────────────────────────────────────────── */

export interface CostItemComponent {
  name: string;
  code?: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  cost: number;
  type: string;
  /**
   * Per-component variant catalog (v2.6.30+). Surfaced when the component
   * is one of CWICR's abstract-resource (variant) slots for its rate row
   * — e.g. a single rate that splits into multiple concrete grades or
   * rebar diameters. Backend stamps these via
   * ``costs/router.py::abstract_variants_by_pair`` so each component
   * carries its OWN options list, independent of any other variant
   * component on the same rate. Frontend forwards them to the BOQ
   * resource entry on apply so each variant resource gets its own
   * picker pill.
   */
  available_variants?: CostVariant[];
  available_variant_stats?: VariantStats;
}

/**
 * Slim cost-breakdown payload returned by the autocomplete endpoint.
 *
 * Phase F (v2.7.0): the BOQ description-cell hover tooltip renders these
 * three figures in the catalog's native currency. The keys mirror the
 * CWICR metadata stamps and stay absent when the source row carries no
 * such data — the tooltip hides the section gracefully in that case.
 */
export interface CostAutocompleteBreakdown {
  labor_cost?: number;
  material_cost?: number;
  equipment_cost?: number;
}

export interface CostAutocompleteItem {
  /** The cost item's id, so a line picked from the list links to it (absent from older servers). */
  id?: string;
  code: string;
  description: string;
  unit: string;
  rate: number;
  /** Catalog currency (ISO 4217). Forwarded to the BOQ resource entry on
   *  apply so each resource keeps its native currency when added from a
   *  catalog whose currency differs from the BOQ base. Optional for the
   *  thin autocomplete endpoint that doesn't carry it. */
  currency?: string;
  /** Region tag (e.g. ``DE_BERLIN``). Surfaced so the tooltip can show
   *  a region badge next to the code without forcing the caller to
   *  re-derive it from currency. */
  region?: string | null;
  classification: Record<string, string>;
  components: CostItemComponent[];
  /**
   * Optional labor / material / equipment split, in the catalog's native
   * currency. Populated by the autocomplete endpoint from CWICR metadata
   * (Phase F, v2.7.0). Absent when the source row carries no breakdown.
   */
  cost_breakdown?: CostAutocompleteBreakdown | null;
  /**
   * Optional CWICR variant payload (v2.6.26+). Surfaced when the cost item
   * carries 2+ abstract-resource variants so callers (e.g. BOQEditorPage's
   * ``handleCostDbAddResource``) can cache the variant catalog on the
   * resource entry for later re-pick. Re-uses the canonical CostVariant /
   * VariantStats shapes from `@/features/costs/api` so newer fields
   * (``full_label``, ``common_start``) propagate automatically.
   *
   * Phase F (v2.7.0): the autocomplete endpoint now also returns a slim
   * ``variant_count`` here (the heavy ``variants`` array is intentionally
   * omitted on the autocomplete path to keep the response small — fetch
   * it lazily via ``GET /v1/costs/{id}/`` on apply). The full optional
   * shape stays compatible.
   */
  metadata_?: {
    variants?: CostVariant[];
    variant_stats?: VariantStats;
    variant_count?: number;
    labor_hours?: number;
    workers_per_unit?: number;
    /**
     * Ordered list of work steps describing what is included in this
     * rate (e.g. "Установка телескопических стоек.", "Bodenbearbeitung
     * nach Maß."). Sourced from CWICR's ``work_composition_text``
     * column (universal scope detector — non-empty work_composition +
     * empty resource_name). Surfaced in the BOQ grid description cell
     * as an inline (i) hint with a bullet-list popover.
     */
    scope_of_work?: string[];
    [key: string]: unknown;
  };
}

/* ── AI Chat types ──────────────────────────────────────────────────── */

export interface AIChatContext {
  project_name: string;
  currency: string;
  standard: string;
  existing_positions_count: number;
}

export interface AIChatRequest {
  message: string;
  context: AIChatContext;
  locale?: string;
}

export interface AIChatItem {
  ordinal: string;
  description: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

export interface AIChatResponse {
  items: AIChatItem[];
  /** Assistant's natural-language answer — present for any non-empty model
   *  output (knowledge questions get a real answer here, not just items). */
  reply?: string;
  message: string;
}

/* ── Per-position AI copilot types ───────────────────────────────────── */

/**
 * A single concrete change the copilot proposes for one BOQ position. Every
 * priced action is catalog-sourced — ``source`` carries the cost row's
 * code/description. Chat never writes: every action arrives ``needs_review``
 * and lands only when the estimator accepts it through the review endpoint.
 * ``confidence`` (0..1) is shown and decides what the review list preselects.
 * ``auto_applied`` only appears in threads stored before 18.1.
 *
 * ``payload`` carries the after-state and ``before`` the prior values, so the
 * dock can render a clean before -> after diff AND the editor can mirror the
 * change into the local cache + undo stack without re-deriving it.
 */
export type CopilotActionType =
  | 'update_description'
  | 'set_quantity'
  | 'set_unit_rate'
  | 'add_resources';

export type CopilotActionStatus =
  | 'auto_applied'
  | 'needs_review'
  | 'applied'
  | 'dismissed'
  | 'failed';

/** One catalog-sourced resource line proposed by an ``add_resources`` action. */
export interface CopilotResource {
  name: string;
  type: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  code?: string;
  currency?: string;
}

export interface CopilotAction {
  action_type: CopilotActionType;
  /**
   * The after-state. Shape depends on ``action_type``:
   *  - update_description -> { description: string }
   *  - set_quantity       -> { quantity: number; unit?: string }
   *  - set_unit_rate      -> { unit_rate: number; currency?: string }
   *  - add_resources      -> { resources: CopilotResource[] }
   */
  payload: Record<string, unknown>;
  /** Prior values for the touched fields — drives the diff + undo oldData. */
  before: Record<string, unknown>;
  /** Model/catalog confidence (0..1). >= 0.85 is preselected for review. */
  confidence: number;
  /** Catalog provenance — code + human label of the source cost row. */
  source: { code?: string; description?: string } | null;
  status: CopilotActionStatus;
  /** Human-readable failure note when ``status === 'failed'`` (empty otherwise). */
  error?: string;
}

export interface CopilotMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  /** Actions attached to an assistant turn — null/absent for plain chat. */
  actions: CopilotAction[] | null;
  created_at: string;
}

/** POST chat response: the assistant turn plus the actions it produced. */
export interface CopilotChatResponse {
  assistant_message: CopilotMessage;
  actions: CopilotAction[];
}

/** POST apply response: the updated position plus the action (status flipped). */
export interface CopilotApplyResponse {
  position: Position;
  action: CopilotAction;
}

/** POST review response: the position after the accepted actions, plus the
 *  assistant turn with each action's new status. */
export interface CopilotReviewResponse {
  position: Position;
  message: CopilotMessage;
}

/* ── Cost Breakdown types ─────────────────────────────────────────── */

export interface CostBreakdownCategory {
  type: string;
  amount: number;
  percentage: number;
  item_count: number;
}

export interface CostBreakdownMarkup {
  name: string;
  percentage: number;
  amount: number;
}

export interface CostBreakdownResource {
  name: string;
  type: string;
  total_cost: number;
  positions_count: number;
}

export interface CostBreakdownResponse {
  boq_id: string;
  grand_total: number;
  direct_cost: number;
  categories: CostBreakdownCategory[];
  markups: CostBreakdownMarkup[];
  top_resources: CostBreakdownResource[];
}

/* ── Price Analysis types (per-position unit-rate build-up) ───────── */

/**
 * The name of a presentation preset, as the backend spells it.
 *
 * This used to be the union `'international' | 'efb'`, a hand-kept copy of a
 * table that lives in `price_breakdown/presets.py`. The backend has six
 * presets and has had them for as long as this file has existed: the two named
 * here plus the UK detailed rate, the US bid breakdown, the Hungarian anyag/dij
 * split and a generic cost-plus sheet. Naming two of the six did not make the
 * other four unsupported, it made them unreachable, which is worse because
 * nothing anywhere said so. The list now comes from
 * `getPriceAnalysisPresets`, so a preset added on the server is offered here
 * without an edit.
 */
export type PriceAnalysisPreset = string;

/** One resource kind as a preset words and orders it. */
export interface PriceAnalysisPresetKind {
  kind: string;
  label: string;
  i18n_key: string;
}

/**
 * A preset as the backend describes itself (`Preset.to_dict`).
 *
 * `kinds` is in the preset's own display order, and the order carries meaning
 * rather than being a rendering detail: the Hungarian sheet opens with
 * material rather than labour, because that is the column order a Hungarian
 * client reads a tender against. Render the categories in this order rather
 * than in the order `kind_totals` happens to arrive in.
 *
 * `label` and each kind's `label` are English defaults to pass as
 * `defaultValue` beside the matching `i18n_key`. One limit is worth knowing:
 * the kind keys (`price_breakdown.kind.material`) are preset-independent while
 * these labels are not, so where a locale translates the generic key, the
 * translation wins and the preset's own market wording is not shown. That is
 * the backend's contract today and not something this file decides.
 */
export interface PriceAnalysisPresetInfo {
  name: PriceAnalysisPreset;
  label: string;
  label_i18n_key: string;
  region: string;
  kinds: PriceAnalysisPresetKind[];
  line_i18n_keys: Record<string, string>;
}

/** The preset table, as the presets endpoint answers with it. */
export interface PriceAnalysisPresetsResponse {
  presets: PriceAnalysisPresetInfo[];
}

/**
 * One resource line of the build-up, costed per ONE unit of the position.
 *
 * Every money and quantity field is a Decimal rendered as a JSON string
 * ("108.00"), the platform-wide wire contract - coerce with `toNum` before
 * any arithmetic. `kind_i18n_key` is minted by the backend as
 * `price_breakdown.kind.<kind>`; use it rather than a parallel key.
 */
export interface PriceAnalysisComponent {
  kind: string;
  kind_i18n_key: string;
  description: string;
  unit: string;
  quantity: string;
  unit_cost: string;
  amount: string;
}

/**
 * The EFB (Einheitliche Formblaetter) grouping, present only when the request
 * asked for `preset=efb`.
 *
 * `rows[].label` carries the German form wording ("Lohnkosten (221)",
 * "Nachunternehmerleistungen (222)", "Stoffkosten (223)"). That is the name of
 * a field on a German procurement form, in the same class as a GAEB or DIN 276
 * heading, so it is rendered verbatim and is deliberately not translated.
 * All six rows are always present, zero amounts included, because a Formblatt
 * has fixed rows.
 */
export interface PriceAnalysisEfbRow {
  kind: string;
  label: string;
  amount: string;
}

export interface PriceAnalysisEfb {
  position_ref: string;
  unit: string;
  currency: string;
  rows: PriceAnalysisEfbRow[];
  direct_unit_cost: string;
  overhead_amount: string;
  risk_amount: string;
  profit_amount: string;
  unit_rate: string;
}

/**
 * The full unit-price breakdown of one position.
 *
 * `kind_totals` always carries all six resource kinds, zeros included, so a
 * reader that renders it unfiltered draws four empty rows on an ordinary
 * labour-plus-material position.
 */
export interface PriceAnalysisResponse {
  position_ref: string;
  description: string;
  unit: string;
  currency: string;
  position_quantity: string;
  components: PriceAnalysisComponent[];
  kind_totals: Record<string, string>;
  kind_i18n_keys: Record<string, string>;
  i18n_keys: Record<string, string>;
  direct_unit_cost: string;
  overhead_pct: string;
  overhead_amount: string;
  risk_pct: string;
  risk_amount: string;
  profit_pct: string;
  profit_amount: string;
  unit_rate: string;
  position_total: string;
  /**
   * The preset this sheet was rendered in.
   *
   * Present on every response, and the only way to learn the answer when the
   * request deliberately did not name a preset: apart from the `efb` block,
   * nothing in this payload differs between presets, so a reader could not
   * otherwise tell a Hungarian sheet from an international one.
   */
  preset: PriceAnalysisPresetInfo;
  efb?: PriceAnalysisEfb;
}

/* ── Resource Summary types ────────────────────────────────────────── */

export interface ResourcePositionRef {
  position_id: string;
  resource_idx: number;
}

export interface ResourceSummaryItem {
  name: string;
  type: string;
  unit: string;
  total_quantity: number;
  avg_unit_rate: number;
  total_cost: number;
  positions_used: number;

  /**
   * Variant catalog cached on at least one underlying resource slot.  When
   * present (>= 2 entries), the ResourceSummary row surfaces a re-pick pill
   * that opens the same VariantPicker used in the BOQ grid; ``Apply`` fans
   * the new variant out to every entry in ``position_refs``.
   */
  available_variants?: CostVariant[] | null;
  variant_stats?: VariantStats | null;
  /**
   * Variant label currently chosen across positions.  ``"__mixed__"`` when
   * positions disagree (e.g. some picked ``C30/37``, others ``C25/30``);
   * ``null`` when no explicit pick was made on any position.
   */
  current_variant_label?: string | null;
  /** Auto-default strategy when one was applied uniformly. */
  variant_default?: 'mean' | 'median' | null;
  currency?: string | null;
  /** CWICR resource_code — used to dedupe ▾N pickers across summary rows
   *  that resolve to the same abstract-resource catalog. */
  resource_code?: string | null;
  position_refs?: ResourcePositionRef[];
  /** Issue #106 — Pareto / ABC analysis. Share of this resource over the
   *  total summed cost (0–100). Backend computes after sorting items by
   *  descending cost so cumulative ABC class assignment is well-defined. */
  abc_percentage?: number;
  /** "A" | "B" | "C" — ABC bucket using the conventional 80/15/5 cumulative
   *  thresholds. ``null`` when grand_total is 0 (empty BOQ). */
  abc_class?: 'A' | 'B' | 'C' | null;
}

export interface ResourceTypeSummary {
  count: number;
  total_cost: number;
}

export interface ResourceSummaryResponse {
  total_resources: number;
  by_type: Record<string, ResourceTypeSummary>;
  resources: ResourceSummaryItem[];
  /** Issue #106 — sum of every resource.total_cost in this response. */
  grand_total?: number;
  /** Native-currency amounts excluded from grand_total due to unusable FX. */
  unconverted?: Record<string, number | string>;
}

/* ── Sensitivity Analysis types ───────────────────────────────────────── */

export interface SensitivityItem {
  ordinal: string;
  description: string;
  total: number;
  share_pct: number;
  impact_low: number;
  impact_high: number;
  /* Probabilistic upgrade (present when method === 'monte_carlo'). */
  variance_contribution_pct?: number | null;
  rank_correlation?: number | null;
  swing_low?: number | null;
  swing_high?: number | null;
}

export interface SensitivityResponse {
  base_total: number;
  variation_pct: number;
  method?: string;
  iterations?: number;
  correlation?: number;
  items: SensitivityItem[];
}

/* ── Formal revision lineage (R0, R1, ...) ───────────────────────────── */

export interface BOQRevisionEntry {
  boq_id: string;
  number: number;
  label: string;
  /** A revision made before numbering existed; its number is its place in time. */
  number_is_derived: boolean;
  name: string;
  status: string;
  is_locked: boolean;
  parent_id: string | null;
  created_at: string;
  created_by: string | null;
  created_by_name: string | null;
  /** Decimal as a string. */
  grand_total: string;
  delta_vs_parent: string | null;
  is_current: boolean;
}

export interface BOQRevisionLineage {
  boq_id: string;
  root_id: string;
  current_in_lineage: boolean;
  previous_id: string | null;
  next_id: string | null;
  revisions: BOQRevisionEntry[];
}

/* ── BOQ Snapshot / Version History types ─────────────────────────────── */

export interface BOQSnapshot {
  id: string;
  boq_id: string;
  name: string;
  description?: string;
  position_count?: number;
  grand_total?: number;
  created_at: string;
  created_by: string | null;
}

export interface BOQSnapshotDetail extends BOQSnapshot {
  snapshot_data: Record<string, unknown>;
}

export interface SnapshotPositionDiff {
  ordinal: string;
  description: string;
  change_type: 'added' | 'removed' | 'changed';
  fields: Record<string, unknown>;
}

export interface SnapshotCompareResponse {
  snapshot_a: BOQSnapshot;
  snapshot_b: BOQSnapshot;
  added: SnapshotPositionDiff[];
  removed: SnapshotPositionDiff[];
  changed: SnapshotPositionDiff[];
  summary: {
    total_a: string;
    total_b: string;
    total_change_amount: string;
    total_change_percent: number;
    positions_added: number;
    positions_removed: number;
    positions_changed: number;
  };
}

/* ── Feature 1: model→BOQ quantity links ─────────────────────────────── */

/** How multiple bound elements combine into one position quantity. */
export type QuantityAggregation = 'sum' | 'max' | 'min' | 'count' | 'first';

/** A persisted live binding between a position field and BIM elements. */
export interface QuantityLink {
  id: string;
  position_id: string;
  boq_id: string;
  model_id: string;
  element_stable_ids: string[];
  quantity_field: string;
  target_field: string;
  aggregation: string;
  projection_mode?: 'field' | 'formula';
  formula?: string | null;
  /** Issue #592: own elements, or those of the nearest BIM-linked section above. */
  element_source?: QuantityElementSource;
  /** Imposed formula variables, decimal strings; they win over the model. */
  variable_overrides?: Record<string, string>;
  health?: QuantityLinkHealth | null;
  status: string;
  source_model_version: string | null;
  last_applied_quantity: string | null;
  last_pulled_at: string | null;
  last_applied_at: string | null;
  created_at: string;
  updated_at: string;
}

export type QuantityElementSource = 'own' | 'inherit';

/** What the last compute of a link found (Issue #592). */
export interface QuantityLinkHealth {
  kept: number;
  left_out: number;
  missing_variables: string[];
  ancestor_position_id: string | null;
  ancestor_has_elements: boolean;
  checked_at: string | null;
}

export interface CreateQuantityLinkData {
  /** Omitted for an 'inherit' link: the section's elements are used. */
  model_id?: string;
  element_stable_ids?: string[];
  element_source?: QuantityElementSource;
  variable_overrides?: Record<string, string>;
  /** Inherit only: drop the line's own element and quantity links. */
  replace_own?: boolean;
  /** Required in 'field' mode, ignored in 'formula' mode. */
  quantity_field?: string;
  target_field?: 'quantity';
  aggregation?: QuantityAggregation;
  projection_mode?: 'field' | 'formula';
  formula?: string;
}

/** One per-position review row produced by the refresh probe. */
export interface QuantityLinkRefreshRow {
  link_id: string;
  position_id: string;
  ordinal: string;
  description: string;
  quantity_field: string;
  target_field: string;
  aggregation: string;
  unit: string;
  old_quantity: string;
  new_quantity: string;
  delta: string;
  changed: boolean;
  status: string;
  contributing_elements: string[];
  missing_element_ids: string[];
  message: string;
  element_source?: QuantityElementSource;
  inherited_from_position_id?: string | null;
  missing_variables?: string[];
}

export interface QuantityLinkRefreshResponse {
  boq_id: string;
  checked: number;
  stale: number;
  rows: QuantityLinkRefreshRow[];
}

export interface QuantityLinkApplyResultRow {
  link_id: string;
  position_id: string;
  ordinal: string;
  applied: boolean;
  old_quantity: string;
  new_quantity: string;
  message: string;
}

export interface QuantityLinkApplyResponse {
  boq_id: string;
  applied: number;
  skipped: number;
  results: QuantityLinkApplyResultRow[];
}

/* ── Feature 2: estimate baseline / line-level compare ───────────────── */

export type CompareChangeType =
  | 'added'
  | 'removed'
  | 'qty_changed'
  | 'rate_changed'
  | 'changed'
  | 'unchanged';

export interface ComparePositionRow {
  change_type: CompareChangeType;
  match_key: string;
  reference_code: string | null;
  ordinal: string;
  description: string;
  unit: string;
  old_quantity: string | null;
  new_quantity: string | null;
  old_unit_rate: string | null;
  new_unit_rate: string | null;
  old_total: string | null;
  new_total: string | null;
  old_total_base: string | null;
  new_total_base: string | null;
  currency: string;
  total_delta_base: string;
}

export interface CompareSummary {
  base_currency: string;
  added: number;
  removed: number;
  qty_changed: number;
  rate_changed: number;
  changed: number;
  unchanged: number;
  old_direct_cost_base: string;
  new_direct_cost_base: string;
  direct_cost_delta_base: string;
}

export interface BOQCompareResponse {
  base_boq_id: string;
  other_boq_id: string;
  base_boq_name: string;
  other_boq_name: string;
  summary: CompareSummary;
  rows: ComparePositionRow[];
}

/* ── AACE Estimate Classification types ──────────────────────────────── */

export interface EstimateClassificationMetrics {
  total_positions: number;
  positions_with_rates: number;
  positions_with_resources: number;
  positions_with_classification: number;
  rate_completeness_pct: number;
  resource_completeness_pct: number;
  classification_completeness_pct: number;
}

export interface EstimateClassificationResponse {
  estimate_class: number;
  class_label: string;
  accuracy_low: string;
  accuracy_high: string;
  definition_level_low: number;
  definition_level_high: number;
  methodology: string;
  metrics: EstimateClassificationMetrics;
}

/* ── Monte Carlo Cost Risk types ─────────────────────────────────────── */

export interface CostRiskHistogramBin {
  bin_start: number;
  bin_end: number;
  count: number;
}

export interface CostRiskDriver {
  ordinal: string;
  description: string;
  contribution_pct: number;
  rank_correlation?: number;
  swing_low?: number;
  swing_high?: number;
}

export interface CostRiskPercentiles {
  p5?: number;
  p10: number;
  p25: number;
  p50: number;
  p75: number;
  p80: number;
  p90: number;
  p95?: number;
}

export interface CostRiskCdfPoint {
  cost: number;
  cumulative_prob: number;
}

export interface RiskContingencySuggestion {
  percentile: number;
  /* Money as Decimal-as-strings (v3 §10). */
  amount: string;
  pct_of_base: number;
  base_total: string;
  budget: string;
  below_base: boolean;
  iterations: number;
  seed: number;
  optimistic_pct: number;
  pessimistic_pct: number;
  correlation: number;
  convergence_status: string;
  convergence_margin_pct: number;
  prob_within_base: number;
  confidence: number;
  fingerprint: string;
  source?: RiskContingencySource;
  mode?: RiskContingencyMode;
  /* Direct cost the percentage refers to, and the percentage itself (Decimal-as-strings). */
  direct_cost?: string | null;
  percentage?: string | null;
  /* Register source: how many open risks fed the run. */
  items_used?: number | null;
  register_fingerprint?: string | null;
}

export type RiskContingencySource = 'positions' | 'register';
export type RiskContingencyMode = 'fixed' | 'percentage';

export interface RiskContingencyItem {
  id: string;
  code?: string;
  title?: string;
  probability?: string;
  impact_cost?: string;
  currency?: string;
}

export interface AppliedRiskContingency {
  markup_id: string;
  name: string;
  is_active: boolean;
  line_amount: string;
  percentile: number;
  amount: string;
  pct_of_base: number | null;
  seed: number | null;
  iterations: number | null;
  correlation: number | null;
  convergence_status: string | null;
  applied_at: string | null;
  applied_by: string | null;
  applied_by_email: string | null;
  can_undo_to_previous: boolean;
  source?: RiskContingencySource;
  mode?: RiskContingencyMode;
  percentage?: string | null;
  items_used?: number | null;
  risk_items?: RiskContingencyItem[] | null;
  register_fingerprint?: string | null;
}

export interface RiskContingencyStatus {
  suggestion: RiskContingencySuggestion | null;
  applied: AppliedRiskContingency | null;
  stale: boolean;
  drift_amount: string | null;
  drift_pct: number | null;
  current_fingerprint: string | null;
  suggestion_error?: string | null;
}

export interface ApplyRiskContingencyBody {
  percentile: number;
  correlation: number;
  iterations?: number;
  expected_amount?: string;
  name?: string;
  source?: RiskContingencySource;
  mode?: RiskContingencyMode;
}

export interface CostRiskResponse {
  iterations: number;
  /* Money fields arrive as Decimal-as-strings on the wire (v3 §10). */
  base_total: number;
  mean?: number;
  std_dev?: number;
  cv_pct?: number;
  percentiles: CostRiskPercentiles;
  contingency_p80: number;
  contingency_pct: number;
  recommended_budget: number;
  target_confidence?: number;
  prob_within_base?: number;
  correlation?: number;
  seed?: number;
  convergence_status?: string;
  convergence_margin_pct?: number;
  histogram: CostRiskHistogramBin[];
  cdf?: CostRiskCdfPoint[];
  risk_drivers: CostRiskDriver[];
}

/* ── AI Classification types ─────────────────────────────────────────── */

export interface ClassificationSuggestion {
  standard: string;
  code: string;
  label: string;
  confidence: number;
}

export interface ClassifyResponse {
  suggestions: ClassificationSuggestion[];
}

/* ── AI Rate Suggestion types ────────────────────────────────────────── */

export interface RateMatch {
  code: string;
  description: string;
  rate: number;
  region: string;
  score: number;
}

export interface SuggestRateResponse {
  suggested_rate: number;
  confidence: number;
  source: string;
  matches: RateMatch[];
}

/* ── Anomaly Detection types ─────────────────────────────────────────── */

export interface PricingAnomaly {
  position_id: string;
  field: string;
  current_value: number;
  market_range: { p25: number; median: number; p75: number };
  severity: 'warning' | 'error';
  message: string;
  suggestion: number;
}

export interface AnomalyCheckResponse {
  anomalies: PricingAnomaly[];
  positions_checked: number;
}

/* ── AI Cost Finder types ─────────────────────────────────────────── */

export interface CostItemSearchResult {
  id: string;
  code: string;
  description: string;
  unit: string;
  rate: number;
  region: string;
  score: number;
  classification: Record<string, string>;
  components: { description: string; unit: string; rate: number }[];
  currency: string;
}

export interface CostItemSearchResponse {
  results: CostItemSearchResult[];
  total_found: number;
  query_embedding_ms: number;
  search_ms: number;
}

/* ── Paginated cost search (used by CostDatabaseSearchModal) ─────────── */

/**
 * One row in the paginated /v1/costs/ search response.  Mirrors the public
 * CostItemResponse on the backend and intentionally re-types only the fields
 * the modal renders — extra metadata (variant_stats, full_label, etc.) flows
 * through ``metadata_`` opaquely.
 */
export interface CostSearchItem {
  id: string;
  code: string;
  description: string;
  unit: string;
  rate: number;
  /** The unit rate a bill line receives when this item is added: the sum of
   *  its components. ``null`` when the item has no components (it lands at
   *  ``rate``) or a variant still to pick. */
  buildup_rate?: number | null;
  /** Hazardous materials the item is made of, as ids (``asbestos``). The
   *  search ranks such items after ordinary hits; the picker badges them. */
  hazards?: string[];
  currency?: string;
  region: string | null;
  classification: Record<string, string>;
  components: CostItemComponent[];
  /** How many components the item has. A ``lite`` list row empties
   *  ``components`` and keeps only this count. */
  components_count?: number;
  /** Opaque CWICR metadata (variants, variant_stats, etc.) — type-erased. */
  metadata_?: Record<string, unknown>;
}

/**
 * Search params accepted by ``fetchCostSearch``.  ``classification_path`` is
 * a slash-joined breadcrumb (e.g. ``"Buildings/Concrete"``) the backend
 * resolves against ``classification.collection / department / section /
 * subsection``.  When ``cursor`` is supplied, ``offset`` is ignored.
 */
export interface CostSearchParams {
  region?: string;
  q?: string;
  unit?: string;
  source?: string;
  classification_path?: string;
  cursor?: string | null;
  limit?: number;
}

/**
 * Paginated response shape — matches ``CostSearchPaginatedResponse`` on the
 * backend.  ``total`` is only populated on the first page (no cursor).
 *
 * For backwards compatibility with the legacy offset-paginated endpoint, the
 * fetcher tolerates the older shape (no ``next_cursor`` / ``has_more``) and
 * synthesises sensible defaults.
 */
export interface CostSearchPage {
  items: CostSearchItem[];
  next_cursor: string | null;
  has_more: boolean;
  /** Only set on the first page. */
  total: number | null;
}

/** One node in the cost-database category tree. Recursive but bounded to 4 depths. */
export interface CategoryTreeNode {
  name: string;
  count: number;
  children: CategoryTreeNode[];
}

/**
 * Fetch one page of cost search results.  Tolerant to the legacy non-paginated
 * shape so the modal keeps working while the backend agent rolls out the new
 * keyset endpoint.
 */
export async function fetchCostSearch(
  params: CostSearchParams,
): Promise<CostSearchPage> {
  const qs = new URLSearchParams();
  qs.set('limit', String(params.limit ?? 50));
  if (params.region) qs.set('region', params.region);
  if (params.q && params.q.length >= 2) {
    qs.set('q', params.q);
    qs.set('semantic', 'true');
  }
  if (params.unit) qs.set('unit', params.unit);
  if (params.source) qs.set('source', params.source);
  if (params.classification_path) qs.set('classification_path', params.classification_path);
  if (params.cursor) qs.set('cursor', params.cursor);
  // Slim rows: a CWICR row's component breakdown and variant catalogues run
  // to tens of kilobytes each and the list renders neither (it shows the
  // variant count from ``metadata_.variant_stats``, which the slim row keeps).
  // The modal's add flow reads the picked items in full from
  // ``GET /v1/costs/{id}`` before it builds resources or opens a picker.
  qs.set('lite', '1');

  const raw = await apiGet<{
    items: CostSearchItem[];
    next_cursor?: string | null;
    has_more?: boolean;
    total?: number | null;
    limit?: number;
    offset?: number;
  }>(`/v1/costs/?${qs.toString()}`);

  // ``rate`` is a Decimal on the server and arrives as a JSON string
  // ("4465.43"). Coerce it here, once, so every consumer can treat it as the
  // number the type promises: the modal's "No rate" badge, its selection
  // preview and the add flow's fallback rate all read it as a number, and a
  // string made every priced row look unpriced.
  const items = (raw.items ?? []).map((item) => ({
    ...item,
    rate: toNum(item.rate as number | string | null | undefined),
    buildup_rate:
      item.buildup_rate == null ? null : toNum(item.buildup_rate as number | string),
  }));
  const limit = raw.limit ?? params.limit ?? 50;
  const next_cursor = raw.next_cursor ?? null;

  // Tolerate legacy offset-paginated shape.  When the backend hasn't shipped
  // the keyset endpoint yet, derive ``has_more`` from the row count vs limit.
  const has_more =
    typeof raw.has_more === 'boolean' ? raw.has_more : items.length >= limit;

  // ``total`` is only meaningful on the first page (no cursor in the request).
  // Honour ``null`` from the backend; fall back to legacy ``total``.
  const total =
    params.cursor == null
      ? raw.total ?? null
      : null;

  return { items, next_cursor, has_more, total };
}

/** Fetch the category tree for a region.  Pass empty string to fetch globally.
 *
 *  ``depth`` (1..4) limits how many classification levels the backend
 *  aggregates — the BOQ "From Database" modal opens with ``depth=2`` to
 *  paint the sidebar within ~150 ms even on cold catalogs, and the full
 *  4-level tree is fetched lazily on idle to fill in deeper drill-downs.
 *  ``parentPath`` scopes the aggregation to a sub-branch, used when the
 *  user expands a depth=2 leaf and we need its grandchildren.
 */
export function fetchCategoryTree(
  region?: string,
  depth?: number,
  parentPath?: string,
  catalogId?: string,
): Promise<CategoryTreeNode[]> {
  const qs = new URLSearchParams();
  if (region) qs.set('region', region);
  if (catalogId) qs.set('catalog_id', catalogId);
  if (typeof depth === 'number') qs.set('depth', String(depth));
  if (parentPath) qs.set('parent_path', parentPath);
  const suffix = qs.toString();
  return apiGet<CategoryTreeNode[]>(
    `/v1/costs/category-tree/${suffix ? `?${suffix}` : ''}`,
  );
}

/* ── API client ──────────────────────────────────────────────────────── */

export const boqApi = {
  /* BOQ CRUD */
  list: (projectId: string) => apiGet<BOQ[]>(`/v1/boq/boqs/?project_id=${projectId}`),
  /** Rename an estimate or change its description. */
  update: (boqId: string, data: { name?: string; description?: string; metadata?: Record<string, unknown> }) =>
    apiPatch<BOQ>(`/v1/boq/boqs/${boqId}`, data),
  /** Client, site, payment terms and hidden columns of the project's estimate PDF. */
  getPdfDetails: (projectId: string) => apiGet<PdfDetails>(`/v1/boq/projects/${projectId}/pdf-details/`),
  putPdfDetails: (projectId: string, body: PdfDetails) =>
    apiPut<PdfDetails>(`/v1/boq/projects/${projectId}/pdf-details/`, body),
  /** What an export with markups folded into the unit rates would carry. Read only. */
  embeddingPreview: (boqId: string) =>
    apiGet<EmbeddingPreview>(`/v1/boq/boqs/${boqId}/export/embedding-preview/`),
  /**
   * The bill register of several projects in one request, keyed by project id.
   * Each project's rows are what `GET /boqs/?project_id=` returns for it, with
   * the page (50 bills by default) cut per project. Every readable project is
   * a key. An archived or unreadable project is left out: read which with
   * {@link skippedBoqListProjectIds}. An id that names no project refuses the
   * whole call (404) and the error body names it: read it with
   * {@link failedBoqListProjectIds}.
   */
  listForProjects: (projectIds: string[]) =>
    apiPost<Record<string, BOQListRow[]>, { project_ids: string[] }>(
      '/v1/boq/boqs/by-projects/',
      { project_ids: projectIds },
      { readOnly: true },
    ),
  get: (boqId: string) => apiGet<BOQWithPositions>(`/v1/boq/boqs/${boqId}`),
  create: (data: CreateBOQData) => apiPost<BOQ>('/v1/boq/boqs/', data),
  deleteBoq: (boqId: string) => apiDelete(`/v1/boq/boqs/${boqId}`),

  /* Duplicate */
  duplicateBoq: (boqId: string) => apiPost<BOQ>(`/v1/boq/boqs/${boqId}/duplicate/`, {}),

  /* What-if scenario — clone + optional rate adjustment, linked to baseline. */
  createScenario: (boqId: string, data: ScenarioCreateData) =>
    apiPost<BOQ, ScenarioCreateData>(`/v1/boq/boqs/${boqId}/scenarios/`, data),
  duplicatePosition: (posId: string) =>
    apiPost<Position>(`/v1/boq/positions/${posId}/duplicate/`, {}),

  /* Issue #136 — server-enforced structural limits (max nesting depth). */
  getLimits: () => apiGet<BOQLimits>('/v1/boq/limits/'),

  /* Section — Issue #136: optional parent_id nests a section under another. */
  addSection: (
    boqId: string,
    data: { ordinal: string; description: string; parent_id?: string | null },
  ) => apiPost<Position>(`/v1/boq/boqs/${boqId}/sections/`, { boq_id: boqId, ...data }),

  /* Position CRUD */
  // Resolve which BOQ owns a position id. Reuses the existing GET-by-id
  // endpoint (returns the full PositionResponse incl. boq_id) so a deep
  // link like /boq?positionId=<id> can redirect to the right editor.
  getPosition: (posId: string) => apiGet<Position>(`/v1/boq/positions/${posId}`),
  addPosition: (data: CreatePositionData) =>
    apiPost<Position>(`/v1/boq/boqs/${data.boq_id}/positions/`, data),
  updatePosition: (posId: string, data: UpdatePositionData) =>
    apiPatch<Position>(`/v1/boq/positions/${posId}`, data),

  /**
   * Work out a quantity from take-off lines without saving anything.
   *
   * The server evaluates each formula, totals the signed contributions and
   * says how the total compares with the quantity the position holds today.
   * Nothing is written: saving is a normal position PATCH carrying the new
   * `quantity` and the lines under `metadata.measurement`, which is why there
   * is no save endpoint to call here.
   *
   * `strict: false` is deliberate and is what makes this usable while typing.
   * In strict mode one bad formula raises and the whole sheet returns nothing;
   * non-strict keeps the bad line with its own error and a quantity of zero,
   * so a typo in row four does not blank rows one to three.
   *
   * The preset is left to the server, which resolves it from the project's
   * country: REB 23.003 in Germany, OENORM A 2063 in Austria, the neutral one
   * everywhere else. Passing one from here would mean this panel deciding
   * which market's rules a sheet is written under, which is the project's
   * property and not the panel's.
   */
  computeMeasurement: (
    posId: string,
    body: { lines: MeasurementLineInput[]; unit?: string; row_decimals?: number | null },
  ) =>
    apiPost<MeasurementSheet>(`/v1/boq/positions/${posId}/measurement/compute/`, {
      ...body,
      strict: false,
    }),

  /** Read the sheet saved on a position. `stored` is false when there is none. */
  getMeasurement: (posId: string) =>
    apiGet<MeasurementSheet>(`/v1/boq/positions/${posId}/measurement/`),

  /**
   * v3.12.0 Stream A — bulk update positions.
   * Sends one PATCH covering every selected position id; the server
   * applies the same direct-set / rate-factor / quantity-factor mutation
   * to every row and writes a single umbrella activity-log entry.
   */
  /** Set or clear the bill's default quantity factor; lines with a net quantity are re-priced. */
  setQuantityFactor: (boqId: string, quantityFactor: string | null) =>
    apiPut<{ quantity_factor: string | null; repriced: number }, { quantity_factor: string | null }>(
      `/v1/boq/boqs/${boqId}/quantity-factor/`,
      { quantity_factor: quantityFactor },
    ),

  bulkUpdatePositions: (boqId: string, data: BulkPositionUpdateData) =>
    apiPatch<BulkUpdateResult, BulkPositionUpdateData>(
      `/v1/boq/boqs/${boqId}/positions/bulk-update/`,
      data,
    ),

  /**
   * Spreadsheet mode: write different values to many rows in one
   * transaction. One stale row version refuses the whole batch with 409.
   */
  sheetEditPositions: (boqId: string, data: SheetEditRequest) =>
    apiPatch<SheetEditResult, SheetEditRequest>(`/v1/boq/boqs/${boqId}/positions/sheet-edit/`, data),

  /**
   * v3.12.0 Stream A — restore a single field on a position from a prior
   * `BOQActivityLog` entry. The backend writes through the normal update
   * path so totals recompute, validation resets, and the version bumps.
   */
  restorePositionField: (boqId: string, positionId: string, data: RestoreFieldData) =>
    apiPost<RestoreFieldResponse, RestoreFieldData>(
      `/v1/boq/boqs/${boqId}/positions/${positionId}/restore-field/`,
      data,
    ),
  /**
   * Re-pick the variant on an existing resource row.  Backend reads the
   * cached ``available_variants`` array on the resource entry, finds the
   * variant whose label matches ``variantCode``, and patches that
   * resource's unit_rate + variant_snapshot.  Other resources untouched.
   *
   * Added in v2.6.26 alongside the per-resource re-pick UI on
   * ``EditableResourceRow``.
   */
  repickResourceVariant: (posId: string, resourceIdx: number, variantCode: string) =>
    apiPatch<Position>(
      `/v1/boq/positions/${posId}/resources/${resourceIdx}/variant/`,
      { variant_code: variantCode },
    ),
  /**
   * Delete a position. For a section/sub-section, pass
   * ``{ cascade: true }`` so the backend recursively removes every
   * descendant (nested sub-sections + their positions). Without it the
   * backend returns 409 when the section still has children, which the
   * UI used to swallow — making sub-section deletion silently no-op.
   */
  deletePosition: (posId: string, opts?: { cascade?: boolean }) =>
    apiDelete(`/v1/boq/positions/${posId}${opts?.cascade ? '?cascade=true' : ''}`),

  /* ── Linked positions (Issue #127 — reuse the same code) ──────────── */
  /** List every member of this position's reference-code link group. */
  getPositionLinks: (posId: string) =>
    apiGet<PositionLinksResponse>(`/v1/boq/positions/${posId}/links/`),
  /** Value-preserving detach: keeps the code & current values, stops
   *  following the master, may promote another instance to master.
   *  Returns the updated PositionResponse. */
  unlinkPosition: (posId: string) =>
    apiPost<Position>(`/v1/boq/positions/${posId}/unlink/`, {}),

  /** Issue #593 — link occurrences of a recurring line: `ids` take the
   *  definition of `sourceId` and keep their own quantity. */
  linkPeers: (boqId: string, ids: string[], sourceId: string) =>
    apiPost<PeerLinkResult>(`/v1/boq/boqs/${boqId}/positions/link-peers/`, {
      ids,
      source_id: sourceId,
    }),

  /* ── Resource code reuse (Issue #133) ─────────────────────────────── */
  /** Project-wide lookup: is this resource code already in use? Returns
   *  the existing resource's reusable definition (no quantity) so the
   *  manual-resource form can offer "insert existing" vs "change code". */
  lookupResourceByCode: (projectId: string, code: string) =>
    apiGet<ResourceCodeLookupResponse>(
      `/v1/boq/projects/${projectId}/resource-by-code/?code=${encodeURIComponent(code)}`,
    ),

  /** Rebuild sections from one level per row; every row, in document order. */
  restructurePositions: (boqId: string, rows: RestructureRow[]) =>
    apiPost<RestructureResult>(`/v1/boq/boqs/${boqId}/positions/restructure/`, { rows }),

  /* Position reorder (drag-and-drop) */
  reorderPositions: (boqId: string, positionIds: string[]) =>
    apiPost<{ ok: boolean }>(`/v1/boq/boqs/${boqId}/positions/reorder/`, {
      position_ids: positionIds,
    }),

  /* Markups */
  getMarkups: (boqId: string) => apiGet<MarkupsResponse>(`/v1/boq/boqs/${boqId}/markups/`),
  addMarkup: (boqId: string, data: CreateMarkupData) =>
    apiPost<Markup>(`/v1/boq/boqs/${boqId}/markups/`, data),
  updateMarkup: (boqId: string, markupId: string, data: UpdateMarkupData) =>
    apiPatch<Markup>(`/v1/boq/boqs/${boqId}/markups/${markupId}`, data),
  deleteMarkup: (boqId: string, markupId: string) =>
    apiDelete(`/v1/boq/boqs/${boqId}/markups/${markupId}`),
  applyDefaults: (boqId: string, region: string) =>
    apiPost<Markup[]>(`/v1/boq/boqs/${boqId}/markups/apply-defaults/?region=${encodeURIComponent(region)}`, {}),

  /* Activity */
  getActivity: async (
    boqId: string,
    page: { offset?: number; limit?: number } = {},
  ): Promise<ActivityResponse> => {
    const params = new URLSearchParams();
    if (page.offset) params.set('offset', String(page.offset));
    if (page.limit) params.set('limit', String(page.limit));
    const qs = params.toString();
    const raw = await apiGet<{
      items: Array<{
        id: string;
        boq_id: string;
        user_id: string | null;
        user_name?: string | null;
        action: string;
        description: string;
        target_type?: string;
        target_id?: string | null;
        changes?: Record<string, unknown>;
        metadata_?: Record<string, unknown>;
        metadata?: Record<string, unknown>;
        created_at: string;
      }>;
      total: number;
    }>(`/v1/boq/boqs/${boqId}/activity/${qs ? `?${qs}` : ''}`);
    return {
      activities: (raw.items ?? []).map((item) => ({
        id: item.id,
        boq_id: item.boq_id ?? boqId,
        action: item.action as ActivityAction,
        description: item.description,
        details: item.changes ?? item.metadata_ ?? item.metadata ?? {},
        created_at: item.created_at,
        user_id: item.user_id ?? null,
        user_name: item.user_name ?? undefined,
        // v3.12.0 — surface target identity so the per-cell restore UI can
        // call the position-scoped endpoint with the right ids.
        target_type: item.target_type,
        target_id: item.target_id ?? null,
      })),
      total: raw.total ?? 0,
    };
  },
  getProjectActivity: (projectId: string, limit = 10) =>
    apiGet<{ items: ProjectActivityEntry[]; total: number }>(
      `/v1/boq/projects/${projectId}/activity/?limit=${limit}`,
    ),

  /* Cost autocomplete — uses vector semantic search when available */
  autocomplete: (q: string, limit = 8, region?: string) => {
    const params = new URLSearchParams({ q, limit: String(limit), semantic: 'true' });
    if (region) params.set('region', region);
    return apiGet<CostAutocompleteItem[]>(`/v1/costs/autocomplete/?${params.toString()}`);
  },

  /* AI Chat */
  aiChat: (boqId: string, data: AIChatRequest) =>
    // longRunning: the call waits for an AI provider (issue #499).
    apiPost<AIChatResponse>(`/v1/boq/boqs/${boqId}/ai-chat/`, data, { longRunning: true }),

  /* ── Per-position AI copilot ──────────────────────────────────────── */
  /**
   * Replay the persisted chat history for a position. The backend returns a
   * bare ``CopilotMessage[]``; we tolerate the ``{ messages: [...] }`` envelope
   * too so the dock keeps working whichever shape the backend settles on.
   */
  positionCopilotHistory: async (positionId: string): Promise<CopilotMessage[]> => {
    const raw = await apiGet<CopilotMessage[] | { messages?: CopilotMessage[] }>(
      `/v1/boq/positions/${positionId}/copilot/`,
    );
    if (Array.isArray(raw)) return raw;
    return raw?.messages ?? [];
  },
  /** Send one user turn — returns the assistant turn plus its actions. */
  positionCopilotChat: (positionId: string, message: string) =>
    apiPost<CopilotChatResponse, { message: string }>(
      `/v1/boq/positions/${positionId}/copilot/`,
      { message },
      { longRunning: true },
    ),
  /** Human-confirmed apply of a single ``needs_review`` action (server write). */
  positionCopilotApply: (positionId: string, action: CopilotAction) =>
    apiPost<CopilotApplyResponse, { action: CopilotAction }>(
      `/v1/boq/positions/${positionId}/copilot/apply`,
      { action },
    ),
  /**
   * Accept and reject actions of one assistant turn by index. The server
   * applies the accepted ones from what it stored with the turn and marks the
   * rejected ones dismissed; indices in neither list stay pending.
   */
  positionCopilotReview: (
    positionId: string,
    messageId: string,
    accept: number[],
    reject: number[],
  ) =>
    apiPost<
      CopilotReviewResponse,
      { message_id: string; accept: number[]; reject: number[] }
    >(`/v1/boq/positions/${positionId}/copilot/review`, {
      message_id: messageId,
      accept,
      reject,
    }),

  /* Recalculate rates from resource breakdowns */
  recalculateRates: (boqId: string) =>
    apiPost<{ updated: number; skipped: number; total: number }>(
      `/v1/boq/boqs/${boqId}/recalculate-rates/`,
      {},
    ),

  /* Resource Summary */
  getResourceSummary: (boqId: string) =>
    apiGet<ResourceSummaryResponse>(`/v1/boq/boqs/${boqId}/resource-summary/`),

  /* Cost Breakdown */
  getCostBreakdown: (boqId: string) =>
    apiGet<CostBreakdownResponse>(`/v1/boq/boqs/${boqId}/cost-breakdown/`),

  /* The presentation presets the backend can render a price analysis in. */
  getPriceAnalysisPresets: () =>
    apiGet<PriceAnalysisPresetsResponse>('/v1/boq/price-analysis/presets/'),

  /* Price Analysis: how ONE position's unit rate is built up.
   *
   * Passing no preset is a request, not an omission: it asks the server to
   * read the project's own country and answer in that market's shape. Sending
   * `preset=international` by default is what this did before, and it meant a
   * Hungarian estimator got the international single-rate sheet on a project
   * the platform already knew was Hungarian. The response says which preset
   * was applied either way. */
  getPriceAnalysis: (positionId: string, preset?: PriceAnalysisPreset | null) =>
    apiGet<PriceAnalysisResponse>(
      `/v1/boq/positions/${encodeURIComponent(positionId)}/price-analysis/${preset ? `?preset=${encodeURIComponent(preset)}` : ''}`,
    ),

  /* The same analysis as a Markdown document, which is how a German bidder
   * hands the Preisblatt over. The preset travels with it: `render_markdown`
   * takes its headings from the preset, so downloading the EFB sheet while
   * looking at the international view would hand over the wrong wording.
   *
   * Pass the preset the reader is actually looking at, including the one the
   * server chose for them; omitting it here would have the server resolve the
   * market a second time, which agrees today and is one edit away from not. */
  downloadPriceAnalysisMarkdown: (
    positionId: string,
    preset?: PriceAnalysisPreset | null,
    positionRef?: string,
  ) => {
    const safe = (positionRef || 'position').replace(/[/\s]/g, '_');
    return downloadWithAuth(
      `${API_BASE}/v1/boq/positions/${encodeURIComponent(positionId)}/price-analysis/?format=markdown${preset ? `&preset=${encodeURIComponent(preset)}` : ''}`,
      `price_analysis_${safe}.md`,
    );
  },

  /* AACE Estimate Classification */
  getClassification: (boqId: string) =>
    apiGet<EstimateClassificationResponse>(`/v1/boq/boqs/${boqId}/classification/`),

  /* Sensitivity Analysis */
  getSensitivity: (boqId: string, variationPct = 10) =>
    apiGet<SensitivityResponse>(
      `/v1/boq/boqs/${boqId}/sensitivity/?variation_pct=${variationPct}`,
    ),

  /* Monte Carlo Cost Risk */
  getCostRisk: (boqId: string, correlation?: number) => {
    const qs = correlation == null ? '' : `?correlation=${correlation}`;
    return apiGet<CostRiskResponse>(`/v1/boq/boqs/${boqId}/cost-risk/${qs}`);
  },

  /* Risk contingency: preview at a percentile, apply (server recomputes), undo. */
  getRiskContingency: (
    boqId: string,
    percentile?: number,
    correlation?: number,
    source?: RiskContingencySource,
    mode?: RiskContingencyMode,
  ) => {
    const qs = new URLSearchParams();
    if (percentile != null) qs.set('percentile', String(percentile));
    if (correlation != null) qs.set('correlation', String(correlation));
    if (source) qs.set('source', source);
    if (mode) qs.set('mode', mode);
    const q = qs.toString();
    return apiGet<RiskContingencyStatus>(`/v1/boq/boqs/${boqId}/cost-risk/contingency/${q ? `?${q}` : ''}`);
  },
  applyRiskContingency: (boqId: string, body: ApplyRiskContingencyBody) =>
    apiPost<RiskContingencyStatus, ApplyRiskContingencyBody>(`/v1/boq/boqs/${boqId}/cost-risk/contingency/`, body),
  undoRiskContingency: (boqId: string) =>
    apiDelete<RiskContingencyStatus>(`/v1/boq/boqs/${boqId}/cost-risk/contingency/`),

  /* Statistics — aggregated BOQ metrics.
   * Money fields (direct_cost / grand_total / avg_unit_rate) follow the
   * Decimal-as-string wire contract (v3 §10) - parse with Number()/a money
   * helper at the call site, never assume a JS number. */
  getStatistics: (boqId: string) =>
    apiGet<{
      boq_id: string;
      boq_name: string;
      status: string;
      position_count: number;
      section_count: number;
      direct_cost: string;
      grand_total: string;
      avg_unit_rate: string;
      completion_pct: number;
      unit_breakdown: Record<string, number>;
      source_breakdown: Record<string, number>;
      classification_coverage_pct: number;
      created_at: string;
      updated_at: string;
    }>(`/v1/boq/boqs/${boqId}/statistics/`),

  /* Formal revisions */
  getRevisions: (boqId: string) =>
    apiGet<BOQRevisionLineage>(`/v1/boq/boqs/${boqId}/revisions/`),

  /* Snapshot / Version History */
  getSnapshots: (boqId: string) =>
    apiGet<BOQSnapshot[]>(`/v1/boq/boqs/${boqId}/snapshots/`),
  getSnapshot: (boqId: string, snapshotId: string) =>
    apiGet<BOQSnapshotDetail>(`/v1/boq/boqs/${boqId}/snapshots/${snapshotId}`),
  createSnapshot: (boqId: string, label?: string, description?: string) =>
    apiPost<BOQSnapshot>(`/v1/boq/boqs/${boqId}/snapshots/`, { name: label ?? '', description: description ?? '' }),
  deleteSnapshot: (boqId: string, snapshotId: string) =>
    apiDelete<void>(`/v1/boq/boqs/${boqId}/snapshots/${snapshotId}`),
  compareSnapshots: (boqId: string, snapshotIdA: string, snapshotIdB: string) =>
    apiPost<SnapshotCompareResponse>(`/v1/boq/boqs/${boqId}/snapshots/compare`, {
      snapshot_id_a: snapshotIdA,
      snapshot_id_b: snapshotIdB,
    }),
  restoreSnapshot: (boqId: string, snapshotId: string) =>
    apiPost<{ ok: boolean }>(`/v1/boq/boqs/${boqId}/restore/${snapshotId}`, {}),

  /* ── Feature 1: model→BOQ quantity links ──────────────────────────── */
  /** List every live model→position binding for one position. */
  getQuantityLinks: (positionId: string) =>
    apiGet<QuantityLink[]>(
      `/v1/boq/positions/${positionId}/quantity-links/`,
    ),
  /** Bind a position quantity to BIM elements. Does NOT mutate the
   *  quantity — that requires an explicit confirm/apply. */
  createQuantityLink: (positionId: string, data: CreateQuantityLinkData) =>
    apiPost<QuantityLink, CreateQuantityLinkData>(
      `/v1/boq/positions/${positionId}/quantity-links/`,
      data,
    ),
  deleteQuantityLink: (positionId: string, linkId: string) =>
    apiDelete<void>(
      `/v1/boq/positions/${positionId}/quantity-links/${linkId}`,
    ),
  /** Replace the imposed variables of a link (Issue #592). */
  updateQuantityLink: (
    positionId: string,
    linkId: string,
    data: { variable_overrides: Record<string, string>; formula?: string; aggregation?: QuantityAggregation },
  ) =>
    apiPatch<QuantityLink>(`/v1/boq/positions/${positionId}/quantity-links/${linkId}`, data),
  /** Every link of a bill with its last health, for the grid warnings. */
  listBoqQuantityLinks: (boqId: string) =>
    apiGet<QuantityLink[]>(`/v1/boq/boqs/${boqId}/quantity-links/`),
  /** Re-pull every link against the latest model version (read-only;
   *  flags stale rows and returns old→new→delta review payload). */
  refreshQuantityLinks: (boqId: string) =>
    apiPost<QuantityLinkRefreshResponse>(
      `/v1/boq/boqs/${boqId}/quantity-links/refresh/`,
      {},
    ),
  /** Human-confirmed apply — only the listed link ids are written. */
  applyQuantityLinks: (boqId: string, linkIds: string[]) =>
    apiPost<QuantityLinkApplyResponse, { link_ids: string[] }>(
      `/v1/boq/boqs/${boqId}/quantity-links/apply/`,
      { link_ids: linkIds },
    ),

  /* ── Feature 2: estimate baseline / line-level compare ─────────────── */
  compareBoqs: (boqId: string, otherId: string) =>
    apiGet<BOQCompareResponse>(
      `/v1/boq/boqs/${boqId}/compare/${otherId}`,
    ),

  /* ── Send to tender — create a tender package from BOQ sections ─────── */
  /** Empty `section_ids` means every top-level section of the BOQ. Lands on
   *  the tendering module, returns the new draft package reference. */
  createTenderFromBoq: (data: CreateTenderFromBoqData) =>
    apiPost<TenderPackageRef, CreateTenderFromBoqData>(
      '/v1/bid-management/tenders/main-contract/packages/from-boq/',
      data,
    ),

  /* Enrich positions with resources from cost database */
  enrichResources: (boqId: string) =>
    apiPost<{ enriched_count: number; total_positions: number }>(
      `/v1/boq/boqs/${boqId}/enrich-resources/`,
      {},
    ),

  /* AI: Classify position */
  classify: (data: { description: string; unit?: string; project_standard?: string }) =>
    apiPost<ClassifyResponse>('/v1/boq/boqs/classify/', data),

  /* AI: Suggest rate */
  suggestRate: (data: { description: string; unit?: string; classification?: Record<string, string>; region?: string }) =>
    apiPost<SuggestRateResponse>('/v1/boq/boqs/suggest-rate/', data),

  /* AI: Check anomalies */
  checkAnomalies: (boqId: string) =>
    apiPost<AnomalyCheckResponse>(`/v1/boq/boqs/${boqId}/check-anomalies/`, {}),

  /* AI: Search cost items (vector similarity) */
  searchCostItems: (data: {
    query: string;
    unit?: string;
    region?: string;
    limit?: number;
    min_score?: number;
  }) => apiPost<CostItemSearchResponse>('/v1/boq/boqs/search-cost-items/', data),

  /* AI: Enhance description via LLM */
  enhanceDescription: (data: {
    description: string;
    unit?: string;
    classification?: Record<string, string>;
    locale?: string;
  }) => apiPost<EnhanceDescriptionResponse>('/v1/boq/boqs/enhance-description/', data, { longRunning: true }),

  /* AI: Suggest prerequisites via LLM */
  suggestPrerequisites: (data: {
    description: string;
    unit?: string;
    classification?: Record<string, string>;
    existing_descriptions?: string[];
    locale?: string;
  }) => apiPost<SuggestPrerequisitesResponse>('/v1/boq/boqs/suggest-prerequisites/', data, { longRunning: true }),

  /* AI: Check scope completeness via LLM */
  checkScope: (boqId: string, data: {
    project_type?: string;
    region?: string;
    currency?: string;
    locale?: string;
  }) => apiPost<CheckScopeResponse>(`/v1/boq/boqs/${boqId}/check-scope/`, data, { longRunning: true }),

  /* AI: Escalate rate via LLM */
  escalateRate: (data: {
    description: string;
    unit: string;
    rate: number;
    currency?: string;
    base_year?: number;
    target_year?: number;
    region?: string;
    locale?: string;
  }) => apiPost<EscalateRateResponse>('/v1/boq/boqs/escalate-rate/', data, { longRunning: true }),

  /* Custom Columns — manage user-defined fields per BOQ */
  listCustomColumns: (boqId: string) =>
    apiGet<CustomColumnDef[]>(`/v1/boq/boqs/${boqId}/columns/`),
  addCustomColumn: (boqId: string, data: CustomColumnDef) =>
    apiPost<CustomColumnDef, CustomColumnDef>(`/v1/boq/boqs/${boqId}/columns/`, data),
  deleteCustomColumn: (boqId: string, columnName: string) =>
    apiDelete<void>(`/v1/boq/boqs/${boqId}/columns/${columnName}`),

  /* Per-BOQ named variables ($GFA, $LABOR_RATE, …). Used by the formula
     engine; replace-the-whole-list semantics keep the editor simple. */
  listBoqVariables: (boqId: string) =>
    apiGet<BOQVariable[]>(`/v1/boq/boqs/${boqId}/variables/`),
  replaceBoqVariables: (boqId: string, variables: BOQVariable[]) =>
    apiPut<BOQVariable[], BOQVariable[]>(`/v1/boq/boqs/${boqId}/variables/`, variables),

  /* Renumber positions using one of several professional schemes.
     - gap10:      01, 01.10, 01.20  (German tender default — leaves room to insert later)
     - gap100:     01, 01.100, 01.200 (very large BOQs)
     - sequential: 01, 01.01, 01.02  (compact, traditional)
     - dotted:     1, 1.1, 1.2      (NRM-style short form) */
  renumberPositions: (
    boqId: string,
    options?: {
      scheme?: 'gap10' | 'gap100' | 'sequential' | 'dotted' | 'custom';
      pad?: boolean;
      start?: number;
      step?: number;
    },
  ) =>
    apiPost<{ renumbered: number; scheme: string }>(
      `/v1/boq/boqs/${boqId}/renumber/`,
      options ?? {},
    ),
};

/**
 * Custom column definition stored in BOQ `metadata.custom_columns`.
 *
 * `sort_order` is assigned by the backend on insert (= current count) so the
 * client can omit it; on read it is always populated. The grid keeps columns
 * sorted by this value.
 *
 * v2.7.0/E — `calculated` columns carry a `formula` evaluated by the BOQ
 * formula engine on every render. They are read-only; their value updates
 * automatically when any referenced position, $variable, or row field
 * changes. `decimals` controls display precision (default 2).
 */
export interface CustomColumnDef {
  name: string;
  display_name: string;
  column_type: 'text' | 'number' | 'date' | 'select' | 'calculated';
  options?: string[];
  sort_order?: number;
  /** Formula source for `calculated` columns. e.g. `=quantity * unit_rate * 1.19`. */
  formula?: string;
  /** Display decimals for `calculated` columns when result is numeric. */
  decimals?: number;
  /**
   * Optional semantic hint that turns a `number` column into an auto-derived
   * value. See `grid/columnDefs.ts` for the runtime contract.
   *   - `resource_sum`           — sum of position resources matching `resource_role`
   *   - `percentage_of_unit_rate`— labor/material/etc resources as a percent of
   *     the position's stored `unit_rate`. Divided by the rate itself, not by
   *     the resource total, so the value can exceed 100 when a buildup is worth
   *     more than the rate it sits under.
   */
  derived?: 'resource_sum' | 'percentage_of_unit_rate';
  /** Single role or a list — array form lets a column sum several resource
   *  types (e.g. GAEB Sonstiges-EP = `other + operator + subcontractor`)
   *  so the EP-split adds up to ``unit_rate``. */
  resource_role?:
    | 'material'
    | 'labor'
    | 'equipment'
    | 'operator'
    | 'subcontractor'
    | 'other'
    | Array<'material' | 'labor' | 'equipment' | 'operator' | 'subcontractor' | 'other'>;
}

/**
 * Per-BOQ named variable. Stored on `boq.metadata.variables`. Names are
 * UPPER_SNAKE_CASE without the leading `$` — the UI prepends the dollar
 * sign for display only. Values are typed: `number` round-trips as a
 * float, `text` and `date` as strings, `null` means unset.
 */
export interface SheetEditRequest {
  edits: Array<{ id: string; version: number; fields: Record<string, unknown> }>;
}

export interface SheetEditIssue {
  position_id: string;
  rule_id: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
}

export interface SheetEditResult {
  rows: Array<{ id: string; version: number; quantity: string; unit_rate: string; total: string }>;
  direct_cost_total: string;
  markups_total: string;
  grand_total: string;
  validation_status: string | null;
  validation_errors: number;
  validation_warnings: number;
  issues: SheetEditIssue[];
  log_id: string | null;
}

export interface BOQVariable {
  name: string;
  type: 'number' | 'text' | 'date';
  value: number | string | null;
  description?: string | null;
}

/* ── LLM AI feature types ───────────────────────────────────────────── */

export interface EnhanceDescriptionResponse {
  enhanced_description: string;
  specifications: string[];
  standards: string[];
  confidence: number;
  model_used: string;
  tokens_used: number;
}

export interface PrerequisiteItem {
  description: string;
  unit: string;
  typical_rate_eur: number;
  relationship: 'prerequisite' | 'companion' | 'successor';
  reason: string;
}

export interface SuggestPrerequisitesResponse {
  suggestions: PrerequisiteItem[];
  model_used: string;
  tokens_used: number;
}

export interface ScopeMissingItem {
  description: string;
  category: string;
  priority: 'high' | 'medium' | 'low';
  reason: string;
  estimated_rate: number;
  unit: string;
}

export interface CheckScopeResponse {
  completeness_score: number;
  missing_items: ScopeMissingItem[];
  warnings: string[];
  summary: string;
  model_used: string;
  tokens_used: number;
}

export interface EscalationFactors {
  material_inflation: number;
  labor_cost_change: number;
  regional_adjustment: number;
}

export interface EscalateRateResponse {
  original_rate: number;
  escalated_rate: number;
  escalation_percent: number;
  factors: EscalationFactors;
  confidence: 'high' | 'medium' | 'low';
  reasoning: string;
  model_used: string;
  tokens_used: number;
}
