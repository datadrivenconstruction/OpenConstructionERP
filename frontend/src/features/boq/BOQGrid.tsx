// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { sectionModelLinkItem } from './grid/sectionLinkMenu';
import { designModelLink } from './designProvenance';
import { lineProvenance } from './lineProvenance';
import { useState, useMemo, useCallback, useRef, useEffect, forwardRef, useImperativeHandle } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { AgGridReact } from 'ag-grid-react';
import type {
  GridApi,
  CellValueChangedEvent,
  CellEditingStartedEvent,
  CellEditingStoppedEvent,
  RowDragEndEvent,
  GridReadyEvent,
  GetRowIdParams,
  RowClassParams,
  ColumnResizedEvent,
  TabToNextCellParams,
  CellPosition,
  SelectionChangedEvent,
  IsFullWidthRowParams,
  RowHeightParams,
  CellContextMenuEvent,
  IRowNode,
} from 'ag-grid-community';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-quartz.css';
import {
  Plus,
  Database,
  MessageSquare,
  Trash2,
  Copy,
  ChevronDown,
  ChevronRight,
  BookmarkPlus,
  ClipboardCheck,
  RefreshCw,
  ExternalLink,
  Wrench,
  X,
  Sparkles,
  TrendingUp,
  AlertTriangle,
  Tag,
  Layers,
  Boxes,
  Cuboid,
  Link2,
  Link2Off,
  Banknote,
  Variable,
  Calculator,
  Activity,
  Ruler,
  ShoppingCart,
  Scale,
  Lock,
  LockOpen,
  FileText,
  ShieldCheck,
  FolderPlus,
  Scaling,
} from 'lucide-react';

import {
  type Position,
  type UpdatePositionData,
  type CostAutocompleteItem,
  type ResourceCodeMatch,
  type QuantityLink,
  isSection,
  getPositionDepth,
  DEFAULT_MAX_NESTING_DEPTH,
} from './api';
import { warningsByPosition } from './grid/formula/ouvrage';
import {
  acquireLock as acquireCollabLock,
  releaseLock as releaseCollabLock,
  type CollabLock,
} from '@/features/collab_locks';
import { getColumnDefs, getCustomColumnDefs } from './grid/columnDefs';
import { useAppearanceStore } from '@/stores/useAppearanceStore';
import { applyColumnPrefs, boqColumnPref, isMovableColumn } from './grid/columnPrefs';
import { effectiveQuantityFactor, hasActiveQuantityFactor, type FactorRow } from './grid/quantityFactor';
import { auditRowTooltip } from './grid/auditMarkers';
import type { FormulaVariable } from './grid/formula';
import {
  FormulaCellEditor,
  RateCellEditor,
  AutocompleteCellEditor,
  UnitCellEditor,
} from './grid/cellEditors';
import {
  ActionsCellRenderer,
  ExpandCellRenderer,
  OrdinalCellRenderer,
  BimLinkCellRenderer,
  QuantityCellRenderer,
  UnitCellRenderer,
  UnitRateCellRenderer,
  SectionFullWidthRenderer,
  ResourceFullWidthRenderer,
  BimQtyPickerCellRenderer,
  DescriptionCellRenderer,
  type ContextMenuTarget,
  type FullGridContext,
  type VariationLineTraceBadge,
} from './grid/cellRenderers';
import { countComments } from './CommentDrawer';
import { CostAllocationCellRenderer } from './grid/CostAllocationCell';
import { DrawingRefCellRenderer } from './grid/DrawingRefCell';
import { PositionImageCellRenderer } from './grid/PositionImageCell';
import { groupImageDisplayPref } from './ExportImageOptions';
import { groupImageMap } from './positionVisual';
import {
  convertToBase,
  densityRowHeight,
  fmtWithCurrency,
  getUnitsForLocale,
  isResourceDrivenRate,
  resourceAwareTotalInBase, isExcludedFromTotal,
  resourceQuantityBasis,
  resourceQuantityForPosition,
  saveCustomUnit,
} from './boqHelpers';
import { RESOURCE_TYPES, getResourceTypeLabel } from './boqResourceTypes';
import {
  expandableResourcePositionIds,
  resourceExpansionState,
  type ResourceExpansionState,
} from './resourceExpansion';
import type { ResourceQuantityBasis, UnitsSystem } from './boqHelpers';
import { CURRENCY_GROUPS } from '@/features/projects/CreateProjectPage';
import { useToastStore } from '@/stores/useToastStore';
import { hasTakeoffLink } from './updateFromTakeoff';
import {
  getGaebLongText,
  positionRowHeight,
  sectionRowHeight,
  visibleTextLines,
} from './grid/longText';
import { LangtextEditor, type LangtextTexts } from './grid/LangtextEditor';
import { useBoqDescDensityStore } from '@/stores/useBoqDescDensityStore';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import { VariantPicker } from '@/features/costs/VariantPicker';
import type { CostVariant, VariantStats } from '@/features/costs/api';
import { copyToClipboard, readClipboard } from '@/shared/lib/browser';
import { parseDecimalInput, parsePastedNumber } from '@/shared/lib/parseDecimal';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { isAltOrAltGraph } from './boqShortcuts';

/* ── Column width persistence ─────────────────────────────────────── */

const COLUMN_WIDTHS_KEY = 'oe_boq_column_widths';

function loadColumnWidths(): Record<string, number> {
  try {
    const raw = localStorage.getItem(COLUMN_WIDTHS_KEY);
    if (raw) return JSON.parse(raw);
  } catch {
    // Ignore corrupt data
  }
  return {};
}

function saveColumnWidths(widths: Record<string, number>): void {
  try {
    localStorage.setItem(COLUMN_WIDTHS_KEY, JSON.stringify(widths));
  } catch {
    // Ignore storage errors (quota, etc.)
  }
}

/* ── Clipboard: fields that cannot be pasted into ─────────────────── */

/** Columns that are computed or read-only — paste is suppressed for these. */
const PASTE_PROTECTED_FIELDS = new Set(['total', '_actions', '_drag', '_checkbox', '_expand', '_bim_link', '_bim_qty']);

/** Numeric column fields — pasted text must be parsed to a number. */
const NUMERIC_FIELDS = new Set(['quantity', 'unit_rate']);

/** Outcome of pasting one clipboard cell, so partial failures are not silent. */
type CellPasteOutcome = 'applied' | 'unchanged' | 'blocked' | 'invalid' | 'derived';

/* ── Row selection config ─────────────────────────────────────────── */

/**
 * Selection config for AG Grid, built ONCE at module level on purpose.
 *
 * AG Grid 32 compares grid options by identity, and a new `rowSelection`
 * object counts as a selection-config change even when every field is equal:
 * the grid stops the open cell editor and rebuilds every rendered row. This
 * used to be an inline literal, so each re-render of BOQGrid (a row click, a
 * save, a sibling refetch on the editor page) closed the Unit Rate editor
 * about 200 ms after it opened and swallowed the price being typed, and every
 * save paid for a full redraw of the viewport. Nothing in it depends on props
 * or state, so it must never move back inside the component.
 */
const BOQ_ROW_SELECTION = {
  mode: 'multiRow',
  checkboxes: true,
  headerCheckbox: true,
  selectAll: 'filtered',
  enableClickSelection: false,
  isRowSelectable: (node: { data?: Record<string, unknown> }) =>
    !node.data?._isFooter && !node.data?._isResource && !node.data?._isAddResource,
} as const;

/**
 * Parse a number typed into a free-text field of the grid (manual resource
 * dialog). Same grammar as the cells: `1.234,56`, `1 234,56` and `1,234.56`
 * all read as 1234.56. Unreadable or zero input yields `fallback`, which keeps
 * the `parseFloat(...) || fallback` semantics this replaced.
 */
export function parseTypedAmount(raw: string, fallback: number): number {
  return parseDecimalInput(raw) || fallback;
}

/**
 * Parse a pasted string into a number through the shared paste grammar:
 * currency and unit signs are dropped, then `1 250,00`, `1.234,56`,
 * `1,234.56`, `0,250` and `12'500.50` all read as written. A lone separator
 * before three digits (`1,250`) is decided by the reader's number locale.
 * Returns NaN when the string is not a valid number.
 */
export function parseClipboardNumber(raw: string, locale: string = getNumberLocale()): number {
  return parsePastedNumber(raw, locale).value ?? NaN;
}

/* ── Types ─────────────────────────────────────────────────────────── */

interface FooterRow {
  _isFooter: true;
  _footerType: string;
  id: string;
  description: string;
  total: number;
  ordinal: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  /**
   * Estimate-wide money per resource type (material / labor / equipment),
   * present only on the DIRECT COST row. The M/L/E split columns render
   * these as currency in their footer cell (columnDefs valueGetter).
   */
  _resourceSplitMoney?: Record<string, number>;
}

interface SectionRow {
  _isSection: true;
  _childCount: number;
  _subtotal: number;
  /**
   * Issue #136 — nesting level of this row in the section tree.
   * 0 = top-level. Drives left-indentation so sections-within-sections
   * and their child positions read as a real hierarchy in the grid.
   * Present on section rows AND on the position rows beneath them.
   */
  _depth?: number;
}

interface ResourceRow {
  _isResource: true;
  _parentPositionId: string;
  _resourceIndex: number;
  _resourceName: string;
  _resourceType: string;
  _resourceUnit: string;
  _resourceQty: number;
  _resourceRate: number;
  /** Optional ISO 4217 code for foreign-currency resources (RFC 37 / #93). */
  _resourceCurrency?: string;
  /** Optional resource code (e.g. CWICR id) — used by inline editor. */
  _resourceCode?: string;
  /**
   * Cached CWICR variant catalog for this resource (v2.6.26+).  Populated at
   * apply-time from ``CostItem.metadata_.variants``; absent on legacy rows.
   * Drives the per-resource re-pick pill.
   */
  _resourceAvailableVariants?: Array<Record<string, unknown>>;
  /** Aggregate stats matching ``_resourceAvailableVariants`` for the picker UI. */
  _resourceAvailableVariantStats?: Record<string, unknown>;
  /** Currently-applied variant marker (mirrors the resource's ``variant`` key). */
  _resourceVariant?: { label: string; price: number; index: number };
  /** Auto-default strategy when the user accepted mean / median (no explicit pick). */
  _resourceVariantDefault?: 'mean' | 'median';
  /** Frozen snapshot stamped by the backend; surfaced for hover tooltips. */
  _resourceVariantSnapshot?: Record<string, unknown>;
  /** How the parent's resource quantities were entered (issue #555). */
  _resourceBasis: ResourceQuantityBasis;
  /** This resource's quantity for the whole parent position. */
  _resourceQtyForPosition: number;
  _positionQuantity: number;
  _positionUnit: string;
  id: string;
  // Fields needed for GridRow compatibility
  description: string;
  ordinal: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

interface AddResourceRow {
  _isAddResource: true;
  _parentPositionId: string;
  /** Resources per 1 unit of the position, in base currency. */
  _positionResourceUnitRate: number;
  /** Resources for the whole position, in base currency. */
  _positionResourceTotal: number;
  _resourceBasis: ResourceQuantityBasis;
  _positionQuantity: number;
  _positionUnit: string;
  id: string;
  description: string;
  ordinal: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

/**
 * Synthetic "abstract variant" header row prepended to the resource panel
 * for legacy CWICR position-mode applies. Surfaces the variant catalog
 * (``cost_item_variants``) as a visible, clickable row inside the resource
 * area so the user finds the picker by scanning down — not just by hunting
 * the description-cell V icon. The row is read-only and its only action
 * is to re-open the position-level picker (same as the V icon).
 */
interface VariantHeaderRow {
  _isVariantHeader: true;
  _parentPositionId: string;
  _variantHeaderName: string;
  _variantHeaderChosenLabel: string | null;
  _variantHeaderChosenPrice: number | null;
  _variantHeaderCount: number;
  _variantHeaderCurrency: string;
  /** Position-level quantity — the abstract variant inherits the position's
   *  quantity so the user sees the same volume × variant-price math as on
   *  the position row above (and on every other component resource). */
  _variantHeaderQty: number;
  /** Position-level unit (e.g. "t", "m³"). Needed to render the unit cell
   *  in alignment with the rest of the resource grid. */
  _variantHeaderUnit: string;
  id: string;
  // Fields needed for GridRow compatibility (kept empty / 0).
  description: string;
  ordinal: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

/**
 * Fixed height (px) of the injected inline AI copilot row. Compact by design:
 * enough for the header, a few message bubbles (the list scrolls internally),
 * the quick-prompt chips and the input, without dominating the grid.
 */
const BOQ_COPILOT_ROW_HEIGHT = 380;

/**
 * Synthetic full-width row that hosts the per-position AI copilot inline,
 * injected directly beneath its position while the copilot is open for it.
 * Rendered by ResourceFullWidthRenderer through ``ctx.renderInlineCopilot``.
 */
interface CopilotRow {
  _isCopilot: true;
  _copilotPositionId: string;
  id: string;
  description: string;
  ordinal: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

type GridRow =
  | (Position & Partial<SectionRow>)
  | (FooterRow & Record<string, unknown>)
  | (ResourceRow & Record<string, unknown>)
  | (AddResourceRow & Record<string, unknown>)
  | (VariantHeaderRow & Record<string, unknown>)
  | (CopilotRow & Record<string, unknown>);

export interface ManualResource {
  name: string;
  type: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  /** Optional ISO 4217 code for foreign-currency resources (RFC 37 / #93). */
  currency?: string;
  /** Optional reusable resource code (Issue #133). Persisted on the
   *  resource entry so it stays referenceable for future reuse. */
  code?: string;
}

export interface BOQGridProps {
  positions: Position[];
  onUpdatePosition: (id: string, data: UpdatePositionData, oldData: UpdatePositionData) => void;
  onDeletePosition: (id: string) => void;
  onAddPosition: (sectionId?: string) => void;
  onSelectSuggestion: (positionId: string, item: CostAutocompleteItem) => void;
  onSaveToDatabase: (positionId: string) => void;
  onAddComment?: (positionId: string) => void;
  onFormulaApplied: (positionId: string, formula: string, result: number) => void;
  onReorderSections?: (fromId: string, toId: string) => void;
  onReorderPositions?: (reorderedIds: string[]) => void;
  onDeleteSection?: (sectionId: string) => void;
  collapsedSections: Set<string>;
  onToggleSection: (sectionId: string) => void;
  highlightPositionId?: string;
  currencySymbol: string;
  currencyCode: string;
  /**
   * Optional FX rate template (RFC 37 / #93). Used by per-resource currency
   * picker. Each entry maps a foreign currency to a rate-to-base.
   */
  fxRates?: { currency: string; rate: number; label?: string }[];
  /**
   * Issue #157 — persist an FX rate the estimator types into the resource
   * currency popover straight into the PROJECT ``fx_rates`` so the section
   * subtotal, backend rollup and exports all convert the currency. ``code``
   * is the foreign currency, ``rate`` is "1 unit of code = rate units of
   * base". Wired by BOQEditorPage; omitted ⇒ the popover edit only updates
   * the device-local global store (read-only viewers).
   */
  onUpsertProjectFxRate?: (code: string, rate: number) => void;
  /**
   * ── Display-currency override (Issue #88 follow-up).
   * When set, all monetary aggregates rendered by the grid (per-position
   * total, section subtotals, footer rows) are formatted in `code` using
   * `rate` for conversion. View-only — does NOT alter what the server
   * persists. `null` / undefined ⇒ render in project base currency.
   */
  displayCurrency?: { code: string; rate: number } | null;
  /**
   * Base-currency direct cost of the whole estimate. Passed straight into
   * the grid context so each section header can show its share of the
   * project total as a small "X% of total" chip.
   */
  sectionTotalBasis?: number;
  /**
   * Issue #105 — open-handler for the Project Settings → FX Rates page.
   * Wired by BOQEditorPage to `navigate('/projects/:id/settings#fx-rates')`.
   * When omitted, the warning badge stays a non-clickable info chip.
   */
  onOpenFxRateSettings?: () => void;
  locale: string;
  footerRows: FooterRow[];
  onSelectionChanged?: (selectedIds: string[]) => void;
  /**
   * Issue #139 — the row the user last *interacted with* (clicked a cell
   * in / focused), regardless of checkbox selection. ``rowSelection`` has
   * ``enableClickSelection:false`` (a plain click edits, it does NOT tick
   * the checkbox), so ``onSelectionChanged`` stays empty when the user
   * simply clicks a partida and hits "Add Position". Without this signal
   * the editor fell back to appending at the LAST section instead of
   * inserting directly below the clicked row — the exact #139 symptom.
   * ``null`` clears the anchor (focus left the data rows).
   */
  onActiveRowChange?: (positionId: string | null) => void;
  onRemoveResource?: (positionId: string, resourceIndex: number) => void;
  onUpdateResource?: (positionId: string, resourceIndex: number, field: string, value: number | string) => void;
  onUpdateResourceFields?: (positionId: string, resourceIndex: number, fields: Record<string, number | string>) => void;
  /** Switch how a position's resource quantities are entered (issue #555). */
  onSetResourceBasis?: (positionId: string, basis: ResourceQuantityBasis) => void;
  /** Per-resource custom-field write — stored at
   *  ``parent.metadata.resources[i].metadata.custom_fields[fieldName]`` so a
   *  resource can carry its own supplier / lead time / QC inspector etc. */
  onUpdateResourceCustomField?: (positionId: string, resourceIndex: number, fieldName: string, value: number | string) => void;
  onSaveResourceToCatalog?: (positionId: string, resourceIndex: number) => void;
  /**
   * Save the variant-header synthetic row to the user's catalog under a
   * custom name. The variant header is not in ``metadata.resources`` so the
   * standard ``onSaveResourceToCatalog`` can't reach it — this dedicated
   * handler reads the chosen variant off the position metadata directly.
   */
  onSaveVariantHeaderToCatalog?: (positionId: string, customName: string) => void;
  onOpenCostDbForPosition?: (positionId: string) => void;
  onOpenCatalogForPosition?: (positionId: string) => void;
  /**
   * Open the per-position AI copilot dock for this position. Optional — when
   * omitted the context-menu item is hidden (graceful degrade).
   */
  onOpenAICopilot?: (positionId: string) => void;
  /**
   * Open the price analysis (unit-rate build-up, and the German EFB view of
   * it) for this position. Optional: when omitted the context-menu item is
   * hidden, same graceful degrade as the copilot above.
   */
  onPriceAnalysis?: (positionId: string) => void;
  /**
   * Open proportional scaling of the resource norms under this section.
   * Optional: when omitted the context-menu item is hidden.
   */
  onScaleSection?: (sectionId: string) => void;
  /** Open the default quantity factor dialog of a section. */
  onSetSectionFactor?: (sectionId: string) => void;
  /**
   * Open the position actuals panel: what the estimate said against what has
   * since been budgeted, committed, contracted, installed and issued from the
   * store for this position. Optional, and hidden when omitted, same graceful
   * degrade as the two above. The grid cannot own this one because the
   * endpoint is project scoped and the grid has no project id; the editor page
   * reads it off the loaded BOQ and passes the handler down.
   */
  onShowPositionActuals?: (positionId: string) => void;
  /** Refreshes a position quantity from its linked takeoff measurement. */
  onUpdateFromTakeoff?: (positionId: string) => void;
  /**
   * Open the requisitions and purchase order lines raised for a position
   * (issue #516). Optional and hidden when omitted, like the actuals handler.
   */
  onShowProcurementTrace?: (positionId: string) => void;
  /**
   * Open the take-off sheet for a position: units, length, width, height,
   * subtotals and a total, entered by hand with no drawing and no model.
   * Optional for the same reason as the handler above, so a grid rendered
   * outside the editor page does not have to know about it.
   */
  onShowMeasurement?: (positionId: string) => void;
  /**
   * The project's configured classification standard (e.g. "din276",
   * "sinapi"). Threaded into the grid context so the Code column shows
   * the project's own standard when a row carries more than one.
   */
  classificationStandard?: string;
  /** Norm code and grade columns; set only when the project's country pack declares a norm base. */
  normBase?: { classificationKey: string; gradeField: string } | null;
  /** Project whose market narrows the unit picker and remembers its extra units. */
  projectId?: string | null;
  /** Units system of the project's market; the tenant default when absent. */
  unitsSystem?: UnitsSystem;
  /**
   * Issue #435 - open the provenance control for one line of a variation's
   * bill: which contract line or estimate position it comes from, and
   * whether it adds, removes or modifies that scope. Wired by BOQEditorPage
   * only when the bill belongs to a variation request; omitted on an
   * estimating bill, where the menu entry is not shown.
   */
  onTraceLine?: (positionId: string) => void;
  /**
   * The trace state of each line, keyed by position id, painted as a chip on
   * the ordinal cell. Defined only for a variation bill; a line missing from
   * the map is untraced and paints `variationUntracedBadge`.
   */
  variationTraces?: Record<string, VariationLineTraceBadge>;
  variationUntracedBadge?: VariationLineTraceBadge;
  /**
   * Position id the AI copilot is currently open on. When set (and the
   * position is visible), a full-width copilot row is injected directly under
   * that position. Null/undefined ⇒ no inline copilot row.
   */
  aiCopilotPositionId?: string | null;
  /**
   * Render the inline copilot for a given position id. Supplied by the host so
   * the grid stays decoupled from the copilot component; called from the
   * full-width row renderer. Optional — when omitted no copilot row renders.
   */
  renderInlineCopilot?: (positionId: string) => JSX.Element | null;
  /**
   * Re-pick the variant on an already-added resource row (v2.6.26+).
   * Reads ``available_variants`` cached on the resource entry and PATCHes
   * ``/positions/{id}/resources/{idx}/variant/`` server-side. Optional —
   * when omitted, the row's re-pick pill is hidden (graceful degrade).
   */
  onRepickResourceVariant?: (positionId: string, resourceIndex: number, variantCode: string) => void;
  onAddManualResource?: (positionId: string, resource: ManualResource) => void;
  /**
   * Issue #133 — project-wide resource-code lookup. When the user types a
   * code in the manual-resource form that is already used elsewhere,
   * resolve the existing resource's reusable definition so the form can
   * offer "insert the existing resource" vs "create a new one with
   * another code". Returns ``null`` when the code is free. Optional —
   * when omitted the code is treated as a plain free-text field.
   */
  onLookupResourceByCode?: (code: string) => Promise<ResourceCodeMatch | null>;
  onDuplicatePosition?: (positionId: string) => void;
  /**
   * Issue #127 — reuse an existing project code at a given placement.
   * Prompts for the code and creates a linked instance (own ordinal + own
   * editable quantity). `sectionId` scopes the placement when invoked from
   * a section row.
   */
  onReuseCode?: (sectionId?: string) => void;
  /**
   * Issue #136 — add a child Partida under the given position (deep
   * nesting of partidas-within-partidas). Disabled in the UI once the
   * configurable depth cap is reached.
   */
  onAddChildPosition?: (parentId: string) => void;
  /**
   * Issue #136 — add a sub-section under the given section (deep nesting
   * of sections-within-sections). Disabled at the depth cap.
   */
  onAddSubSection?: (parentSectionId: string) => void;
  /**
   * Issue #136 — server-enforced maximum nesting depth (tiers). The grid
   * disables "add child" / "add sub-section" once a row sits at this
   * depth and shows an i18n tooltip explaining the cap.
   */
  maxNestingDepth?: number;
  /** Issue #127 — open the linked-positions modal for a position. */
  onShowLinks?: (positionId: string) => void;
  /** Issue #127 — detach a position from its shared code (value-preserving). */
  onUnlinkPosition?: (positionId: string) => void;
  /** Feature 1 — open the model→quantity binding panel for a position. */
  onModelLink?: (positionId: string) => void;
  /** Open the project's BIM model to pick elements for a position that has no
   *  model links yet (needs `bimModelId`). Omitted on a locked bill. */
  onLinkFromModel?: (positionId: string) => void;
  /** Issue #592: every quantity link of the bill with its health. */
  quantityLinks?: QuantityLink[];
  /* AI features */
  onSuggestRate?: (positionId: string) => void;
  onClassify?: (positionId: string) => void;
  onCheckAnomalies?: () => void;
  /** Map of position_id → anomaly info, populated from anomaly check */
  anomalyMap?: Map<string, { severity: string; message: string; suggestion: number }>;
  /** Apply the suggested rate from an anomaly to a position */
  onApplyAnomalySuggestion?: (positionId: string, suggestedRate: number) => void;
  /** Save a BOQ position as a reusable assembly */
  onSaveAsAssembly?: (positionId: string) => void;
  /** Save a position as a cost item, refresh its cost item, check its resource composition */
  onSaveAsCostItem?: (positionId: string) => void;
  onRefreshCostItem?: (positionId: string) => void;
  onCheckComposition?: (positionId: string) => void;
  /** Fill an existing position's resources and rate from one of the user's assemblies */
  onInsertAssembly?: (positionId: string) => void;
  /**
   * Issue #292 - capture this position's quantity as a reusable named BOQ
   * variable. The quantity is metric-canonical (the same convention the
   * formula engine and variables share), so it is handed over as-is; the
   * variables dialog seeds a pre-filled row. ``label`` is a human hint
   * (ordinal + description) stored as the variable description.
   */
  onSaveQuantityAsVariable?: (quantity: number, label: string) => void;
  /** Custom column definitions from BOQ metadata */
  customColumns?: import('./grid/columnDefs').CustomColumnDef[];
  /**
   * The bill is locked. The server refuses every write to it, so the grid
   * offers none: no cell editor opens, rows do not drag, and the write actions
   * leave the section header, the resource rows and the row menu. What only
   * reads (collapse, price analysis, links, actuals) stays.
   */
  readOnly?: boolean;
  /**
   * Show the Material/Labor/Equipment % cost-driver split columns (tri-state
   * `columns` position). Toggled from the BOQ toolbar; off by default.
   */
  showResourceSplit?: boolean;
  /** Show the compact inline split pill (tri-state `pill` position). */
  showResourceSplitPill?: boolean;
  /** Show the read-only cost allocation column. */
  showCostAllocation?: boolean;
  /** Allocation of every costed position, keyed by position id. */
  costAllocations?: Map<string, import('@/features/costmodel/structureApi').PositionAllocation>;
  /** Opens the allocation drawer for a position (cost allocation cell click). */
  onOpenCostAllocation?: (positionId: string) => void;
  /** Show the read-only drawing reference column. */
  showDrawingRefs?: boolean;
  /** The bill's default quantity factor (`metadata.quantity_factor`). */
  boqQuantityFactor?: string | null;
  /** Drawing references of the bill's positions, keyed by position id. */
  drawingRefs?: Map<string, import('./drawingRefsApi').PositionDrawingRefs>;
  onOpenDrawingRef?: (ref: import('./drawingRefsApi').DrawingRef) => void;
  onCompareDrawingRef?: (ref: import('./drawingRefsApi').DrawingRef) => void;
  onOpenDrawingRefs?: (positionId: string) => void;
  /** Open "where this line comes from" for a line priced from a model. */
  onOpenProvenance?: (positionId: string) => void;
  /** A position's image was uploaded, replaced or removed; refetch the bill. */
  onPositionImageChanged?: (position: Position) => void;
  /**
   * BOQ-scoped named variables ($GFA, $LABOR_RATE, …). Used by `calculated`
   * custom columns; safe to omit when no calculated columns are defined.
   */
  boqVariables?: import('./api').BOQVariable[];
  /** First ready BIM model ID for the project (used for mini 3D preview in ordinal badge). */
  bimModelId?: string | null;
  /** Highlight linked BIM elements in the 3D viewer (triggered from ordinal badge click). */
  onHighlightBIMElements?: (elementIds: string[]) => void;
  /**
   * Report how many positions can show resources and how many currently do, so
   * the toolbar toggle can label itself and disable when there is nothing to
   * open. Fires on mount and on every change to either number.
   */
  onResourceExpansionChange?: (state: ResourceExpansionState) => void;
}

/** Imperative handle exposed by BOQGrid for external control (e.g. clearing selection). */
export interface BOQGridHandle {
  clearSelection: () => void;
  /**
   * Scroll the grid to a position or section row and flash it. Re-callable
   * (an outline jump may target the same row twice in a row), unlike the
   * `highlightPositionId` prop which only fires when its value changes. No-op
   * when the row is not in the current model (e.g. filtered out, or the grid
   * has not loaded yet). Returns whether the row was found, so a caller that
   * arrives before the rows do can try again.
   */
  scrollToPosition: (positionId: string) => boolean;
  /**
   * Open a freshly-added leaf partida directly in inline edit on its
   * Description cell, so the user types straight away instead of hunting
   * for a cell to click ("Click any cell to edit" UX gap). Polls briefly
   * because the row only materialises after the post-add refetch; a no-op
   * for sections, collapsed/missing rows, or once the retry budget is
   * spent (graceful fall-back to the previous click-to-edit behaviour).
   */
  beginEditDescription: (positionId: string) => void;
  /**
   * Open or close the resource sub-rows of every position that has any, in one
   * step - the toolbar's show/hide-all-resources toggle.
   *
   * Kept imperative rather than lifting ``expandedPositions`` to the page: the
   * chevron only repaints because of an effect keyed on that state (see the
   * note above it), ``openVariantPickerFor`` writes to it internally, and seven
   * call sites read it back through the grid ``context``. A ref call leaves all
   * of that untouched and still routes through the same setState, so the
   * repaint effect fires for a bulk change exactly as it does for one row.
   */
  setAllResourcesExpanded: (expanded: boolean) => void;
  /** Open the Kurztext / Langtext editor on the focused row (Alt+L).
   *  Returns false when no position or section row has focus. */
  openTextEditorForFocused: () => boolean;
}

/* ── Component ─────────────────────────────────────────────────────── */

/** Stable stand-in for "no positions" so memo deps do not see a new array. */
const NO_POSITIONS: Position[] = [];

const BOQGrid = forwardRef<BOQGridHandle, BOQGridProps>(function BOQGrid({
  positions,
  onUpdatePosition,
  onDeletePosition,
  onAddPosition,
  readOnly = false,
  onSelectSuggestion: _onSelectSuggestion,
  onSaveToDatabase,
  onAddComment,
  onFormulaApplied,
  onReorderSections,
  onReorderPositions,
  onDeleteSection,
  collapsedSections,
  onToggleSection,
  highlightPositionId,
  currencySymbol,
  currencyCode,
  fxRates,
  onUpsertProjectFxRate,
  displayCurrency: displayCurrencyProp,
  sectionTotalBasis,
  onOpenFxRateSettings,
  locale,
  footerRows,
  onSelectionChanged,
  onActiveRowChange,
  onRemoveResource,
  onUpdateResource,
  onUpdateResourceFields,
  onSetResourceBasis,
  onUpdateResourceCustomField,
  onSaveResourceToCatalog,
  onSaveVariantHeaderToCatalog,
  onOpenCostDbForPosition,
  onOpenCatalogForPosition,
  onOpenAICopilot,
  onPriceAnalysis,
  onScaleSection,
  onSetSectionFactor,
  onShowPositionActuals,
  onUpdateFromTakeoff,
  onShowProcurementTrace,
  onShowMeasurement,
  classificationStandard,
  normBase,
  projectId,
  unitsSystem,
  onTraceLine,
  variationTraces,
  variationUntracedBadge,
  aiCopilotPositionId,
  renderInlineCopilot,
  onRepickResourceVariant,
  onAddManualResource,
  onLookupResourceByCode,
  onDuplicatePosition,
  onReuseCode,
  onSaveQuantityAsVariable,
  onAddChildPosition,
  onAddSubSection,
  maxNestingDepth = DEFAULT_MAX_NESTING_DEPTH,
  onShowLinks,
  onUnlinkPosition,
  onModelLink,
  onLinkFromModel,
  quantityLinks,
  onSuggestRate,
  onClassify,
  // onCheckAnomalies is consumed by BOQToolbar, not directly by the grid
  anomalyMap,
  onApplyAnomalySuggestion,
  onSaveAsAssembly,
  onSaveAsCostItem,
  onRefreshCostItem,
  onCheckComposition,
  onInsertAssembly,
  customColumns,
  showResourceSplit,
  showResourceSplitPill,
  showCostAllocation,
  costAllocations,
  onOpenCostAllocation,
  showDrawingRefs,
  boqQuantityFactor = null,
  drawingRefs,
  onOpenDrawingRef,
  onCompareDrawingRef,
  onOpenDrawingRefs,
  onOpenProvenance,
  onPositionImageChanged,
  boqVariables,
  bimModelId,
  onHighlightBIMElements,
  onResourceExpansionChange,
}, ref) {
  const { t, i18n } = useTranslation();
  // Deleting a section or a position is `boq.delete` on the server, a rank
  // above the `boq.update` that editing needs. A role below it is not offered
  // the controls at all rather than shown a button the server will refuse.
  const canDelete = useHasPermission('boq.delete');
  // `t` is a fresh function on every render which would invalidate the
  // `columnDefs` useMemo every render and force AG Grid to rebuild its
  // column model (resets sort, width, pinning state). Mirror the latest
  // `t` into a ref and key the memo on the actual language string instead
  // — v4.3 audit (BOQGrid column-defs thrash).
  const tRef = useRef(t);
  tRef.current = t;
  // The caller may build the display-currency override inline, a new object
  // on every render with the same code and rate. It feeds the column defs, so
  // key it on its two values or every parent render rebuilds every column.
  const displayCurrencyCode = displayCurrencyProp?.code;
  const displayCurrencyRate = displayCurrencyProp?.rate;
  const displayCurrency = useMemo(
    () =>
      displayCurrencyCode !== undefined && displayCurrencyRate !== undefined
        ? { code: displayCurrencyCode, rate: displayCurrencyRate }
        : null,
    [displayCurrencyCode, displayCurrencyRate],
  );
  const navigate = useNavigate();
  const gridRef = useRef<AgGridReact>(null);
  const gridApiRef = useRef<GridApi | null>(null);
  const gridWrapperRef = useRef<HTMLDivElement>(null);
  const addToast = useToastStore((s) => s.addToast);

  // Description density (compact / comfortable / tall) drives how many lines a
  // position's description renders at rest, so a one-line Kurztext can become a
  // full multi-line Langtext view. A ref keeps getRowHeight's identity stable
  // while still reading the live value; an effect re-measures the rows and
  // repaints the description column whenever the toolbar toggle changes it.
  const descDensity = useBoqDescDensityStore((s) => s.density);
  const descDensityRef = useRef(descDensity);
  descDensityRef.current = descDensity;
  // The interface density (Settings > General > Style) also trims the position rows.
  const tightRows = useAppearanceStore((s) => s.effective.density === 'compact');
  const tightRowsRef = useRef(tightRows);
  tightRowsRef.current = tightRows;
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.resetRowHeights();
    api.refreshCells({ columns: ['description'], force: true });
  }, [descDensity, tightRows]);

  // Issue #435: the trace chip on the ordinal cell reads the map through the
  // grid context, and AG Grid does not repaint a cell because the context
  // changed. Saving a trace refetches the map; this is what makes the chip
  // follow it.
  useEffect(() => {
    gridApiRef.current?.refreshCells({ columns: ['ordinal'], force: true });
  }, [variationTraces, variationUntracedBadge]);

  // Track all setTimeout(..., 0) handles scheduled to refresh AG Grid cells
  // after a state change (toggle resources, open variant picker, position
  // variant picker). If the component unmounts mid-flight the callback would
  // still fire and call gridApiRef.current.refreshCells on a torn-down grid,
  // which produces silent errors in long-lived sessions. Clearing them in a
  // cleanup effect closes that window.
  const pendingGridRefreshesRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());
  const scheduleGridRefresh = useCallback(
    (columns: string[]) => {
      const id = setTimeout(() => {
        pendingGridRefreshesRef.current.delete(id);
        gridApiRef.current?.stopEditing();
        gridApiRef.current?.refreshCells({ columns, force: true });
      }, 0);
      pendingGridRefreshesRef.current.add(id);
    },
    [],
  );
  useEffect(() => {
    return () => {
      pendingGridRefreshesRef.current.forEach((id) => clearTimeout(id));
      pendingGridRefreshesRef.current.clear();
    };
  }, []);

  /* ── Collaboration locks (layer 1) ───────────────────────────────
   * Per-row soft lock state: positionId -> held lock object.  We
   * acquire on onCellEditingStarted and release on
   * onCellEditingStopped.  A 409 triggers a toast and cancels the
   * in-flight edit.  All lock failures degrade silently so a broken
   * collab service never blocks editing.
   */
  const rowLockMapRef = useRef<Map<string, CollabLock>>(new Map());
  const rowLockPendingRef = useRef<Set<string>>(new Set());
  // Tracks positions whose edit stopped while the acquire was still
  // in-flight.  The .then() callback checks this set and releases
  // immediately instead of storing the lock in rowLockMapRef.
  const rowLockCancelledRef = useRef<Set<string>>(new Set());

  const releaseRowLock = useCallback((positionId: string) => {
    const held = rowLockMapRef.current.get(positionId);
    if (held !== undefined) {
      rowLockMapRef.current.delete(positionId);
      // Fire-and-forget — unmount / row-leave must not await a network call.
      releaseCollabLock(held.id).catch(() => undefined);
      return;
    }
    // If the acquire is still pending, mark for release-on-resolve so
    // the lock does not leak until TTL expiry.
    if (rowLockPendingRef.current.has(positionId)) {
      rowLockCancelledRef.current.add(positionId);
    }
  }, []);

  // Release every held row lock on unmount.
  useEffect(() => {
    const mapRef = rowLockMapRef.current;
    return () => {
      for (const lock of mapRef.values()) {
        releaseCollabLock(lock.id).catch(() => undefined);
      }
      mapRef.clear();
    };
  }, []);

  /* ── Context menu state ──────────────────────────────────────────── */
  interface ContextMenuState {
    x: number;
    y: number;
    type: ContextMenuTarget;
    data: Record<string, unknown>;
  }
  const [contextMenu, setContextMenu] = useState<ContextMenuState | null>(null);

  const showContextMenu = useCallback(
    (e: React.MouseEvent, type: ContextMenuTarget, data: Record<string, unknown>) => {
      e.preventDefault();
      // Enter or Space on a "(...)" button is a click with detail 0 and no
      // pointer position (clientX/Y 0), which opened the menu in the screen's
      // top-left corner. Anchor that case under the button that was pressed.
      let { clientX, clientY } = e;
      if (e.detail === 0 && e.currentTarget instanceof Element) {
        const rect = e.currentTarget.getBoundingClientRect();
        clientX = rect.left;
        clientY = rect.bottom;
      }
      // Position adjusted to not overflow viewport
      const x = Math.min(clientX, window.innerWidth - 220);
      const y = Math.min(clientY, window.innerHeight - 300);
      setContextMenu({ x, y, type, data });
    },
    [],
  );

  const closeContextMenu = useCallback(() => setContextMenu(null), []);

  /* ── Issue #136: depth helpers for the deep-nesting cap ──────────────
   * ``rowTier`` is 1-based (a top-level row is tier 1). Adding a CHILD
   * makes it ``rowTier + 1``; the action is disabled once that would
   * exceed ``maxNestingDepth`` so the UI never lets the user attempt a
   * placement the backend would reject (and shows a tooltip explaining
   * the cap). Single source of truth for the limit: the server. */
  const posDepthMap = useMemo(() => {
    const m = new Map<string, Position>();
    for (const p of positions) m.set(p.id, p);
    return m;
  }, [positions]);

  const rowTier = useCallback(
    (rowId: string): number => {
      const p = posDepthMap.get(rowId);
      if (!p) return 1;
      // getPositionDepth is 0-based ancestor count → +1 for 1-based tier.
      return getPositionDepth(p, posDepthMap) + 1;
    },
    [posDepthMap],
  );

  /** True when a child added under ``rowId`` would breach the cap. */
  const childWouldExceedCap = useCallback(
    (rowId: string): boolean => rowTier(rowId) + 1 > maxNestingDepth,
    [rowTier, maxNestingDepth],
  );

  const depthCapTooltip = t('boq.max_depth_reached_tooltip', {
    defaultValue:
      'Maximum nesting depth of {{max}} levels reached - flatten the structure or use fewer sub-levels.',
    max: maxNestingDepth,
  });

  /* ── Manual resource dialog state ────────────────────────────────── */
  interface ManualResourceDialogState {
    positionId: string;
    name: string;
    type: string;
    unit: string;
    quantity: string;
    unitRate: string;
    /** ISO 4217 — empty string = use project base currency. */
    currency: string;
    /** Issue #133 — reusable resource code; empty = no code. */
    code: string;
    /** Set while the project-wide code lookup is in flight. */
    checkingCode?: boolean;
    /** Set when the typed code is already used — drives the
     *  insert-existing vs change-code prompt instead of submitting. */
    collision?: ResourceCodeMatch | null;
  }
  const [manualResourceDialog, setManualResourceDialog] = useState<ManualResourceDialogState | null>(null);
  const manualResNameRef = useRef<HTMLInputElement>(null);
  const manualResCodeRef = useRef<HTMLInputElement>(null);

  /* ── Expanded resource positions ─────────────────────────────────── */
  const [expandedPositions, setExpandedPositions] = useState<Set<string>>(new Set());
  const expandedPositionsRef = useRef(expandedPositions);
  expandedPositionsRef.current = expandedPositions;

  /* ── Langtext: per-section unfold and the text editor panel ───────── */
  const [expandedSectionTexts, setExpandedSectionTexts] = useState<Set<string>>(new Set());
  const expandedSectionTextsRef = useRef(expandedSectionTexts);
  expandedSectionTextsRef.current = expandedSectionTexts;
  const toggleSectionText = useCallback((sectionId: string) => {
    setExpandedSectionTexts((prev) => {
      const next = new Set(prev);
      if (next.has(sectionId)) next.delete(sectionId);
      else next.add(sectionId);
      return next;
    });
  }, []);
  const [textEditor, setTextEditor] = useState<{ id: string; focus: 'short' | 'long' } | null>(null);
  const openTextEditor = useCallback((rowId: string, focus: 'short' | 'long' = 'long') => {
    gridApiRef.current?.stopEditing(true);
    setTextEditor({ id: rowId, focus });
  }, []);
  // Re-measure rows when a row or a section unfolds or folds its Langtext.
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.resetRowHeights();
    const sectionNodes: IRowNode[] = [];
    api.forEachNode((n) => {
      if ((n.data as { _isSection?: boolean } | undefined)?._isSection) sectionNodes.push(n);
    });
    if (sectionNodes.length > 0) api.redrawRows({ rowNodes: sectionNodes });
  }, [expandedPositions, expandedSectionTexts]);

  /** True while an invalid ordinal edit is being reverted in place, so the
   *  re-entrant cellValueChanged event is ignored (not persisted/undoable). */
  const revertingOrdinalRef = useRef(false);

  const toggleResources = useCallback((positionId: string) => {
    // Stop any active cell editing to prevent ordinal cell staying in edit mode
    gridApiRef.current?.stopEditing();

    setExpandedPositions((prev) => {
      const next = new Set(prev);
      if (next.has(positionId)) {
        next.delete(positionId);
      } else {
        next.add(positionId);
      }
      return next;
    });
    // The chevron + per-position rollup cells repaint via the effect keyed on
    // ``expandedPositions`` (defined below). Refreshing here with a detached
    // setTimeout used to race the ag-grid-react wrapper's prop-apply pass and
    // left the first click looking like a no-op — see that effect's note.
  }, []);

  /* ── Variant-picker auto-open signal ──────────────────────────────
   *  Triggered by the position-description "V" icon.  We ensure the
   *  position's resource panel is expanded, then stash a one-shot
   *  signal that the matching ``EditableResourceRow`` consumes in a
   *  mount effect to pop its VariantPicker open. The row clears the
   *  signal after consuming so it never re-fires on a re-render. */
  const [openVariantPickerSignal, setOpenVariantPickerSignal] = useState<{
    positionId: string;
    resourceIdx: number;
  } | null>(null);

  const openVariantPickerFor = useCallback(
    (positionId: string, resourceIdx: number) => {
      setExpandedPositions((prev) => {
        if (prev.has(positionId)) return prev;
        const next = new Set(prev);
        next.add(positionId);
        return next;
      });
      setOpenVariantPickerSignal({ positionId, resourceIdx });
      // Same refresh-cells dance as toggleResources so the new resource
      // rows mount on the next tick — the row's mount-time effect then
      // sees the signal and opens the picker.
      scheduleGridRefresh(['ordinal', '_expand', 'description', 'quantity', 'unit_rate', 'total']);
    },
    [scheduleGridRefresh],
  );

  const clearOpenVariantPicker = useCallback(() => setOpenVariantPickerSignal(null), []);

  /* ── Position-level variant picker ────────────────────────────────
   *  Legacy CWICR position-mode applies stash the variant catalog on
   *  ``position.metadata.cost_item_variants`` (no per-resource cache).
   *  When the user clicks the description "V" icon for such a position,
   *  we render a portal-anchored ``VariantPicker`` directly here against
   *  those catalog entries; ``onApply`` updates the position's
   *  ``unit_rate`` and ``metadata.variant`` via ``onUpdatePosition``. */
  const [positionVariantPicker, setPositionVariantPicker] = useState<{
    positionId: string;
    anchorEl: HTMLElement | null;
  } | null>(null);

  /** Per-position currency dialog (multi-currency BOQ). Lets the user set
   *  ``metadata.currency`` on a leaf position directly — the only entry
   *  point for positions that carry no resources (resource-driven rows set
   *  currency per resource via the inline combobox). Empty code ⇒ reset to
   *  project base currency (drops ``metadata.currency``). */
  const [positionCurrencyDialog, setPositionCurrencyDialog] = useState<{
    positionId: string;
    code: string;
  } | null>(null);

  const commitPositionCurrency = useCallback(() => {
    const dlg = positionCurrencyDialog;
    if (!dlg) return;
    if (readOnly) {
      setPositionCurrencyDialog(null);
      return;
    }
    const pos = positions.find((p) => p.id === dlg.positionId);
    if (!pos) {
      setPositionCurrencyDialog(null);
      return;
    }
    const oldMeta = (pos.metadata ?? {}) as Record<string, unknown>;
    const newMeta: Record<string, unknown> = { ...oldMeta };
    const code = dlg.code.trim().toUpperCase();
    // Empty / base currency ⇒ remove the override so the position falls back
    // to the project base currency (keeps metadata clean, matches the
    // backend ``_position_currency`` fallback contract).
    if (!code || code === currencyCode.trim().toUpperCase()) {
      delete (newMeta as { currency?: unknown }).currency;
    } else {
      newMeta.currency = code;
    }
    onUpdatePosition?.(
      pos.id,
      { metadata: newMeta } as UpdatePositionData,
      { metadata: oldMeta } as UpdatePositionData,
    );
    setPositionCurrencyDialog(null);
    scheduleGridRefresh(['unit_rate', 'total']);
  }, [positionCurrencyDialog, positions, onUpdatePosition, currencyCode, scheduleGridRefresh, readOnly]);

  const openPositionVariantPicker = useCallback(
    (positionId: string, anchorEl: HTMLElement | null) => {
      // Also expand the resource panel so the synthetic variant-header row
      // becomes visible alongside the popover. Mirrors the resource-level V
      // flow for a consistent "click V → see variant + resources" feel.
      setExpandedPositions((prev) => {
        if (prev.has(positionId)) return prev;
        const next = new Set(prev);
        next.add(positionId);
        return next;
      });
      setPositionVariantPicker({ positionId, anchorEl });
      scheduleGridRefresh(['ordinal', '_expand', 'description', 'quantity', 'unit_rate', 'total']);
    },
    [scheduleGridRefresh],
  );

  const closePositionVariantPicker = useCallback(
    () => setPositionVariantPicker(null),
    [],
  );

  /** Applies a chosen variant to the OPEN position-level picker target.
   *  Mirrors the resource-level repick contract but writes to the
   *  position itself: ``unit_rate`` ← variant.price, ``metadata.variant``
   *  ← chosen marker. ``variant_default`` is dropped on an explicit pick
   *  so the position-level pill reflects the deliberate choice. */
  const applyPositionVariant = useCallback(
    (chosen: CostVariant) => {
      const target = positionVariantPicker;
      if (!target) return;
      const pos = positions.find((p) => p.id === target.positionId);
      if (!pos) {
        setPositionVariantPicker(null);
        return;
      }
      const oldMeta = (pos.metadata ?? {}) as Record<string, unknown>;
      const newMeta: Record<string, unknown> = {
        ...oldMeta,
        variant: { label: chosen.label, price: chosen.price, index: chosen.index },
      };
      delete (newMeta as { variant_default?: unknown }).variant_default;
      onUpdatePosition?.(
        pos.id,
        { unit_rate: chosen.price, metadata: newMeta } as UpdatePositionData,
        pos as unknown as Record<string, unknown>,
      );
      setPositionVariantPicker(null);
    },
    [positionVariantPicker, positions, onUpdatePosition],
  );

  /** Patch the parent position behind a variant-header synthetic row.
   *
   *  Variant qty/price edits land on ``metadata.variant`` AND materialize
   *  a corresponding entry in ``metadata.resources[]`` so the variant
   *  contributes to the position's unit_rate (sum-of-resources) the same
   *  way every other resource does. Per spec, a variant resource is exactly
   *  the same kind of resource as any other. After the first edit
   *  the synthetic header is suppressed (``hasResourceLevelVariants``
   *  branch) and the variant renders as a regular resource line with its
   *  own re-pick pill. */
  const onUpdateVariantHeader = useCallback(
    (positionId: string, fields: { quantity?: number; unit_rate?: number }) => {
      const pos = positions.find((p) => p.id === positionId);
      if (!pos) return;
      if (fields.quantity == null && fields.unit_rate == null) return;

      const oldMeta = (pos.metadata ?? {}) as Record<string, unknown>;
      const oldVariant = (oldMeta.variant ?? {}) as Record<string, unknown>;
      const newVariant: Record<string, unknown> = { ...oldVariant };

      if (fields.quantity != null) newVariant.quantity = fields.quantity;
      if (fields.unit_rate != null) newVariant.price = fields.unit_rate;
      if (typeof newVariant.label !== 'string') newVariant.label = 'manual';
      if (typeof newVariant.index !== 'number') newVariant.index = -1;

      // Materialize / update the variant as a real entry in resources[].
      const oldResources = ((oldMeta.resources as Array<Record<string, unknown>>) ?? []).slice();
      const variantsList = oldMeta.cost_item_variants as
        | Array<Record<string, unknown>> | undefined;
      const variantStats = oldMeta.cost_item_variant_stats as
        | { common_start?: string; unit?: string; unit_localized?: string } | undefined;

      // Identify the existing variant resource by the variant marker, NOT
      // by code/name (the chosen variant label changes between picks). We
      // only treat a row as "the variant" when it currently carries either
      // ``variant`` or ``available_variants`` cached on it.
      const variantResIdx = oldResources.findIndex(
        (r) => Boolean(r?.variant) || Boolean(r?.available_variants),
      );

      const variantQty =
        typeof newVariant.quantity === 'number' ? (newVariant.quantity as number) : 1;
      const variantRate =
        typeof newVariant.price === 'number' ? (newVariant.price as number) : 0;
      const commonStart = (variantStats?.common_start || '').trim();
      const variantLabel = String(newVariant.label || '').trim();
      const composedName = [commonStart, variantLabel].filter(Boolean).join(' ').trim()
        || (pos.description || 'Variant');

      const variantResource: Record<string, unknown> = {
        name: composedName,
        code: (oldMeta.cost_item_code as string) || '',
        type: 'material',
        unit: (variantStats?.unit_localized || variantStats?.unit || pos.unit || 'pcs').trim(),
        quantity: variantQty,
        unit_rate: variantRate,
        total: Math.round(variantQty * variantRate * 100) / 100,
        variant: {
          label: newVariant.label,
          price: variantRate,
          index: newVariant.index,
        },
        available_variants: variantsList,
        available_variant_stats: variantStats,
      };

      if (variantResIdx >= 0) {
        oldResources[variantResIdx] = { ...oldResources[variantResIdx], ...variantResource };
      } else {
        oldResources.push(variantResource);
      }

      // Recompute position unit_rate as Σ(resource.qty × resource.rate) —
      // same convention the backend uses (boq/service.py::update_position
      // with triggered_by_resources). Keeps the displayed total consistent
      // with the resource panel before the server roundtrip.
      const newUnitRate = oldResources.reduce(
        (sum, r) => sum + ((r.quantity as number) ?? 0) * ((r.unit_rate as number) ?? 0),
        0,
      );
      const newUnitRateRounded = Math.round(newUnitRate * 10000) / 10000;

      const newMeta: Record<string, unknown> = {
        ...oldMeta,
        variant: newVariant,
        resources: oldResources,
      };
      if ('variant_default' in newMeta) {
        delete newMeta.variant_default;
      }

      onUpdatePosition?.(
        pos.id,
        { metadata: newMeta, unit_rate: newUnitRateRounded },
        pos as unknown as Record<string, unknown>,
      );
    },
    [positions, onUpdatePosition],
  );

  /* ── Which positions can show resources ────────────────────────── */

  const expandableResourceIds = useMemo(
    () => expandableResourcePositionIds(positions),
    [positions],
  );
  // Read by the imperative handle below, which is built once (deps `[]`) and
  // would otherwise capture the FIRST render's positions and expand a stale
  // set forever. Assigned during render so it is current before any handler
  // can fire.
  const expandableResourceIdsRef = useRef<string[]>(expandableResourceIds);
  expandableResourceIdsRef.current = expandableResourceIds;

  /* ── Imperative handle for parent components ───────────────────── */
  useImperativeHandle(ref, () => ({
    openTextEditorForFocused: () => {
      const api = gridApiRef.current;
      const cell = api?.getFocusedCell();
      if (!api || !cell) return false;
      const d = api.getDisplayedRowAtIndex(cell.rowIndex)?.data as Record<string, unknown> | undefined;
      if (!d || typeof d.id !== 'string' || d._isFooter || d._isResource || d._isAddResource || d._isVariantHeader || d._isCopilot) {
        return false;
      }
      openTextEditor(d.id, 'long');
      return true;
    },
    setAllResourcesExpanded: (expanded: boolean) => {
      // Mirrors toggleResources: an open editor left behind by a bulk
      // expansion keeps its cell in edit mode over rows that just moved.
      gridApiRef.current?.stopEditing();
      setExpandedPositions((prev) => {
        if (!expanded) return prev.size === 0 ? prev : new Set<string>();
        const ids = expandableResourceIdsRef.current;
        if (ids.length === 0) return prev;
        if (ids.every((id) => prev.has(id))) return prev;
        // Union rather than replace: an id can be in `prev` without being
        // expandable right now (its resources were just deleted). Dropping it
        // here would fight the chevron rather than agree with it, and the
        // returned identity change is what drives the repaint effect.
        return new Set([...prev, ...ids]);
      });
    },
    clearSelection: () => {
      gridApiRef.current?.deselectAll();
    },
    scrollToPosition: (positionId: string) => {
      const api = gridApiRef.current;
      if (!api) return false;
      const node = api.getRowNode(positionId);
      if (!node) return false;
      api.ensureNodeVisible(node, 'middle');
      api.flashCells({ rowNodes: [node] });
      return true;
    },
    beginEditDescription: (positionId: string) => {
      // Open a freshly-added leaf row directly in inline edit on its
      // Description cell. Two-phase, because:
      //  • the row only exists after the post-add refetch (poll for it);
      //  • AG Grid won't edit a row that is virtualised out of the DOM,
      //    so we must ensureNodeVisible, let the scroll/render settle on
      //    a later tick, THEN startEditingCell (calling it synchronously
      //    after ensureNodeVisible is a silent no-op — getEditingCells()
      //    stays empty);
      //  • `stopEditingWhenCellsLoseFocus` is on, so DOM focus still
      //    sitting on the "Add" button tears a fresh editor down — pull
      //    focus into the editor input once it has mounted.
      let attempts = 0;
      const MAX = 30;
      const step = (): void => {
        if (attempts++ > MAX) return; // give up → click-to-edit fallback
        const api = gridApiRef.current;
        if (!api) { window.setTimeout(step, 150); return; }
        // Always RE-RESOLVE by id: invalidateAll() can trigger a second
        // refetch that rebuilds the row model, so any rowIndex captured
        // on an earlier tick is stale and startEditingCell would no-op.
        const node = api.getRowNode(positionId);
        const rowIndex = node?.rowIndex;
        if (
          !node ||
          typeof rowIndex !== 'number' ||
          rowIndex < 0 ||
          node.data?._isSection ||
          node.data?._isFooter
        ) {
          window.setTimeout(step, 150);
          return;
        }
        // Edit only succeeds once the row is actually rendered into the
        // DOM (AG Grid virtualises far rows). Ensure it is visible, then
        // confirm the cell element exists before starting the editor.
        api.ensureNodeVisible(node, 'middle');
        const cell = document.querySelector(
          `.ag-row[row-id="${positionId}"] .ag-cell[col-id="description"]`,
        );
        if (!cell) { window.setTimeout(step, 120); return; }
        api.setFocusedCell(rowIndex, 'description');
        api.startEditingCell({ rowIndex, colKey: 'description' });
        if (api.getEditingCells().length === 0) {
          // Still mid-scroll/rebuild — retry the whole cycle.
          window.setTimeout(step, 150);
          return;
        }
        // `stopEditingWhenCellsLoseFocus` is on: focus still on the
        // toast / "Add" button would tear the fresh editor down — pull
        // focus into the editor input once it has mounted.
        window.requestAnimationFrame(() => {
          const editor = document.querySelector<HTMLInputElement | HTMLTextAreaElement>(
            '.ag-cell.ag-cell-inline-editing input, .ag-cell.ag-cell-inline-editing textarea',
          );
          if (editor) {
            editor.focus();
            editor.select?.();
          }
        });
      };
      step();
    },
  }), []);

  const fmt = useMemo(
    () =>
      new Intl.NumberFormat(locale || getNumberLocale(), {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }),
    [locale],
  );

  // Issue #285: the measurement-system-aware quantity API. Threaded onto the
  // grid context + column defs so every Qty / Unit / Unit-rate cell DISPLAYS
  // in the user's system (rate shown reciprocally so the line reconciles)
  // while STORAGE stays metric-canonical (the value parsers / inline-editor
  // commit handlers convert each edit back to metric). Memoised by the hook
  // on the ``measurementSystem`` preference, so its identity only changes
  // when the user flips metric <-> imperial.
  const displayQuantity = useDisplayQuantity();

  // Issue #292: project the BOQ-scoped variables into the formula engine's
  // FormulaVariable shape (UPPER_SNAKE keyed), memoised on the raw prop so its
  // identity is stable across renders. Shared by the calculated-column defs
  // AND the Quantity formula cell editor (threaded through gridContext) so
  // $GFA-style references resolve when the user types them into a quantity
  // cell, not just in calculated columns.
  const boqVariablesMap = useMemo(() => {
    const m = new Map<string, FormulaVariable>();
    if (boqVariables) {
      for (const v of boqVariables) {
        m.set(v.name.toUpperCase(), { type: v.type, value: v.value });
      }
    }
    return m;
  }, [boqVariables]);

  /* ── Context for column formatters + section group + resources + actions */
  // Issue #592: quantity links of the bill and their health, for the section
  // chips and warning triangles (fetched by the editor page).
  const gridBoqId = positions[0]?.boq_id;
  const boqQuantityLinks = quantityLinks;
  const quantityLinksByPosition = useMemo(() => {
    const out = new Map<string, QuantityLink[]>();
    for (const link of boqQuantityLinks ?? []) {
      const list = out.get(link.position_id) ?? [];
      list.push(link);
      out.set(link.position_id, list);
    }
    return out;
  }, [boqQuantityLinks]);
  const quantityLinkWarnings = useMemo(
    () => warningsByPosition(positions, boqQuantityLinks ?? []),
    [positions, boqQuantityLinks],
  );

  const showGroupImages = groupImageDisplayPref.use();
  const groupImages = useMemo(() => groupImageMap(positions), [positions]);

  const gridContext = useMemo(
    () => ({
      currencySymbol,
      currencyCode,
      fxRates: fxRates ?? [],
      onUpsertProjectFxRate,
      // Issue #88 — display-currency view-only override. The
      // `totalFormatter` in columnDefs reads this and reformats every
      // aggregate (footer rows, section subtotals, per-position totals)
      // through the configured rate. Null when the user is on base.
      displayCurrency: displayCurrency ?? null,
      onOpenFxRateSettings,
      // The tri-state resource-split button drives the grid: `columns` shows
      // the dedicated % columns, `pill` shows the inline split badge in the
      // description cell, `off` shows neither. At most one flag is true.
      showResourceSplit: showResourceSplit ?? false,
      showResourceSplitPill: showResourceSplitPill ?? false,
      showCostAllocation: showCostAllocation ?? false,
      costAllocations,
      onOpenCostAllocation,
      drawingRefs,
      onOpenDrawingRef,
      onCompareDrawingRef,
      onOpenDrawingRefs,
      onPositionImageChanged,
      groupImages,
      showGroupImages,
      locale,
      fmt,
      t,
      classificationStandard,
      collapsedSections,
      onToggleSection,
      onAddPosition,
      onAddSubSection,
      onSetSectionFactor,
      expandedPositions,
      onToggleResources: toggleResources,
      onRemoveResource: onRemoveResource ?? (() => {}),
      onUpdateResource: onUpdateResource ?? (() => {}),
      onUpdateResourceFields,
      onSetResourceBasis,
      onSaveResourceToCatalog: onSaveResourceToCatalog ?? (() => {}),
      onSaveVariantHeaderToCatalog,
      onOpenCostDbForPosition: onOpenCostDbForPosition ?? (() => {}),
      onOpenCatalogForPosition: onOpenCatalogForPosition ?? (() => {}),
      onRepickResourceVariant,
      openVariantPickerFor: openVariantPickerSignal,
      onClearOpenVariantPicker: clearOpenVariantPicker,
      onOpenVariantPickerFor: openVariantPickerFor,
      onOpenPositionVariantPicker: openPositionVariantPicker,
      onUpdateVariantHeader,
      onDeletePosition,
      onSaveToDatabase,
      onAddComment: onAddComment ?? (() => {}),
      onAddManualResource: (positionId: string) => {
        setManualResourceDialog({
          positionId, name: '', type: 'material', unit: 'm²', quantity: '1', unitRate: '0',
          currency: '', // empty ⇒ use project base currency
          code: '',
        });
        setTimeout(() => manualResNameRef.current?.focus(), 50);
      },
      onDuplicatePosition: onDuplicatePosition ?? (() => {}),
      onShowContextMenu: showContextMenu,
      renderInlineCopilot,
      anomalyMap,
      onApplyAnomalySuggestion,
      bimModelId,
      // Renderers that write outside a cell editor (variant pick, model and
      // takeoff quantities, section rename) reach the bill through this; a
      // locked bill hands them nothing to call.
      onUpdatePosition: readOnly ? undefined : onUpdatePosition,
      onHighlightBIMElements,
      onLinkFromModel: readOnly ? undefined : onLinkFromModel,
      boqId: gridBoqId,
      quantityLinksByPosition,
      quantityLinkWarnings,
      // Undefined, not a no-op, when there is nothing to call: the section
      // renderer draws its delete control only when this is set.
      onDeleteSection: canDelete && !readOnly ? onDeleteSection : undefined,
      // Editing is open to a rank that deleting is not. That caller is told
      // so on the control itself instead of finding no control at all.
      onDeleteDenied: !canDelete && !readOnly && onDeleteSection
        ? () => addToast({
            type: 'warning',
            title: t('boq.delete_unavailable_title', { defaultValue: 'Deleting is not available for your role' }),
            message: t('boq.delete_needs_editor', {
              defaultValue: 'Your role can add and edit rows but not delete them. Ask a project administrator for the editor role.',
            }),
          })
        : undefined,
      onReorderSections: onReorderSections ?? (() => {}),
      // Issue #90: FormulaCellEditor reads onFormulaApplied via context
      // because the Quantity column doesn't supply cellEditorParams.
      onFormulaApplied,
      // v2.9.29 — full-width resource rows iterate `customColumns` to
      // render slots aligned with regional-preset columns; reading
      // `positions` lets the renderer surface per-resource custom_fields
      // values without a network round-trip.
      positions,
      // Issue #292: the BOQ variables map ($GFA etc.), consumed by the
      // Quantity FormulaCellEditor so typed $VAR / pos(...) references resolve.
      boqVariablesMap,
      customColumns,
      descDensity,
      onOpenTextEditor: openTextEditor,
      expandedSectionTexts,
      onToggleSectionText: toggleSectionText,
      // Issue #285: imperial-units display seam consumed by the Qty / Unit /
      // Unit-rate renderers and the inline resource / variant editors.
      displayQuantity,
      // Base-currency direct cost, used only to show each section's share of
      // the project total as a small chip on the section header.
      sectionTotalBasis,
      // Issue #435: per-line provenance chips, defined only on a variation bill.
      variationTraces,
      variationUntracedBadge,
      readOnly,
      projectId: projectId ?? null,
      unitsSystem,
    }) as FullGridContext,
    [descDensity, openTextEditor, expandedSectionTexts, toggleSectionText, currencySymbol, currencyCode, fxRates, onUpsertProjectFxRate, displayCurrency, onOpenFxRateSettings, locale, fmt, t, collapsedSections, onToggleSection, onAddPosition, onAddSubSection, onSetSectionFactor,
     expandedPositions, toggleResources, onRemoveResource, onUpdateResource, onUpdateResourceFields, onSetResourceBasis,
     onSaveResourceToCatalog, onSaveVariantHeaderToCatalog, onOpenCostDbForPosition, onOpenCatalogForPosition, onRepickResourceVariant,
     openVariantPickerSignal, openVariantPickerFor, clearOpenVariantPicker, openPositionVariantPicker, onUpdateVariantHeader,
     onDeletePosition, onSaveToDatabase, onAddComment,
     onDuplicatePosition, showContextMenu, anomalyMap, onApplyAnomalySuggestion, bimModelId,
     onUpdatePosition, onHighlightBIMElements, onLinkFromModel, onDeleteSection, onReorderSections, onFormulaApplied,
     positions, boqVariablesMap, customColumns, showResourceSplit, showResourceSplitPill, showCostAllocation, costAllocations, onOpenCostAllocation, drawingRefs, onOpenDrawingRef, onCompareDrawingRef, onOpenDrawingRefs, onPositionImageChanged, groupImages, showGroupImages, renderInlineCopilot, displayQuantity,
     sectionTotalBasis, variationTraces, variationUntracedBadge, readOnly, canDelete, addToast, projectId, unitsSystem,
     gridBoqId, quantityLinksByPosition, quantityLinkWarnings],
  );

  /* ── Column defs (standard + custom) ─────────────────────────────── */
  // Longest ordinal in the loaded rows drives the "Pos." column width so a
  // full German GAEB OZ ("01.01.0010") is never ellipsised in the default
  // layout. Kept as its own number so the column defs below depend on the
  // width, not on the positions array: every save writes the query cache
  // twice, and rebuilding the column defs on each write made AG Grid reload
  // every column (columnEverythingChanged) for a price edit.
  const maxOrdinalChars = useMemo(() => {
    let max = 0;
    for (const p of positions) {
      const len = (p.ordinal ?? '').length;
      if (len > max) max = len;
    }
    return max;
  }, [positions]);
  // Custom columns still read the positions (calculated formulas and the
  // parent lookup of derived columns are built when the defs are), so they
  // keep rebuilding on a data change. Without custom columns there is
  // nothing to rebuild, and a stable empty list keeps the memo quiet.
  const customColumnPositions = customColumns && customColumns.length > 0 ? positions : NO_POSITIONS;
  const columnPrefs = boqColumnPref.use();
  const quantityFactorIndex = useMemo(() => {
    const byId = new Map(positions.map((p) => [p.id, p as FactorRow]));
    return {
      show: hasActiveQuantityFactor(positions as FactorRow[], boqQuantityFactor),
      of: (row: Record<string, unknown>) =>
        typeof row.id === 'string' ? effectiveQuantityFactor(row as unknown as FactorRow, byId, boqQuantityFactor) : null,
    };
  }, [positions, boqQuantityFactor]);

  const columnDefs = useMemo(() => {
    const defs = getColumnDefs({ currencySymbol, currencyCode, locale, fmt, t: tRef.current, displayCurrency: displayCurrency ?? null, showResourceSplit, showCostAllocation, showDrawingRefs, showQuantityFactor: quantityFactorIndex.show, quantityFactorOf: quantityFactorIndex.of, displayQuantity, maxOrdinalChars, normBase: normBase ?? null });
    // Override ordinal column with custom renderer
    const ordinalCol = defs.find((c) => c.field === 'ordinal');
    if (ordinalCol) {
      ordinalCol.cellRenderer = OrdinalCellRenderer;
      ordinalCol.cellRendererSelector = (params: { data?: { _isSection?: boolean; _isFooter?: boolean } }) => {
        if (params.data?._isSection || params.data?._isFooter) return undefined;
        return { component: OrdinalCellRenderer };
      };
      // Richer per-row marker: hovering a flagged line surfaces exactly which
      // estimate-audit issues it carries, read from the persisted
      // `metadata.audit` summary the audit writes back onto each position
      // (the coloured left-border accent from getRowClass shows severity; this
      // adds the specifics on hover).
      ordinalCol.tooltipValueGetter = (params) =>
        auditRowTooltip(params.data as { metadata?: unknown } | undefined, tRef.current);
    }
    // Insert custom columns before _actions column
    if (customColumns && customColumns.length > 0) {
      const actionsIdx = defs.findIndex((c) => c.field === '_actions');
      // v2.7.0/E — `calculated` columns evaluate user-authored formulas
      // against the live positions list + BOQ variables. Reuse the shared
      // `boqVariablesMap` (UPPER_SNAKE keyed) so the calculated columns and
      // the Quantity formula editor project variables identically; AG Grid
      // calls our valueGetter on every refresh, so changing a position
      // automatically re-runs the calculation (we trigger refreshes via
      // the effect below).
      const customDefs = getCustomColumnDefs(customColumns, {
        positions: customColumnPositions,
        variables: boqVariablesMap,
      });
      if (actionsIdx >= 0) {
        defs.splice(actionsIdx, 0, ...customDefs);
      } else {
        defs.push(...customDefs);
      }
    }
    const placed = applyColumnPrefs(defs, columnPrefs);
    // A locked bill: no column opens an editor and no row drags.
    if (readOnly) return placed.map((c) => ({ ...c, editable: false, rowDrag: false }));
    return placed;
  }, [columnPrefs, currencySymbol, currencyCode, locale, fmt, i18n.language, customColumns, customColumnPositions, boqVariablesMap, displayCurrency, showResourceSplit, showCostAllocation, showDrawingRefs, quantityFactorIndex, displayQuantity, maxOrdinalChars, readOnly, normBase]);

  /* ── Calculated-column refresh on positions change ──────────────────
   * AG Grid re-runs `valueGetter` on every refresh; for cross-position
   * formulas (e.g. `=pos("01.005").qty / quantity`) we must explicitly
   * invalidate the calculated cells whenever the positions array changes.
   * This is cheap — `refreshCells` only touches the listed columns. */
  useEffect(() => {
    if (!gridApiRef.current) return;
    if (!customColumns || customColumns.length === 0) return;
    const calculatedCols = customColumns
      .filter((c) => c.column_type === 'calculated')
      .map((c) => `custom_${c.name}`);
    if (calculatedCols.length === 0) return;
    gridApiRef.current.refreshCells({ columns: calculatedCols, force: true });
  }, [positions, boqVariables, customColumns]);

  /* ── Re-fit columns when count grows (preset applied) ────────────────
   * Adding a regional preset (GAEB, ÖNORM, MasterFormat, …) drops 5–6
   * new columns into the grid. Without re-fitting, the cumulative width
   * exceeds the viewport and forces a horizontal scrollbar. Re-fit only
   * when the count GROWS so we don't clobber a width the user dragged. */
  const prevCustomColCount = useRef<number>(customColumns?.length ?? 0);
  useEffect(() => {
    const next = customColumns?.length ?? 0;
    const prev = prevCustomColCount.current;
    prevCustomColCount.current = next;
    if (gridApiRef.current && next > prev) {
      // Two rAFs — AG Grid v32 commits new columnDefs in the next frame,
      // and sizeColumnsToFit needs them committed to know the new widths.
      requestAnimationFrame(() => {
        requestAnimationFrame(() => gridApiRef.current?.sizeColumnsToFit());
      });
    }
  }, [customColumns]);

  /* The person's column choice: AG Grid keeps runtime visibility and order
   * across columnDefs updates, so push both through the API as well. Columns
   * driven by their own toolbar switch keep the state they have. */
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    const current = new Map(api.getColumnState().map((c) => [c.colId, c]));
    const state = columnDefs.flatMap((c) => {
      const colId = c.colId ?? (c.field as string | undefined);
      if (!colId || !current.has(colId)) return [];
      return [{ colId, hide: isMovableColumn(colId) ? !!c.hide : current.get(colId)!.hide }];
    });
    api.applyColumnState({ state, applyOrder: true });
  }, [columnDefs]);

  /* ── Resource-split columns: drive visibility from the toolbar toggle ─
   * AG Grid keeps each column's runtime visibility across columnDefs
   * updates and does NOT reliably re-apply the colDef `hide` for columns
   * that already exist. So rebuilding columnDefs with `hide: true` when the
   * user switches the MAT/LAB/EQU toggle off leaves the Material / Labor /
   * Equipment columns on screen (showing worked, hiding did not). Drive the
   * three columns' visibility explicitly through the grid API so the toggle
   * works in both directions regardless of AG Grid's columnDefs diffing. */
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.applyColumnState({
      state: [
        { colId: 'resource_split_material', hide: !showResourceSplit },
        { colId: 'resource_split_labor', hide: !showResourceSplit },
        { colId: 'resource_split_equipment', hide: !showResourceSplit },
      ],
      applyOrder: false,
    });
  }, [showResourceSplit]);

  /* ── Cost allocation column: same explicit visibility as the split columns,
   * and a repaint when the allocations change, since the cell reads them off
   * the grid context and AG Grid does not re-render a cell for that. */
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.applyColumnState({
      state: [{ colId: 'cost_allocation', hide: !showCostAllocation }],
      applyOrder: false,
    });
  }, [showCostAllocation]);
  useEffect(() => {
    if (!showCostAllocation) return;
    gridApiRef.current?.refreshCells({ columns: ['cost_allocation'], force: true });
  }, [costAllocations, showCostAllocation]);
  useEffect(() => {
    gridApiRef.current?.applyColumnState({
      state: [{ colId: 'drawing_ref', hide: !showDrawingRefs }],
      applyOrder: false,
    });
  }, [showDrawingRefs]);
  useEffect(() => {
    if (!showDrawingRefs) return;
    gridApiRef.current?.refreshCells({ columns: ['drawing_ref'], force: true });
  }, [drawingRefs, showDrawingRefs]);

  /* ── Display-currency refresh (Issue #88) ────────────────────────────
   * When the user flips the active display currency the column-defs
   * memo rebuilds (it depends on `displayCurrency`), but AG Grid keeps
   * the prior formatted strings cached for already-rendered cells.
   * Force a cell refresh on the total column so every footer / section
   * subtotal / per-position total reformats in lock-step.
   *
   * Full-width section rows are NOT part of the `total` column — they
   * render through SectionFullWidthRenderer, which reads `_subtotal` and
   * divides by `displayCurrency.rate` itself. `refreshCells` does not
   * reach them, so without an explicit redraw the section subtotals
   * stay frozen at the previous currency. That was the regression
   * reported on multi-currency BOQs (Spanish video, nested HIJO_*
   * sections showing 0.00 in ARS while the grand total updated).
   *
   * Bug #220 follow-up: the same caching trap fires when a resource's
   * currency is edited inline. The `rowData` memo recomputes the new
   * `_subtotal` (via `resourceAwareTotalInBase`), but AG Grid keeps the
   * previously-rendered section banner mounted — its React instance
   * isn't told to re-read `data._subtotal` until the section row is
   * collapsed/re-expanded. The section subtotal therefore stays stale
   * (in the old currency / wrong base value) after an inline currency
   * swap. A second effect (further down, once `rowData` is in scope)
   * fingerprints the section subtotals and redraws the banners whenever
   * any of them actually changes.
   */
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.refreshCells({ columns: ['total'], force: true });
    const sectionNodes: unknown[] = [];
    api.forEachNode((node: unknown) => {
      const data = (node as { data?: { _isSection?: boolean } } | null)?.data;
      if (data?._isSection) sectionNodes.push(node);
    });
    if (sectionNodes.length > 0) {
      api.redrawRows({ rowNodes: sectionNodes as never[] });
    }
    api.refreshHeader();
  }, [displayCurrency?.code, displayCurrency?.rate]);

  /* ── Helper: insert resource sub-rows after an expanded position ── */
  const insertResourceRows = useCallback((rows: GridRow[], pos: Position, depth = 0) => {
    // Shallow-copy so attaching the tree-depth marker never mutates the
    // React Query-cached Position object (Issue #136).
    rows.push({ ...pos, _depth: depth } as GridRow);

    if (!expandedPositions.has(pos.id)) return;

    const meta = (pos.metadata ?? {}) as Record<string, unknown>;


    // Synthetic variant-header row — only for positions that carry
    // ``cost_item_variants`` at position level (legacy CWICR position-mode).
    // Acts as the "variant resource" the user expects to see among the
    // components: V badge prominent, click → reopen position-level picker.
    const posVariants = meta.cost_item_variants as Array<{
      index: number; label: string; price: number;
    }> | undefined;
    const posVariantStats = meta.cost_item_variant_stats as
      | { common_start?: string; unit?: string; unit_localized?: string }
      | undefined;
    const posChosenVariant = meta.variant as
      | { label?: string; price?: number; index?: number; quantity?: number }
      | undefined;
    const hasPositionLevelVariants = Array.isArray(posVariants) && posVariants.length >= 2;
    // When the resources list already carries one or more entries with their
    // own ``available_variants``, those entries render their own per-resource
    // picker pill in EditableResourceRow and the position-level synthetic
    // header would just duplicate them. Suppress the header in that case so
    // a position can host MANY variant resources cleanly — each resource
    // line is its own variant with its own picker. (Spec 2026-04-30: one
    // position may host many variant resources.)
    const resourcesArr = (meta.resources as Array<Record<string, unknown>> | undefined) ?? [];
    const hasResourceLevelVariants = resourcesArr.some((r) => {
      const av = r?.available_variants;
      return Array.isArray(av) && av.length >= 2;
    });
    if (hasPositionLevelVariants && !hasResourceLevelVariants) {
      // Variant header name = ONLY the abstract base
      // (``price_abstract_resource_common_start``). NEVER fall back to
      // the position description — the variant resource must carry its
      // own catalog identity, not duplicate the parent position's text.
      // When ``common_start`` wasn't captured (legacy / pre-v2.6.30
      // imports) we leave it empty so the synthetic row only shows the
      // chosen variant label (or the "Variant" chip when nothing's picked).
      const headerName =
        (posVariantStats?.common_start && posVariantStats.common_start.trim()) || '';
      const headerRow: VariantHeaderRow = {
        _isVariantHeader: true,
        _parentPositionId: pos.id,
        _variantHeaderName: headerName,
        _variantHeaderChosenLabel: posChosenVariant?.label ?? null,
        _variantHeaderChosenPrice: typeof posChosenVariant?.price === 'number'
          ? posChosenVariant.price
          : null,
        _variantHeaderCount: posVariants!.length,
        _variantHeaderCurrency: (meta.currency as string | undefined) || currencyCode,
        // Variant resource qty is stored INDEPENDENTLY of the position qty
        // (per spec: the quantity of a variant resource is not tied to the
        // quantity of the position). When ``metadata.variant.quantity``
        // hasn't been set (legacy pre-decouple imports OR brand-new pick),
        // default to 1 — the per-unit norm convention used by every other
        // resource line. Falling back to ``pos.quantity`` here was the bug
        // that made the variant row APPEAR to track the position's qty.
        _variantHeaderQty:
          typeof posChosenVariant?.quantity === 'number'
            ? posChosenVariant.quantity
            : 1,
        // Unit is sourced from the variant catalog itself (the average /
        // baseline value the CWICR row was estimated against), not from
        // the position. Falls back to the position unit when the variant
        // catalog doesn't carry one (older imports).
        _variantHeaderUnit:
          (posVariantStats?.unit_localized && posVariantStats.unit_localized.trim()) ||
          (posVariantStats?.unit && posVariantStats.unit.trim()) ||
          (pos.unit ?? ''),
        id: `${pos.id}_variant_header`,
        description: '',
        ordinal: '',
        unit: '',
        quantity: 0,
        unit_rate: 0,
        total: 0,
      };
      rows.push(headerRow as GridRow);
    }

    const resources = (pos.metadata?.resources ?? []) as Array<{
      name: string; code?: string; type: string;
      unit: string; quantity: number; unit_rate: number; total?: number;
      currency?: string;
      // CWICR variant fields (v2.6.26+) — surfaced to EditableResourceRow
      // so the re-pick pill can render and the user's explicit pick can
      // be marked vs an auto-default.
      available_variants?: Array<Record<string, unknown>>;
      available_variant_stats?: Record<string, unknown>;
      variant?: { label: string; price: number; index: number };
      variant_default?: 'mean' | 'median';
      variant_snapshot?: Record<string, unknown>;
    }>;
    if (resources.length === 0) return;

    // Issue #555: rows may have been entered for the whole position. Their
    // stored ``quantity`` stays the per-unit norm (the pricing and share
    // readers use it); the grid shows the whole-position figure instead.
    const basis = resourceQuantityBasis(pos.metadata);
    const posQty = Number(pos.quantity) || 0;

    // Variant-catalog dedupe at render time. Two scenarios collapse here:
    //
    //   1. CWICR ships two components with the same ``resource_code`` (e.g.
    //      KADX_KATO_KAKASA_KATO has two rows under KALI-RI-KATO-KANE with
    //      identical 3-variant catalogs).
    //   2. The cost item's TOP-LEVEL variant catalog was persisted as a
    //      synthetic extra resource AND one of its components already carries
    //      the same 8-variant catalog (real BG_SOFIA shape — рате surfaces
    //      "Стоманени конструкции" both as the cost item's variants and as
    //      component[0]).
    //
    // Both manifest as multiple resource rows showing identical ▾N pills.
    // Strip ``available_variants`` from every row whose catalog already
    // appeared on an earlier row (matched by either ``resource_code`` or by
    // variant-label-set hash) so only ONE picker is rendered per unique
    // catalog. ``BOQModals.tsx`` does the same dedupe at apply-time, but
    // legacy positions persisted before that landed need this safety net.
    const variantPrimaryByCode = new Map<string, number>();
    const variantPrimaryByHash = new Map<string, number>();

    let resTotal = 0;
    let resPositionTotal = 0;
    for (let i = 0; i < resources.length; i++) {
      const r = resources[i]!;
      const rTotal = Number(r.total ?? r.quantity * r.unit_rate) || 0;
      const rQtyForPosition = resourceQuantityForPosition(r, posQty);
      const rPositionTotal = basis === 'per_position'
        ? rQtyForPosition * (Number(r.unit_rate) || 0)
        : rTotal * posQty;
      // Issue #111 (skolodi follow-up) — the per-position resource
      // subtotal (``_positionResourceTotal``, rendered on the
      // "Add resource" row) is one of the TWO places the contributor
      // circled where a USD-priced resource in an ARS project showed
      // its raw foreign number as if it were base. Convert each
      // resource's contribution via its own currency before summing so
      // the subtotal is stated in the project base currency. Resource
      // currency wins; absent ⇒ project base (no conversion).
      const rCcy = (r.currency || '').trim() || currencyCode;
      resTotal += convertToBase(rTotal, rCcy, currencyCode, fxRates ?? null);
      resPositionTotal += convertToBase(rPositionTotal, rCcy, currencyCode, fxRates ?? null);

      const hasVariantCatalog =
        Array.isArray(r.available_variants) && r.available_variants.length >= 2;
      let variantsForThisRow = r.available_variants;
      let variantStatsForThisRow = r.available_variant_stats;
      if (hasVariantCatalog) {
        const code = (r.code || '').trim();
        const labelHash = (r.available_variants ?? [])
          .map((v) => ((v as { label?: string }).label || '').trim())
          .join('|');
        const codePrimary = code ? variantPrimaryByCode.get(code) : undefined;
        const hashPrimary = labelHash
          ? variantPrimaryByHash.get(labelHash)
          : undefined;
        if (codePrimary !== undefined && codePrimary !== i) {
          variantsForThisRow = undefined;
          variantStatsForThisRow = undefined;
        } else if (hashPrimary !== undefined && hashPrimary !== i) {
          variantsForThisRow = undefined;
          variantStatsForThisRow = undefined;
        } else {
          if (code) variantPrimaryByCode.set(code, i);
          if (labelHash) variantPrimaryByHash.set(labelHash, i);
        }
      }

      const resRow: ResourceRow = {
        _isResource: true,
        _parentPositionId: pos.id,
        _resourceIndex: i,
        _resourceName: r.name,
        _resourceType: r.type || 'other',
        _resourceUnit: r.unit,
        _resourceQty: r.quantity,
        _resourceRate: r.unit_rate,
        _resourceCurrency: r.currency,
        _resourceCode: r.code,
        _resourceAvailableVariants: variantsForThisRow,
        _resourceAvailableVariantStats: variantStatsForThisRow,
        _resourceVariant: r.variant,
        _resourceVariantDefault: r.variant_default,
        _resourceVariantSnapshot: r.variant_snapshot,
        _resourceBasis: basis,
        _resourceQtyForPosition: rQtyForPosition,
        _positionQuantity: posQty,
        _positionUnit: pos.unit ?? '',
        id: `${pos.id}_res_${i}`,
        description: r.name,
        ordinal: '',
        unit: r.unit,
        quantity: r.quantity,
        unit_rate: r.unit_rate,
        total: rTotal,
      };
      rows.push(resRow as GridRow);
    }

    // "Add resource" row at the bottom
    const addRow: AddResourceRow = {
      _isAddResource: true,
      _parentPositionId: pos.id,
      // Per 1 unit of the position (= its unit rate) and for the whole
      // position (= its total): the old footer showed the first one alone,
      // in the Total column, and read as the position's resource total.
      _positionResourceUnitRate: basis === 'per_position' && posQty > 0 ? resPositionTotal / posQty : resTotal,
      _positionResourceTotal: resPositionTotal,
      _resourceBasis: basis,
      _positionQuantity: posQty,
      _positionUnit: pos.unit ?? '',
      id: `${pos.id}_add_res`,
      description: '',
      ordinal: '',
      unit: '',
      quantity: 0,
      unit_rate: 0,
      total: 0,
    };
    rows.push(addRow as GridRow);
    // ``fxRates`` added (Issue #111) — the resource subtotal now depends
    // on the project FX table, so an FX-rate edit must recompute it.
  }, [expandedPositions, currencyCode, fxRates]);

  /* ── Build row data from positions ────────────────────────────── */
  const rowData: GridRow[] = useMemo(() => {
    const num = (v: unknown): number => {
      const n = typeof v === 'number' ? v : parseFloat(String(v ?? ''));
      return Number.isFinite(n) ? n : 0;
    };

    // Issue #111 (skolodi follow-up) — rebase a position's total into the
    // project base before it contributes to any (possibly nested) section
    // subtotal. ``resourceAwareTotalInBase`` converts BOTH a position-level
    // ``metadata.currency`` (the verified #131 path) AND the
    // previously-missed case the contributor circled: a position with NO
    // ``metadata.currency`` but USD-priced ``metadata.resources`` (its
    // stored total was built from Σ(r.qty×r.rate) with no FX applied).
    const rebase = (pos: Position): number => {
      // A Bedarfsposition ohne Gesamtbetrag never enters a section subtotal.
      if (isExcludedFromTotal(pos)) return 0;
      if (!currencyCode) return num(pos.total);
      return resourceAwareTotalInBase(
        pos as unknown as {
          total?: number | string | null;
          quantity?: number | string | null;
          metadata?: Record<string, unknown> | null;
        },
        currencyCode,
        fxRates,
      );
    };

    // Issue #136 — render the TRUE section tree. The previous flat grouping
    // only ever attached non-section positions to a single section level, so
    // a section nested under another section (sub-section) was dropped from
    // the tree entirely — it surfaced only as a stray row and the hierarchy
    // was invisible. We now walk parent_id recursively. A position whose
    // parent_id is missing or dangling is treated as a root so nothing can
    // silently vanish from the смета.
    const byId = new Map<string, Position>();
    for (const p of positions) byId.set(p.id, p);
    const childrenOf = new Map<string | null, Position[]>();
    for (const p of positions) {
      const pid = p.parent_id && byId.has(p.parent_id) ? p.parent_id : null;
      const arr = childrenOf.get(pid) ?? [];
      arr.push(p);
      childrenOf.set(pid, arr);
    }
    const sortSiblings = (arr: Position[]): Position[] =>
      [...arr].sort((a, b) => {
        if (a.sort_order !== b.sort_order) return a.sort_order - b.sort_order;
        return a.ordinal.localeCompare(b.ordinal, undefined, { numeric: true });
      });

    // Section subtotal = Σ rebased line totals of every descendant
    // position, recursing through any number of nested sub-sections.
    const subtotalCache = new Map<string, number>();
    // A position may carry child positions ("Add child partida"); the server's
    // direct cost counts them, so the section subtotal does too.
    const leafTotalOf = (pos: Position): number => {
      let sum = rebase(pos);
      for (const child of childrenOf.get(pos.id) ?? []) {
        sum += isSection(child) ? subtotalOf(child) : leafTotalOf(child);
      }
      return sum;
    };
    const subtotalOf = (sec: Position): number => {
      const cached = subtotalCache.get(sec.id);
      if (cached !== undefined) return cached;
      let sum = 0;
      for (const child of childrenOf.get(sec.id) ?? []) {
        sum += isSection(child) ? subtotalOf(child) : leafTotalOf(child);
      }
      subtotalCache.set(sec.id, sum);
      return sum;
    };

    // Issue #157 (skolodi): a section's subtotal can be silently
    // wrong when one of its descendants has a resource priced in a
    // currency the project has no FX rate for — the local rebase
    // ``resourceAwareTotalInBase`` returns the value unconverted, so
    // changing EUR→USD-without-rate produces an identical sum and
    // the user reports "didn't update". Bubble the missing codes up
    // the tree so the section banner can render an amber "FX missing
    // — section total may be incorrect" badge next to the subtotal.
    const fxWarningsCache = new Map<string, string[]>();
    const collectFxWarnings = (pos: Position): string[] => {
      const cached = fxWarningsCache.get(pos.id);
      if (cached !== undefined) return cached;
      const base = (currencyCode || '').trim().toUpperCase();
      const have = new Set((fxRates ?? []).map((r) => r.currency.toUpperCase()));
      const codes = new Set<string>();
      if (isSection(pos)) {
        for (const child of childrenOf.get(pos.id) ?? []) {
          for (const c of collectFxWarnings(child)) codes.add(c);
        }
      } else {
        for (const child of childrenOf.get(pos.id) ?? []) {
          for (const c of collectFxWarnings(child)) codes.add(c);
        }
        const meta = (pos.metadata ?? null) as Record<string, unknown> | null;
        const resources = meta?.resources;
        if (Array.isArray(resources)) {
          for (const r of resources) {
            if (!r || typeof r !== 'object') continue;
            const code = String((r as { currency?: unknown }).currency ?? '')
              .trim()
              .toUpperCase();
            if (!code || code === base) continue;
            if (have.has(code)) continue;
            codes.add(code);
          }
        }
        // Also consider a position whose own metadata.currency is set
        // to a foreign code without an FX rate — same silent no-op
        // semantics in ``convertToBase``.
        const posCode = String((meta?.currency as string | undefined) ?? '')
          .trim()
          .toUpperCase();
        if (posCode && posCode !== base && !have.has(posCode)) {
          codes.add(posCode);
        }
      }
      const out = Array.from(codes).sort();
      fxWarningsCache.set(pos.id, out);
      return out;
    };

    const rows: GridRow[] = [];
    const emit = (pos: Position, depth: number): void => {
      if (isSection(pos)) {
        const kids = sortSiblings(childrenOf.get(pos.id) ?? []);
        const subtotal = subtotalOf(pos);
        const fxWarnings = collectFxWarnings(pos);
        rows.push({
          ...pos,
          _isSection: true,
          _depth: depth,
          _childCount: kids.length,
          _subtotal: subtotal,
          _fxWarnings: fxWarnings,
          total: subtotal,
        } as GridRow);
        if (collapsedSections.has(pos.id)) return;
        for (const child of kids) emit(child, depth + 1);
      } else {
        insertResourceRows(rows, pos, depth);
        // Inject the inline AI copilot directly beneath this position when it
        // is the one the copilot is open on. Placed after the position's own
        // resource rows so it reads as a panel belonging to the position above.
        if (aiCopilotPositionId === pos.id) {
          rows.push({
            _isCopilot: true,
            _copilotPositionId: pos.id,
            id: `${pos.id}__copilot`,
            description: '',
            ordinal: '',
            unit: '',
            quantity: 0,
            unit_rate: 0,
            total: 0,
          } as GridRow);
        }
        for (const child of sortSiblings(childrenOf.get(pos.id) ?? [])) emit(child, depth + 1);
      }
    };

    for (const root of sortSiblings(childrenOf.get(null) ?? [])) emit(root, 0);
    // Issue #593: a linked occurrence's badge counts the other lines of its group.
    const peerSizes = new Map<string, number>();
    for (const p of positions) {
      if (p.link_role === 'peer' && p.link_group_id) peerSizes.set(p.link_group_id, (peerSizes.get(p.link_group_id) ?? 0) + 1);
    }
    if (peerSizes.size > 0) {
      for (const r of rows) {
        const row = r as GridRow & Partial<Position>;
        if (row.link_role === 'peer' && row.link_group_id) row.linked_instance_count = (peerSizes.get(row.link_group_id) ?? 1) - 1;
      }
    }
    return rows;
  }, [positions, collapsedSections, insertResourceRows, currencyCode, fxRates, aiCopilotPositionId]);

  /* ── Bug #220: redraw section banners when subtotals change ───────────
   * Mirror of the displayCurrency effect above, but keyed on the actual
   * section subtotals so an inline resource-currency swap (which leaves
   * the position's stored `unit_rate`/`total` untouched and only updates
   * `metadata.resources[i].currency`) repaints the full-width section
   * row. Without this, `rowData` carries the freshly rebased subtotal
   * but the previously-mounted `SectionFullWidthRenderer` instance keeps
   * the old value on screen until the user collapses + re-expands the
   * section — the "close + reopen → updates" smoking gun from #220.
   */
  const sectionSubtotalFingerprint = useMemo(
    () =>
      rowData
        .filter((r) => Boolean((r as { _isSection?: boolean })._isSection))
        .map(
          (r) =>
            `${(r as { id: string }).id}:${(r as { _subtotal?: number })._subtotal ?? 0}`,
        )
        .join('|'),
    [rowData],
  );

  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    const sectionNodes: unknown[] = [];
    api.forEachNode((node: unknown) => {
      const data = (node as { data?: { _isSection?: boolean } } | null)?.data;
      if (data?._isSection) sectionNodes.push(node);
    });
    if (sectionNodes.length > 0) {
      api.redrawRows({ rowNodes: sectionNodes as never[] });
    }
  }, [sectionSubtotalFingerprint]);

  /* ── Expand/collapse resources: refresh the chevron deterministically ──
   * The ``_expand`` chevron is a cell renderer that reads ``isExpanded``
   * from the grid ``context`` (``expandedPositions``). AG Grid does NOT
   * re-render cell renderers when the ``context`` reference changes, so the
   * chevron only repaints when something forces a cell refresh. Toggling
   * used to do that with a fire-and-forget ``setTimeout(0)`` inside the
   * click handler — but that timer is not ordered after the ag-grid-react
   * wrapper has pushed the new ``context``/``rowData`` into the grid (the
   * wrapper applies prop changes in a passive effect). When the timer won
   * the race it called ``refreshCells`` against the PREVIOUS context, the
   * chevron kept pointing right and the freshly built resource rows had not
   * been applied yet, so the first click looked like a no-op and only the
   * second click "worked".
   *
   * Driving the refresh from an effect keyed on ``expandedPositions`` fixes
   * the ordering for good: React commits the new ``rowData`` + ``context``
   * to the grid first, THEN runs this effect, so ``refreshCells`` always
   * re-reads the current expansion state. Same proven pattern as the
   * displayCurrency / section-subtotal redraw effects above. The new
   * resource rows themselves are inserted by the immutable ``rowData``
   * update (getRowId is set), so this only has to repaint the chevron and
   * the per-position rollup columns the toggle affects. */
  useEffect(() => {
    const api = gridApiRef.current;
    if (!api) return;
    api.refreshCells({
      columns: ['ordinal', '_expand', 'description', 'quantity', 'unit_rate', 'total'],
      force: true,
    });
  }, [expandedPositions]);

  /* ── Report expansion state to the toolbar toggle ─────────────────
   * Counted against the expandable set, not the raw expanded set, so ids left
   * behind by a delete or a refetch cannot report more open rows than exist
   * and strand the toggle in its "all open" state. Keyed on both inputs
   * because editing a position's resources changes what is expandable without
   * anyone touching the expansion itself. */
  useEffect(() => {
    onResourceExpansionChange?.(resourceExpansionState(positions, expandedPositions));
  }, [positions, expandedPositions, onResourceExpansionChange]);

  /* ── Pinned bottom rows (footer) ──────────────────────────────── */
  const pinnedBottomRowData = useMemo(() => footerRows, [footerRows]);

  /* ── Row ID ───────────────────────────────────────────────────── */
  const getRowId = useCallback(
    (params: GetRowIdParams) => params.data?.id ?? params.data?._footerType ?? '',
    [],
  );

  /* ── Row class rules ──────────────────────────────────────────── */
  const getRowClass = useCallback((params: RowClassParams) => {
    const classes: string[] = [];
    if (params.data?._isSection) {
      classes.push(
        'oe-section-group-row',
        'bg-surface-secondary/70',
        'border-t-2',
        'border-border',
        'font-semibold',
      );
    }
    if (params.data?._isFooter) {
      classes.push('bg-surface-tertiary/50', 'border-t', 'border-border');
    }
    if (params.data?._isResource || params.data?._isAddResource || params.data?._isVariantHeader) {
      classes.push('oe-resource-row');
    }
    // Add 'group' to regular position rows so hover actions (save/delete) appear on hover
    if (!params.data?._isSection && !params.data?._isFooter && !params.data?._isResource && !params.data?._isAddResource && !params.data?._isVariantHeader) {
      classes.push('group');

      // Highlight unpriced positions (unit_rate is 0/empty) so the user can
      // see at a glance what still needs work. Skip resource sub-rows and
      // section headers — only real position rows.
      const rate = Number(params.data?.unit_rate ?? 0);
      const qty = Number(params.data?.quantity ?? 0);
      if ((!rate || rate === 0) && qty > 0) {
        classes.push('oe-unpriced-row');
      }

      // Validation status left-border accent for quick scanning
      const validationStatus = params.data?.validation_status as string | undefined;
      if (validationStatus === 'errors') {
        classes.push('boq-row-error');
      } else if (validationStatus === 'warnings') {
        classes.push('boq-row-warning');
      }

      // CWICR abstract-resource left-edge accent. We give the row a 4px
      // colour bar on the leading edge so the user can scan a long BOQ
      // and tell which positions came from a multi-variant cost item:
      //   • Picked variant   → blue (oe-blue, matches the picker chip)
      //   • Auto default     → amber (matches the "default · refine" pill)
      // Only applied when no validation accent is already winning, so an
      // erroring row keeps its red bar instead of being recoloured.
      if (validationStatus !== 'errors' && validationStatus !== 'warnings') {
        const meta = params.data?.metadata as Record<string, unknown> | undefined;
        if (meta) {
          if (meta.variant && typeof meta.variant === 'object') {
            classes.push('boq-row-variant');
          } else if (meta.variant_default === 'mean' || meta.variant_default === 'median') {
            classes.push('boq-row-variant-default');
          }
        }
      }
    }
    return classes.join(' ');
  }, []);

  /* ── Full-width row: sections + resource sub-rows ─────────────── */
  const isFullWidthRow = useCallback(
    (params: IsFullWidthRowParams) => {
      const d = params.rowNode.data;
      return !!d?._isSection || !!d?._isResource || !!d?._isAddResource || !!d?._isVariantHeader || !!d?._isCopilot;
    },
    [],
  );

  const getRowHeight = useCallback((params: RowHeightParams) => {
    // Text rows grow with the Langtext mode; the width the text wraps in is the
    // description column less its padding and the edit pencil.
    const descWidth = (gridApiRef.current?.getColumn('description')?.getActualWidth() ?? 480) - 44;
    if (params.data?._isSection) {
      const longText = getGaebLongText(params.data.metadata);
      if (!longText) return sectionRowHeight(0);
      const { longLines } = visibleTextLines({
        shortText: '',
        longText,
        mode: descDensityRef.current,
        expanded: expandedSectionTextsRef.current.has(params.data.id as string),
        // A section's Langtext spans the full row, not just the description column.
        widthPx: Math.max(descWidth, (gridWrapperRef.current?.clientWidth ?? 1200) - 160),
      });
      return sectionRowHeight(longLines);
    }
    if (params.data?._isResource) return 28;
    if (params.data?._isAddResource) return 30;
    if (params.data?._isVariantHeader) return 36;
    if (params.data?._isCopilot) return BOQ_COPILOT_ROW_HEIGHT;
    const compact = tightRowsRef.current;
    if (params.data?._isFooter) return densityRowHeight(32, compact);
    // Position rows grow with the Langtext mode (and when unfolded by their
    // chevron); with the mode off a row keeps the historical 32px.
    const base = densityRowHeight(32, compact);
    if (!params.data || params.data._isResource || params.data._isAddResource) return base;
    const depth = typeof params.data._depth === 'number' ? params.data._depth : 0;
    const lines = visibleTextLines({
      shortText: String(params.data.description ?? ''),
      longText: getGaebLongText(params.data.metadata),
      mode: descDensityRef.current,
      expanded: expandedPositionsRef.current.has(params.data.id as string),
      widthPx: descWidth - (depth > 1 ? (depth - 1) * 18 : 0),
    });
    return positionRowHeight(base, lines);
  }, []);

  /* ── Editing started: acquire the collaboration row lock ─────── */
  const onCellEditingStarted = useCallback(
    (event: CellEditingStartedEvent) => {
      // (The ordinal column gates its own edit start: it is editable only
      // while a blessed gesture - double-click or F2 - has armed it. See
      // the self-expiring arm in columnDefs.ts.)

      // ── Layer-1 collaboration lock ──────────────────────────────
      // Acquire a soft lock on the row (not the cell) the first
      // time the user enters edit mode on it.  Subsequent cell
      // edits on the same row piggy-back on the existing lock.
      const positionId = event.data?.id;
      if (
        typeof positionId !== 'string' ||
        positionId.length === 0 ||
        event.data?._isSection ||
        event.data?._isFooter
      ) {
        return;
      }
      if (
        rowLockMapRef.current.has(positionId) ||
        rowLockPendingRef.current.has(positionId)
      ) {
        return;
      }
      rowLockPendingRef.current.add(positionId);
      acquireCollabLock('boq_position', positionId, 60)
        .then((result) => {
          rowLockPendingRef.current.delete(positionId);
          if (result.ok) {
            // If editing stopped while the acquire was in-flight,
            // release the lock immediately instead of storing it.
            if (rowLockCancelledRef.current.has(positionId)) {
              rowLockCancelledRef.current.delete(positionId);
              releaseCollabLock(result.lock.id).catch(() => undefined);
              return;
            }
            rowLockMapRef.current.set(positionId, result.lock);
            return;
          }
          // Conflict: cancel the in-flight edit so we cannot
          // overwrite the holder's work.  The hook has already
          // shown a toast.
          try {
            event.api.stopEditing(true);
          } catch {
            // ignore — the user may have already blurred
          }
          addToast({
            type: 'warning',
            title: t('collab_locks.lock_conflict_title', {
              defaultValue: 'Someone is editing this',
            }),
            message: t('collab_locks.lock_conflict_toast', {
              defaultValue:
                'Locked by {{name}}. Try again in {{seconds}} seconds.',
              name: result.conflict.current_holder_name,
              seconds: result.conflict.remaining_seconds,
            }),
          });
        })
        .catch(() => {
          // Network / 5xx — degrade silently so the user can still
          // edit.  The worst case is the existing "last writer
          // wins" behaviour we had before layer 1.
          rowLockPendingRef.current.delete(positionId);
          rowLockCancelledRef.current.delete(positionId);
        });
    },
    [addToast, t],
  );

  const onCellEditingStopped = useCallback(
    (event: CellEditingStoppedEvent) => {
      const positionId = event.data?.id;
      if (typeof positionId !== 'string' || positionId.length === 0) return;
      // Release on stop — the user has either committed or cancelled
      // the edit.  If they immediately start editing another cell on
      // the same row, onCellEditingStarted will re-acquire.
      releaseRowLock(positionId);
    },
    [releaseRowLock],
  );

  /* ── Cell value changed → dispatch update ─────────────────────── */
  const onCellValueChanged = useCallback(
    (event: CellValueChangedEvent) => {
      // Re-entrant event from the ordinal revert below — the value is being
      // restored, not changed, so it must not be persisted or made undoable.
      if (revertingOrdinalRef.current) return;
      const { data, colDef, oldValue } = event;
      let { newValue } = event;
      if (!data?.id || data._isFooter) return;

      // Detect custom columns by `colId` (set by getCustomColumnDefs
      // to ``custom_<name>``). Doing this BEFORE the standard-field
      // dispatch means a custom column can never accidentally be
      // routed through the standard `update[field]` path, even if a
      // future refactor changes the field string. The column name
      // we write to `metadata.custom_fields` comes from `colId`, not
      // from string-stripping `field` — so two columns can never
      // alias onto the same key.
      const colId = event.column?.getColId() ?? colDef.colId ?? '';
      if (typeof colId === 'string' && colId.startsWith('custom_')) {
        const colName = colId.slice('custom_'.length);
        if (!colName) return;
        if (oldValue === newValue) return;
        // Resource sub-row: route through the per-resource custom-field
        // handler so the value lands in
        // ``parent.metadata.resources[i].metadata.custom_fields[name]``
        // instead of trying to PATCH the synthetic resource row id
        // (``${posId}_res_${idx}`` — which the backend doesn't know).
        if (data._isResource) {
          const posId = data._parentPositionId as string | undefined;
          const resIdx = data._resourceIndex as number | undefined;
          if (!posId || resIdx == null) return;
          onUpdateResourceCustomField?.(
            posId,
            resIdx,
            colName,
            newValue as string | number,
          );
          return;
        }
        const meta = (data.metadata as Record<string, unknown>) ?? {};
        const cf = (meta.custom_fields as Record<string, unknown> | undefined) ?? {};
        const customFields = { ...cf, [colName]: newValue };
        const updatedMeta = { ...meta, custom_fields: customFields };
        const oldMeta = { ...meta, custom_fields: { ...cf } };
        onUpdatePosition(data.id, { metadata: updatedMeta }, { metadata: oldMeta });
        return;
      }

      const field = colDef.field;
      if (!field) return;

      // Unit column uses a custom ``valueSetter`` (see columnDefs.ts +
      // cellEditors.tsx) that drains a StrictMode-proof commit channel
      // and writes the picked value directly to ``data.unit``. AG Grid
      // still emits the event's ``newValue`` from the editor's
      // (possibly stale) ``getValue()`` — so for the unit column we
      // trust the post-setter value on ``data`` instead.
      if (field === 'unit') {
        newValue = (data as Record<string, unknown>).unit;
      }

      if (oldValue === newValue) return;

      // ── Ordnungszahl format guard ─────────────────────────────────
      // The OZ is the client-issued identity of the line ("Positionsnummern
      // bleiben Byte für Byte ..."), so an accidental paste of free text
      // must never reach the server. Accept dot-separated alphanumeric
      // segments starting with a digit (01.02.0010, 300.1, 0010A); anything
      // else reverts in place with a toast.
      if (field === 'ordinal' && !data._isSection) {
        const raw = String(newValue ?? '').trim();
        const isValidOz = /^\d[\dA-Za-z]*(\.[\dA-Za-z]+)*$/.test(raw) && raw.length <= 32;
        if (!isValidOz) {
          revertingOrdinalRef.current = true;
          try {
            event.node.setDataValue('ordinal', oldValue);
          } finally {
            revertingOrdinalRef.current = false;
          }
          addToast({
            type: 'warning',
            title: t('boq.ordinal_invalid_title', { defaultValue: 'Position number not changed' }),
            message: t('boq.ordinal_invalid', {
              defaultValue:
                'Position numbers use digits, dots and letters (e.g. 01.02.0010). The previous value was kept.',
            }),
          });
          return;
        }
        newValue = raw;
      }

      const update: UpdatePositionData = { [field]: newValue };
      const old: UpdatePositionData = { [field]: oldValue };

      // Position quantity is a multiplier on the per-unit unit_rate.
      // Resources are stored as PER-UNIT norms (qty per 1 unit of
      // position) — same convention as integrated 5D estimating suites —
      // so changing position qty must NOT touch resource qty/rate or
      // unit_rate. Backend re-derives total = qty × unit_rate.
      if (field === 'quantity') {
        const parsedNew = typeof newValue === 'number' ? newValue : parseFloat(newValue) || 0;
        const parsedOld = typeof oldValue === 'number' ? oldValue : parseFloat(oldValue) || 0;
        update.quantity = parsedNew;
        old.quantity = parsedOld;
      }

      onUpdatePosition(data.id, update, old);
    },
    [onUpdatePosition, onUpdateResourceCustomField, addToast, t],
  );

  /* ── Row drag end → reorder sections or positions ────────────── */
  const handleRowDragEnd = useCallback(
    (event: RowDragEndEvent) => {
      const movedData = event.node.data;
      const overData = event.overNode?.data;
      if (!movedData || !overData) return;

      // Skip footer rows entirely
      if (movedData._isFooter || overData._isFooter) return;
      // Resource and helper rows are not positions; they move with their parent.
      if (movedData._isResource || movedData._isAddResource || movedData._isVariantHeader || movedData._isCopilot) return;

      // Section-to-section reorder
      // A section may be dropped on any row of the bill; the editor resolves the
      // sibling it means, so a drop on a line inside another section is not lost.
      if (movedData._isSection && onReorderSections) {
        if (overData.id && !overData._isResource) onReorderSections(movedData.id, overData.id);
        return;
      }

      // Position reorder within the grid
      if (!movedData._isSection && onReorderPositions) {
        const api = gridApiRef.current;
        if (!api) return;

        // Determine the new parent section (closest section above the drop target)
        let newParentId: string | null = null;
        const overIndex = event.overNode?.rowIndex ?? 0;
        api.forEachNode((node) => {
          if (node.data?._isSection && (node.rowIndex ?? 0) <= overIndex) {
            newParentId = node.data.id;
          }
        });

        // If parent changed, update position's parent_id first
        if (newParentId && movedData.parent_id !== newParentId && onUpdatePosition) {
          onUpdatePosition(movedData.id, { parent_id: newParentId }, { parent_id: movedData.parent_id });
        }

        // Collect the current row order from the grid: real positions only, never the
        // synthetic resource, add-resource, variant or copilot rows rendered under them.
        const reorderedIds: string[] = [];
        api.forEachNode((node) => {
          const d = node.data;
          if (
            d &&
            d.id &&
            !d._isFooter &&
            !d._isSection &&
            !d._isResource &&
            !d._isAddResource &&
            !d._isVariantHeader &&
            !d._isCopilot &&
            !d._isLangtext
          ) {
            reorderedIds.push(node.data.id);
          }
        });

        if (reorderedIds.length > 0) {
          onReorderPositions(reorderedIds);
        }
      }
    },
    [onReorderSections, onReorderPositions, onUpdatePosition],
  );

  /* ── Column resize → persist widths to localStorage ──────────── */
  const handleColumnResized = useCallback((event: ColumnResizedEvent) => {
    if (!event.finished) return;
    // A wider or narrower description column wraps the texts to other heights.
    if (descDensityRef.current !== 'compact' || expandedPositionsRef.current.size > 0 || expandedSectionTextsRef.current.size > 0) {
      event.api.resetRowHeights();
    }
    if (!event.column) return;
    const colId = event.column.getColId();
    const width = event.column.getActualWidth();
    const existing = loadColumnWidths();
    existing[colId] = width;
    saveColumnWidths(existing);
  }, []);

  /* ── Grid ready ───────────────────────────────────────────────── */
  const onGridReady = useCallback((event: GridReadyEvent) => {
    gridApiRef.current = event.api;

    // Restore persisted column widths
    const saved = loadColumnWidths();
    const entries = Object.entries(saved);
    if (entries.length > 0) {
      const stateItems = entries.map(([colId, width]) => ({ colId, width }));
      event.api.applyColumnState({ state: stateItems, applyOrder: false });
    } else {
      event.api.sizeColumnsToFit();
    }
  }, []);

  /* ── Highlight position ───────────────────────────────────────── */
  useEffect(() => {
    if (!highlightPositionId || !gridApiRef.current) return;
    const api = gridApiRef.current;
    const rowNode = api.getRowNode(highlightPositionId);
    if (rowNode) {
      api.ensureNodeVisible(rowNode, 'middle');
      api.flashCells({ rowNodes: [rowNode] });
    }
  }, [highlightPositionId]);

  /* ── Selection changed → notify parent ────────────────────────── */
  const handleSelectionChanged = useCallback(
    (event: SelectionChangedEvent) => {
      if (!onSelectionChanged) return;
      const api = event.api;
      const selectedRows = api.getSelectedRows();
      const ids = selectedRows
        .filter((row: Record<string, unknown>) => row.id && !row._isFooter)
        .map((row: Record<string, unknown>) => row.id as string);
      onSelectionChanged(ids);
    },
    [onSelectionChanged],
  );

  /* ── Custom components ────────────────────────────────────────── */
  const components = useMemo(
    () => ({
      formulaCellEditor: FormulaCellEditor,
      rateCellEditor: RateCellEditor,
      autocompleteCellEditor: AutocompleteCellEditor,
      unitCellEditor: UnitCellEditor,
      actionsCellRenderer: ActionsCellRenderer,
      expandCellRenderer: ExpandCellRenderer,
      bimLinkCellRenderer: BimLinkCellRenderer,
      quantityCellRenderer: QuantityCellRenderer,
      unitCellRenderer: UnitCellRenderer,
      unitRateCellRenderer: UnitRateCellRenderer,
      bimQtyPickerCellRenderer: BimQtyPickerCellRenderer,
      sectionFullWidthRenderer: SectionFullWidthRenderer,
      resourceFullWidthRenderer: ResourceFullWidthRenderer,
      descriptionCellRenderer: DescriptionCellRenderer,
      costAllocationCellRenderer: CostAllocationCellRenderer,
      drawingRefCellRenderer: DrawingRefCellRenderer,
      positionImageCellRenderer: PositionImageCellRenderer,
    }),
    [],
  );

  /* ── Default column defs ──────────────────────────────────────── */
  const defaultColDef = useMemo(
    () => ({
      resizable: true,
      sortable: false,
      suppressMovable: true,
      suppressHeaderMenuButton: true,
      cellClass: 'text-content-primary',
      headerClass: 'oe-header-centered',
    }),
    [],
  );

  /* ── Tab navigation: skip non-editable cells (Drag, Total, Actions) */
  const NON_EDITABLE_FIELDS = useMemo(() => new Set(['_drag', '_checkbox', 'total', '_actions', '_expand', '_bim_link', '_bim_qty']), []);

  const tabToNextCell = useCallback(
    (params: TabToNextCellParams): CellPosition | boolean => {
      const { nextCellPosition, backwards } = params;
      if (!nextCellPosition) return false;

      // Walk forward/backward until we find an editable column
      const api = gridApiRef.current;
      if (!api) return nextCellPosition;

      const allColumns = api.getAllDisplayedColumns();
      const startIdx = allColumns.findIndex(
        (col) => col.getColId() === nextCellPosition.column.getColId(),
      );
      if (startIdx === -1) return nextCellPosition;

      const step = backwards ? -1 : 1;
      let colIdx = startIdx;
      let { rowIndex } = nextCellPosition;

      // Search across columns (and rows if we wrap around)
      for (let attempts = 0; attempts < allColumns.length * 2; attempts++) {
        const col = allColumns[colIdx];
        const colId = col?.getColId() ?? '';
        if (col && !NON_EDITABLE_FIELDS.has(colId)) {
          return { rowIndex, column: col, rowPinned: nextCellPosition.rowPinned };
        }

        colIdx += step;
        if (colIdx >= allColumns.length) {
          colIdx = 0;
          rowIndex += 1;
        } else if (colIdx < 0) {
          colIdx = allColumns.length - 1;
          rowIndex -= 1;
        }
      }

      return nextCellPosition;
    },
    [NON_EDITABLE_FIELDS],
  );

  /* ── Clipboard: Ctrl+C / Ctrl+V on focused cells ────────────────── */

  /**
   * Get the raw (unformatted) value for a cell identified by row index and column id.
   * Returns the underlying data value, not the displayed formatted string.
   */
  const getCellRawValue = useCallback(
    (api: GridApi, rowIndex: number, colId: string): unknown => {
      const rowNode = api.getDisplayedRowAtIndex(rowIndex);
      if (!rowNode?.data) return undefined;
      return rowNode.data[colId];
    },
    [],
  );

  /**
   * Format a cell value for clipboard output. Numbers are serialized without
   * currency symbols so they paste cleanly into spreadsheets.
   */
  const formatCellForClipboard = useCallback(
    (value: unknown, _colId: string): string => {
      if (value == null) return '';
      return String(value);
    },
    [],
  );

  /**
   * Check whether a paste or fill may write this cell given its row data and
   * column id. Covers footers, sections and the protected columns; the Unit
   * Rate of a resource-driven position is checked separately by the callers
   * (isResourceDrivenRate) so they can count and report what they skipped.
   */
  const isCellPasteable = useCallback(
    (data: Record<string, unknown>, colId: string): boolean => {
      if (PASTE_PROTECTED_FIELDS.has(colId)) return false;
      if (data._isFooter) return false;
      // Section rows only allow description editing
      if (data._isSection) return colId === 'description';
      return true;
    },
    [],
  );

  /**
   * Apply a single pasted value to a cell, calling onUpdatePosition to persist it.
   *
   * Returns the outcome so the caller can tell the user what happened instead of
   * dropping bad cells in silence (issue #347): `applied` wrote a new value,
   * `unchanged` matched what was already there, `blocked` hit a read-only cell,
   * and `invalid` means the clipboard text was not a usable number.
   */
  const applyCellPaste = useCallback(
    (api: GridApi, rowIndex: number, colId: string, rawClipboard: string): CellPasteOutcome => {
      const rowNode = api.getDisplayedRowAtIndex(rowIndex);
      if (!rowNode?.data?.id) return 'blocked';

      const data = rowNode.data as Record<string, unknown>;
      if (!isCellPasteable(data, colId)) return 'blocked';
      if (isResourceDrivenRate(colId, data)) return 'derived';

      const oldValue = data[colId];
      let newValue: string | number = rawClipboard;

      if (NUMERIC_FIELDS.has(colId)) {
        const parsed = parseClipboardNumber(rawClipboard);
        if (isNaN(parsed) || !isFinite(parsed) || parsed < 0) return 'invalid';
        // Issue #287: a pasted number is typed against the DISPLAYED measurement
        // system, so round it as the user sees it and then convert back to
        // metric-canonical storage. Identity for the metric system / unmapped
        // units, so metric pastes are byte-for-byte unchanged. Numeric columns
        // that do not carry a unit (custom fields) are stored as typed.
        // Quantities keep the measured precision (2.625 m3); money keeps cents.
        const scale = colId === 'quantity' ? 10_000 : 100;
        const roundedDisplay = Math.round(parsed * scale) / scale;
        const unit = (data.unit as string | undefined) ?? '';
        if (colId === 'quantity') newValue = displayQuantity.toMetric(roundedDisplay, unit);
        else if (colId === 'unit_rate') newValue = displayQuantity.toMetricRate(roundedDisplay, unit);
        else newValue = roundedDisplay;
      }

      // Skip if value is unchanged
      if (oldValue === newValue) return 'unchanged';

      const update: UpdatePositionData = { [colId]: newValue };
      const old: UpdatePositionData = { [colId]: oldValue };
      onUpdatePosition(data.id as string, update, old);
      return 'applied';
    },
    [onUpdatePosition, isCellPasteable, displayQuantity],
  );

  useEffect(() => {
    const wrapper = gridWrapperRef.current;
    if (!wrapper) return;

    const handleKeyDown = async (e: KeyboardEvent) => {
      const api = gridApiRef.current;
      if (!api) return;

      // Only handle Ctrl+C / Ctrl+V (or Cmd on macOS). Windows reports AltGr
      // as Ctrl+Alt, and AltGr types characters on most European layouts
      // (on a Croatian keyboard AltGr+V is '@'), so a chord with Alt is text,
      // not a shortcut.
      const isCtrlOrMeta = e.ctrlKey || e.metaKey;
      if (!isCtrlOrMeta || isAltOrAltGraph(e)) return;

      // Don't intercept when a cell editor is active — let the editor handle clipboard natively
      if (api.getEditingCells().length > 0) return;

      if (e.key === 'c' || e.key === 'C') {
        /* ── COPY ───────────────────────────────────────────────── */
        const focusedCell = api.getFocusedCell();
        if (!focusedCell) return;

        const colId = focusedCell.column.getColId();
        let value = getCellRawValue(api, focusedCell.rowIndex, colId);
        // Issue #287: export the value in the DISPLAYED measurement system so a
        // copy -> paste round-trips (paste converts display -> metric). Identity
        // for the metric system / unmapped units. Fill-down (Ctrl+D) still reads
        // raw metric via getCellRawValue, so it copies canonical -> canonical.
        if (typeof value === 'number') {
          const unit =
            (api.getDisplayedRowAtIndex(focusedCell.rowIndex)?.data?.unit as string | undefined) ??
            '';
          if (colId === 'quantity') value = displayQuantity.convert(value, unit).value;
          else if (colId === 'unit_rate') value = displayQuantity.convertRate(value, unit);
        }
        const text = formatCellForClipboard(value, colId);

        try {
          await copyToClipboard(text);
        } catch {
          // Clipboard API may be unavailable (e.g. insecure context) — silently ignore
        }

        // Flash the copied cell for visual feedback
        const rowNode = api.getDisplayedRowAtIndex(focusedCell.rowIndex);
        if (rowNode) {
          api.flashCells({
            rowNodes: [rowNode],
            columns: [focusedCell.column],
          });
        }

        e.preventDefault();
      } else if (e.key === 'v' || e.key === 'V') {
        /* ── PASTE ──────────────────────────────────────────────── */
        const focusedCell = api.getFocusedCell();
        if (!focusedCell) return;

        let clipboardText: string;
        try {
          clipboardText = await readClipboard();
        } catch {
          // Clipboard read blocked — nothing we can do
          return;
        }

        if (!clipboardText) return;

        e.preventDefault();

        // Split clipboard into rows (newline) and columns (tab) for multi-cell paste
        const clipboardRows = clipboardText.split(/\r?\n/).filter((row) => row.length > 0);
        const allColumns = api.getAllDisplayedColumns();
        const startColIdx = allColumns.findIndex(
          (col) => col.getColId() === focusedCell.column.getColId(),
        );
        if (startColIdx === -1) return;

        let pastedCount = 0;
        let invalidCount = 0;
        let derivedCount = 0;
        const totalRowCount = api.getDisplayedRowCount();

        for (let rowOffset = 0; rowOffset < clipboardRows.length; rowOffset++) {
          const targetRowIdx = focusedCell.rowIndex + rowOffset;
          if (targetRowIdx >= totalRowCount) break;

          const cells = clipboardRows[rowOffset]!.split('\t');
          for (let colOffset = 0; colOffset < cells.length; colOffset++) {
            const targetColIdx = startColIdx + colOffset;
            if (targetColIdx >= allColumns.length) break;

            const targetCol = allColumns[targetColIdx]!;
            const targetColId = targetCol.getColId();
            const outcome = applyCellPaste(api, targetRowIdx, targetColId, cells[colOffset] ?? '');
            if (outcome === 'applied') pastedCount++;
            // A cell that carried data but was not a usable number is the silent
            // drop from #347: count it so the user is warned. Read-only targets
            // ('blocked') and no-op matches ('unchanged') stay quiet by design.
            else if (outcome === 'invalid') invalidCount++;
            else if (outcome === 'derived') derivedCount++;
          }
        }

        // Rates a position derives from its resources are not written, the
        // same as the locked cell. Say how many, so a pasted column of prices
        // that did not land on those rows is not a silent drop.
        const derivedNote =
          derivedCount > 0
            ? t('boq.derived_rates_skipped', {
                defaultValue: 'Unit rates calculated from resources were left as they are: {{count}}',
                count: derivedCount,
              })
            : undefined;

        if (pastedCount === 0 && invalidCount === 0 && derivedNote) {
          addToast({ type: 'warning', title: derivedNote }, { duration: 4000 });
        } else if (pastedCount === 0 && invalidCount === 0) {
          addToast(
            {
              type: 'error',
              title: t('boq.paste_failed', { defaultValue: 'Could not paste - invalid data or read-only cells' }),
            },
            { duration: 3000 },
          );
        } else if (pastedCount === 0) {
          addToast(
            {
              type: 'error',
              title: t('boq.paste_all_invalid', {
                defaultValue: 'Could not paste, {{count}} values were not valid numbers',
                count: invalidCount,
              }),
              message: derivedNote,
            },
            { duration: 3500 },
          );
        } else if (invalidCount > 0) {
          addToast(
            {
              type: 'warning',
              title: t('boq.paste_partial', {
                defaultValue: 'Pasted {{pasted}}, skipped {{skipped}} unreadable',
                pasted: pastedCount,
                skipped: invalidCount,
              }),
              message: derivedNote,
            },
            { duration: 4000 },
          );
        } else {
          addToast(
            {
              type: derivedNote ? 'warning' : 'success',
              title: t('boq.value_pasted', { defaultValue: 'Value pasted' }),
              message: derivedNote,
            },
            { duration: derivedNote ? 4000 : 2000 },
          );
        }

        // Flash the cells that actually took a value (success or partial paste).
        if (pastedCount > 0) {
          const flashRowNodes = [];
          const flashColumns = [];
          for (let rowOffset = 0; rowOffset < clipboardRows.length; rowOffset++) {
            const targetRowIdx = focusedCell.rowIndex + rowOffset;
            if (targetRowIdx >= totalRowCount) break;
            const rowNode = api.getDisplayedRowAtIndex(targetRowIdx);
            if (rowNode) flashRowNodes.push(rowNode);

            const cells = clipboardRows[rowOffset]!.split('\t');
            for (let colOffset = 0; colOffset < cells.length; colOffset++) {
              const targetColIdx = startColIdx + colOffset;
              if (targetColIdx >= allColumns.length) break;
              const col = allColumns[targetColIdx];
              if (rowOffset === 0 && col) flashColumns.push(col);
            }
          }
          if (flashRowNodes.length > 0) {
            api.flashCells({ rowNodes: flashRowNodes, columns: flashColumns });
          }
        }
      } else if (e.key === 'd' || e.key === 'D') {
        /* ── v3.12.0 Stream A — Ctrl+D fill down ──────────────────── */
        // Copy the focused cell's value to every other selected row in
        // the SAME column. Mirrors the spreadsheet idiom; AG-Grid does
        // not define Ctrl+D so this never overrides a built-in.
        const focusedCell = api.getFocusedCell();
        if (!focusedCell) return;
        const colId = focusedCell.column.getColId();
        if (PASTE_PROTECTED_FIELDS.has(colId)) return;
        const sourceValue = getCellRawValue(api, focusedCell.rowIndex, colId);
        if (sourceValue === undefined) return;

        const selectedNodes = api.getSelectedNodes();
        const targets = selectedNodes.filter((node) => {
          const d = node.data as Record<string, unknown> | undefined;
          return d && d.id && !d._isFooter && !d._isSection && !d._isResource;
        });
        if (targets.length === 0) return;

        e.preventDefault();
        let filled = 0;
        let derived = 0;
        for (const node of targets) {
          const data = node.data as Record<string, unknown>;
          if (data[colId] === sourceValue) continue;
          if (!isCellPasteable(data, colId)) continue;
          if (isResourceDrivenRate(colId, data)) {
            derived++;
            continue;
          }
          const update: UpdatePositionData = {
            [colId]: sourceValue,
          } as UpdatePositionData;
          const old: UpdatePositionData = {
            [colId]: data[colId],
          } as UpdatePositionData;
          onUpdatePosition(data.id as string, update, old);
          filled++;
        }
        if (filled > 0) {
          api.flashCells({
            rowNodes: targets,
            columns: [focusedCell.column],
          });
          addToast(
            {
              type: 'success',
              title: t('boq.fill_down_done', {
                defaultValue: 'Filled down to {{count}} rows',
                count: String(filled),
              } as Record<string, string>),
            },
            { duration: 2000 },
          );
        }
        if (derived > 0) {
          addToast(
            {
              type: 'warning',
              title: t('boq.derived_rates_skipped', {
                defaultValue: 'Unit rates calculated from resources were left as they are: {{count}}',
                count: derived,
              }),
            },
            { duration: 4000 },
          );
        }
      } else if (e.key === ';' || e.key === ':') {
        /* ── v3.12.0 Stream A — Ctrl+; insert today (ISO YYYY-MM-DD) ─ */
        // Inserts only into custom-column date cells (built-in numeric
        // columns reject non-numeric pastes anyway). Free of AG-Grid
        // built-ins.
        const focusedCell = api.getFocusedCell();
        if (!focusedCell) return;
        const colId = focusedCell.column.getColId();
        if (PASTE_PROTECTED_FIELDS.has(colId)) return;
        if (NUMERIC_FIELDS.has(colId)) return;
        const rowNode = api.getDisplayedRowAtIndex(focusedCell.rowIndex);
        if (!rowNode?.data?.id) return;
        const data = rowNode.data as Record<string, unknown>;
        if (!isCellPasteable(data, colId)) return;

        const today = new Date().toISOString().slice(0, 10); // YYYY-MM-DD
        if (data[colId] === today) return;

        e.preventDefault();
        const update: UpdatePositionData = {
          [colId]: today,
        } as UpdatePositionData;
        const old: UpdatePositionData = {
          [colId]: data[colId],
        } as UpdatePositionData;
        onUpdatePosition(data.id as string, update, old);
        api.flashCells({
          rowNodes: [rowNode],
          columns: [focusedCell.column],
        });
        addToast(
          {
            type: 'success',
            title: t('boq.date_inserted', {
              defaultValue: 'Inserted today ({{date}})',
              date: today,
            } as Record<string, string>),
          },
          { duration: 1500 },
        );
      }
    };

    wrapper.addEventListener('keydown', handleKeyDown);
    return () => wrapper.removeEventListener('keydown', handleKeyDown);
  }, [
    getCellRawValue,
    formatCellForClipboard,
    applyCellPaste,
    addToast,
    t,
    isCellPasteable,
    onUpdatePosition,
    displayQuantity,
  ]);

  /* ── Right-click on AG Grid cells → context menu ──────────────── */
  const onCellContextMenu = useCallback(
    (event: CellContextMenuEvent) => {
      const data = event.data;
      if (!data) return;
      const e = event.event as MouseEvent;
      if (!e) return;
      e.preventDefault();
      let type: ContextMenuTarget = 'position';
      if (data._isSection) type = 'section';
      else if (data._isFooter) type = 'footer';
      else if (data._isResource) type = 'resource';
      else if (data._isAddResource) type = 'addResource';
      const x = Math.min(e.clientX, window.innerWidth - 220);
      const y = Math.min(e.clientY, window.innerHeight - 300);
      setContextMenu({ x, y, type, data });
    },
    [],
  );

  /* ── Manual resource dialog submit ────────────────────────────── */

  /** Commit a resource to the position, then close + expand + refresh.
   *  ``override`` lets the "insert existing" path supply the looked-up
   *  master definition (Issue #133) while keeping the user's quantity. */
  const finalizeManualResource = useCallback(
    (override?: Partial<ManualResource> & { code?: string }) => {
      if (!manualResourceDialog) return;
      const { positionId, name, type, unit, quantity, unitRate, currency, code } =
        manualResourceDialog;
      const effType = override?.type ?? type;
      const effUnit = (override?.unit ?? unit).trim();
      const effCurrency = override?.currency ?? currency;
      const effCode = (override?.code ?? code).trim();
      // Issue #133 — when reusing an existing code the user typically types
      // ONLY the code (that is the whole point of "insert existing"), and a
      // catalogue/variant-imported master can itself carry a blank ``name``.
      // Never silently drop the resource: fall back to the code, then the
      // unit, so it always lands in the смета.
      const effName =
        (override?.name ?? name).trim() || effCode || effUnit;
      if (!effName) return;
      // A string replace of the first comma read `1.234,56` as 1.234 and
      // `1 234,56` as 1; the shared grammar reads both as 1234.56.
      const qty = parseTypedAmount(quantity, 1);
      const rate = override?.unit_rate ?? parseTypedAmount(unitRate, 0);
      // Persist user-typed units so they show up next time app-wide.
      if (effUnit) saveCustomUnit(effUnit);
      onAddManualResource?.(positionId, {
        name: effName,
        type: effType,
        unit: effUnit,
        quantity: qty,
        unit_rate: rate,
        ...(effCurrency ? { currency: effCurrency } : {}),
        ...(effCode ? { code: effCode } : {}),
      });
      setManualResourceDialog(null);
      // Auto-expand so the new resource row is visible. The chevron + rollup
      // cells repaint via the ``expandedPositions`` effect (no detached
      // setTimeout, which used to race the grid's prop-apply pass).
      setExpandedPositions((prev) => new Set(prev).add(positionId));
    },
    [manualResourceDialog, onAddManualResource],
  );

  const handleManualResourceSubmit = useCallback(async () => {
    if (!manualResourceDialog) return;
    const { name, code, collision } = manualResourceDialog;
    if (!name.trim()) return;
    const trimmedCode = code.trim();
    // Issue #133 — if the code is set and not yet checked, ask the
    // backend whether it is already in use anywhere in the project.
    // When it is, switch the dialog into the collision prompt instead
    // of adding straight away.
    if (trimmedCode && !collision && onLookupResourceByCode) {
      setManualResourceDialog((prev) =>
        prev ? { ...prev, checkingCode: true } : prev,
      );
      try {
        const match = await onLookupResourceByCode(trimmedCode);
        if (match) {
          setManualResourceDialog((prev) =>
            prev ? { ...prev, checkingCode: false, collision: match } : prev,
          );
          return;
        }
      } catch {
        // Lookup failed — don't block the user; fall through to a
        // plain add (the code is still persisted on the resource).
      }
      setManualResourceDialog((prev) =>
        prev ? { ...prev, checkingCode: false } : prev,
      );
    }
    finalizeManualResource();
  }, [manualResourceDialog, onLookupResourceByCode, finalizeManualResource]);

  /** Collision resolution — reuse the existing resource's definition. */
  const handleInsertExistingResource = useCallback(() => {
    const m = manualResourceDialog?.collision;
    if (!m) return;
    finalizeManualResource({
      name: m.name || m.code,
      type: m.type || manualResourceDialog!.type,
      unit: m.unit,
      unit_rate: m.unit_rate,
      currency: m.currency || undefined,
      code: m.code,
    });
  }, [manualResourceDialog, finalizeManualResource]);

  /** Collision resolution — keep editing so the user can change the code. */
  const handleChangeResourceCode = useCallback(() => {
    setManualResourceDialog((prev) =>
      prev ? { ...prev, collision: null } : prev,
    );
    setTimeout(() => manualResCodeRef.current?.focus(), 50);
  }, []);

  /* ── Context menu action handlers ─────────────────────────────── */

  const COMMON_UNITS = getUnitsForLocale();

  /** Flatten the project currency catalog so the dialog dropdown has every option. */
  const ALL_CURRENCY_OPTIONS = useMemo(
    () =>
      CURRENCY_GROUPS.flatMap((g) => g.options).filter(
        (o) => o.value !== '__custom__',
      ),
    [],
  );

  return (
    <div
      ref={gridWrapperRef}
      className="rounded-xl border border-border-light bg-surface-elevated shadow-xs overflow-hidden"
      onContextMenu={(e) => e.preventDefault()}
    >
      <div
        className={`ag-theme-quartz ${
          // Shrink header text when many columns are visible so labels
          // stop truncating before the description column has to give up
          // width. Two tiers — see index.css for the exact rules.
          columnDefs.length >= 18
            ? 'oe-header-xs'
            : columnDefs.length >= 13
              ? 'oe-header-dense'
              : ''
        }`}
        // Cap the grid at the visible viewport so AG Grid's internal
        // horizontal scrollbar (which sits at the BOTTOM of the
        // viewport) always lands inside the user's screen. The previous
        // 900px floor pushed the bottom — and the scrollbar with it —
        // below the fold on shorter laptops, so once enough custom
        // columns were added to overflow horizontally there was no way
        // to scroll right and see them. `min(...)` keeps a sensible
        // tall view on big screens and shrinks on small ones.
        style={{ height: 'min(calc(100vh - 48px), 1100px)', minHeight: 480, width: '100%', minWidth: 0 }}
      >
        <AgGridReact
          ref={gridRef}
          suppressColumnVirtualisation
          rowData={rowData as Record<string, unknown>[]}
          columnDefs={columnDefs}
          defaultColDef={defaultColDef}
          context={gridContext}
          components={components}
          getRowId={getRowId}
          getRowClass={getRowClass}
          getRowHeight={getRowHeight}
          isFullWidthRow={isFullWidthRow}
          fullWidthCellRenderer="resourceFullWidthRenderer"
          pinnedBottomRowData={pinnedBottomRowData}
          onCellClicked={(event) => {
            const field = event.colDef.field;
            const data = event.data;

            // Issue #139 — a plain click does NOT tick the selection
            // checkbox (enableClickSelection:false), so report the clicked
            // partida as the active insert anchor so "Add Position"
            // inserts directly below it. Section / resource / footer rows
            // clear the anchor (they have dedicated add-child actions).
            if (
              data &&
              data.id &&
              !data._isSection &&
              !data._isFooter &&
              !data._isResource &&
              !data._isAddResource &&
              !data._isVariantHeader
            ) {
              onActiveRowChange?.(data.id as string);
            } else {
              onActiveRowChange?.(null);
            }

            if (!data || data._isSection || data._isFooter) return;

            // Click on unit_rate/total cell with resources → expand resources
            if ((field === 'unit_rate' || field === 'total')) {
              const meta = (data.metadata ?? {}) as Record<string, unknown>;
              const res = meta.resources;
              if (Array.isArray(res) && res.length > 0) {
                toggleResources(data.id as string);
              }
            }
          }}
          onCellFocused={(event) => {
            // Keyboard navigation (arrow keys / Tab) also moves the active
            // insert anchor so Ctrl+Enter / "Add Position" follows the
            // row the user is on. Guard against the headerless / no-row
            // focus events AG-Grid emits during refresh.
            if (!onActiveRowChange) return;
            const api = event.api;
            const rowIndex = event.rowIndex;
            if (rowIndex == null) return;
            const node = api.getDisplayedRowAtIndex(rowIndex);
            const d = node?.data as Record<string, unknown> | undefined;
            if (
              d &&
              d.id &&
              !d._isSection &&
              !d._isFooter &&
              !d._isResource &&
              !d._isAddResource &&
              !d._isVariantHeader
            ) {
              onActiveRowChange(d.id as string);
            }
          }}
          onCellEditingStarted={onCellEditingStarted}
          onCellEditingStopped={onCellEditingStopped}
          onCellValueChanged={onCellValueChanged}
          onColumnResized={handleColumnResized}
          onRowDragEnd={handleRowDragEnd}
          onGridReady={onGridReady}
          onCellContextMenu={onCellContextMenu}
          // Stable identity is load-bearing, see BOQ_ROW_SELECTION.
          rowSelection={BOQ_ROW_SELECTION}
          onSelectionChanged={handleSelectionChanged}
          rowDragManaged={!readOnly}
          animateRows
          singleClickEdit
          enterNavigatesVertically
          // Issue #91: after committing an edit (Unit / Quantity / etc.),
          // Enter should advance to the next column on the SAME row so the
          // user can keep filling in the row left-to-right. The previous
          // ``...AfterEdit`` setting jumped down — on the last data row
          // that landed on the footer ("Resumen"), forcing the user to
          // navigate back. Cells that DO want vertical-after-edit (rare)
          // can still call ``api.tabToNextRow()`` from a custom editor.
          enterNavigatesVerticallyAfterEdit={false}
          tabToNextCell={tabToNextCell}
          stopEditingWhenCellsLoseFocus
          suppressContextMenu
          headerHeight={densityRowHeight(36, tightRows)}
          rowHeight={32}
          domLayout="normal"
          enableCellTextSelection
          suppressCellFocus={false}
          tooltipShowDelay={400}
          // NO tooltipInteraction. An interactive tooltip is pointer-active
          // (AG Grid's own CSS gives pointer-events only to
          // .ag-tooltip-interactive) and it opens UNDER the cursor, covering
          // its cell and the row below. Because hovering it keeps it alive,
          // it then swallowed every following click / F2 in that area - the
          // editor would "open once and never again" while pricing line
          // after line. Plain tooltips are pointer-transparent and dismiss
          // on mouse-leave, so they can never shield a cell.
        />
      </div>

      {/* ── Context Menu (portal) ──────────────────────────────────── */}
      {contextMenu && createPortal(
        <>
          {/* Backdrop */}
          <div className="fixed inset-0 z-dropdown" onClick={closeContextMenu} onContextMenu={(e) => { e.preventDefault(); closeContextMenu(); }} />
          {/* Menu — flip to the left if it would overflow the viewport (Bug 11). */}
          <div
            className="fixed z-popover min-w-[200px] rounded-lg border border-border-light bg-surface-elevated shadow-lg py-1 overflow-y-auto"
            // Measured before paint: the real menu has 25+ items, so a fixed
            // height guess let it run off the bottom of the viewport.
            ref={(el) => {
              if (!el) return;
              const maxH = window.innerHeight - 16;
              el.style.maxHeight = `${maxH}px`;
              const w = el.offsetWidth;
              const h = Math.min(el.offsetHeight, maxH);
              el.style.left = `${Math.max(8, Math.min(contextMenu.x, window.innerWidth - 8 - w))}px`;
              el.style.top = `${Math.max(8, Math.min(contextMenu.y, window.innerHeight - 8 - h))}px`;
            }}
            style={{ left: contextMenu.x, top: contextMenu.y, maxHeight: window.innerHeight - 16 }}
          >
            {/* — Position context menu — */}
            {contextMenu.type === 'position' && (() => {
              const d = contextMenu.data as Record<string, unknown>;
              const meta = d.metadata as Record<string, unknown> | undefined;
              const hasResources = Array.isArray(meta?.resources) && (meta!.resources as unknown[]).length > 0;
              const isExpanded = expandedPositions.has(d.id as string);
              const cmtCount = countComments(meta);
              const costItemId = meta?.cost_item_id as string | undefined;
              return <>
                <CtxItem icon={<FileText size={14}/>}
                  label={t('boq.edit_texts', { defaultValue: 'Edit short and long text' })}
                  onClick={() => { openTextEditor(d.id as string, 'long'); closeContextMenu(); }}
                />
                {/* Resources section */}
                {hasResources && (
                  <CtxItem icon={isExpanded ? <ChevronDown size={14}/> : <ChevronRight size={14}/>}
                    label={isExpanded ? t('boq.collapse_resources', { defaultValue: 'Collapse Resources' }) : t('boq.expand_resources', { defaultValue: 'Expand Resources' })}
                    onClick={() => { toggleResources(d.id as string); closeContextMenu(); }}
                  />
                )}
                {!readOnly && <>
                <CtxItem icon={<Plus size={14}/>}
                  label={t('boq.add_resource_manual', { defaultValue: 'Add Resource' })}
                  onClick={() => {
                    gridContext.onAddManualResource(d.id as string);
                    closeContextMenu();
                  }}
                />
                <CtxItem icon={<Database size={14}/>}
                  label={t('boq.add_from_database', { defaultValue: 'Add from Database' })}
                  onClick={() => { onOpenCostDbForPosition?.(d.id as string); closeContextMenu(); }}
                />
                <CtxItem icon={<Boxes size={14}/>}
                  label={t('boq.add_from_catalog', { defaultValue: 'Pick from Catalog' })}
                  onClick={() => { onOpenCatalogForPosition?.(d.id as string); closeContextMenu(); }}
                />
                </>}
                {onOpenAICopilot && !readOnly && (
                  <CtxItem icon={<Sparkles size={14} className="text-violet-500"/>}
                    label={t('boq.ai_copilot', { defaultValue: 'AI Copilot' })}
                    onClick={() => { onOpenAICopilot(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* How this rate is built up, plus the German EFB 221/222/223
                    view a public client asks for with the tender. */}
                {!readOnly && onUpdateFromTakeoff && hasTakeoffLink(meta) && (
                  <CtxItem icon={<RefreshCw size={14}/>}
                    label={t('takeoff_drift.update_from_takeoff', { defaultValue: 'Update from takeoff' })}
                    onClick={() => { onUpdateFromTakeoff(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onPriceAnalysis && (
                  <CtxItem icon={<Calculator size={14}/>}
                    label={t('boq.price_analysis', { defaultValue: 'Price analysis' })}
                    onClick={() => { onPriceAnalysis(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* A locked line keeps its norms when a section or resource group is scaled. */}
                {!readOnly && hasResources && (
                  <CtxItem icon={meta?.locked ? <LockOpen size={14}/> : <Lock size={14}/>}
                    label={meta?.locked
                      ? t('boq.scaling.unlock_line', { defaultValue: 'Unlock line for scaling' })
                      : t('boq.scaling.lock_line', { defaultValue: 'Lock line against scaling' })}
                    onClick={() => {
                      const current = (meta ?? {}) as Record<string, unknown>;
                      onUpdatePosition(
                        d.id as string,
                        { metadata: { ...current, locked: !current.locked } },
                        { metadata: current },
                      );
                      closeContextMenu();
                    }}
                  />
                )}
                {/* What the site has actually recorded against this line since
                    it was estimated. No defaultValue on the label on purpose:
                    a key carrying one is invisible to every locale gate we
                    have, and this key is already in en.ts. */}
                {onShowPositionActuals && (
                  <CtxItem icon={<Activity size={14}/>}
                    label={t('boq.position_actuals')}
                    onClick={() => { onShowPositionActuals(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* Issue #516: the requisitions and order lines raised from
                    this position, read back through the requisition sources. */}
                {onShowProcurementTrace && (
                  <CtxItem icon={<ShoppingCart size={14}/>}
                    label={t('procurement.trace.position_action', { defaultValue: 'Requisitions and orders' })}
                    onClick={() => { onShowProcurementTrace(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* Measure the quantity by hand: units, length, width, height,
                    add or deduct, subtotals and a total. The engine and both
                    endpoints have shipped for releases with nothing in the
                    frontend calling them, so this was reachable only by a
                    hand-written request. Label carries no defaultValue for the
                    reason given above; the key is in en.ts. */}
                {onShowMeasurement && !readOnly && (
                  <CtxItem icon={<Ruler size={14}/>}
                    label={t('boq.measurement.title')}
                    onClick={() => { onShowMeasurement(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* Issue #435: on a variation's bill, where this line comes from
                    and what it does to the contract. The label reads the line's
                    current state so the menu itself says traced or untraced. */}
                {onTraceLine && (() => {
                  const badge = variationTraces?.[d.id as string];
                  return (
                    <CtxItem icon={<Link2 size={14} className={badge?.traced ? 'text-oe-blue' : undefined}/>}
                      label={badge?.traced
                        ? t('boq.variation_trace_action_traced', { defaultValue: 'Provenance: {{kind}}…', kind: badge.short })
                        : t('boq.variation_trace_action', { defaultValue: 'Trace to contract or estimate…' })}
                      onClick={() => { onTraceLine(d.id as string); closeContextMenu(); }}
                    />
                  );
                })()}
                <CtxSeparator />
                {!readOnly && (
                <CtxItem icon={<Copy size={14}/>}
                  label={t('boq.duplicate_position', { defaultValue: 'Duplicate Position' })}
                  onClick={() => { onDuplicatePosition?.(d.id as string); closeContextMenu(); }}
                />
                )}
                {/* ── Issue #136: nest a child Partida under this one ── */}
                {onAddChildPosition && !readOnly && (() => {
                  const capped = childWouldExceedCap(d.id as string);
                  return (
                    <CtxItem icon={<Plus size={14}/>}
                      label={t('boq.add_child_position', { defaultValue: 'Add sub-item' })}
                      disabled={capped}
                      title={capped ? depthCapTooltip : undefined}
                      onClick={() => { onAddChildPosition(d.id as string); closeContextMenu(); }}
                    />
                  );
                })()}
                {/* ── Feature 1: live model→quantity binding ───────── */}
                {onModelLink && !readOnly && (
                  <CtxItem icon={<Cuboid size={14} className="text-oe-blue"/>}
                    label={t('boq.model_link_action_sync', { defaultValue: 'Sync quantity with model elements…' })}
                    onClick={() => { onModelLink(d.id as string); closeContextMenu(); }}
                  />
                )}
                {/* ── Issue #127: reuse / linked-positions ──────────── */}
                {onReuseCode && !readOnly && (
                  <CtxItem icon={<Link2 size={14}/>}
                    label={t('boq.reuse_code_action', { defaultValue: 'Reuse Existing Code…' })}
                    onClick={() => { onReuseCode(d.parent_id as string | undefined); closeContextMenu(); }}
                  />
                )}
                {(d.link_role === 'master' || d.link_role === 'instance' || d.link_role === 'peer') && (
                  <>
                    {onShowLinks && (
                      <CtxItem icon={<Link2 size={14}/>}
                        label={t('boq.show_linked', { defaultValue: 'Show Linked Positions' })}
                        onClick={() => { onShowLinks(d.id as string); closeContextMenu(); }}
                      />
                    )}
                    {onUnlinkPosition && !readOnly && (
                      <CtxItem icon={<Link2Off size={14}/>}
                        label={d.link_role === 'peer'
                          ? t('boq.unlink_peer', { defaultValue: 'Detach from the linked occurrences' })
                          : t('boq.unlink_this', { defaultValue: 'Unlink this position' })}
                        onClick={() => { onUnlinkPosition(d.id as string); closeContextMenu(); }}
                      />
                    )}
                  </>
                )}
                {(!readOnly || cmtCount > 0) && (
                <CtxItem icon={<MessageSquare size={14}/>}
                  label={cmtCount > 0
                    ? t('boq.view_comments', { defaultValue: 'Comments ({{count}})', count: cmtCount })
                    : t('boq.add_comment', { defaultValue: 'Add comment' })
                  }
                  onClick={() => { gridContext.onAddComment(d.id as string); closeContextMenu(); }}
                />
                )}
                <CtxItem icon={<BookmarkPlus size={14}/>}
                  label={t('boq.save_to_database', { defaultValue: 'Save to Catalog' })}
                  onClick={() => { onSaveToDatabase(d.id as string); closeContextMenu(); }}
                />
                {onInsertAssembly && (
                  <CtxItem icon={<Layers size={14}/>}
                    label={t('boq.insert_assembly.menu', { defaultValue: 'Insert assembly…' })}
                    disabled={readOnly}
                    title={readOnly ? t('boq.insert_assembly.read_only', { defaultValue: 'Positions here are read-only, so an assembly cannot be inserted.' }) : undefined}
                    onClick={() => { onInsertAssembly(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onSaveAsCostItem && !readOnly && (
                  <CtxItem icon={<BookmarkPlus size={14}/>}
                    label={t('boq.position_cost.save', { defaultValue: 'Save as cost item' })}
                    onClick={() => { onSaveAsCostItem(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onRefreshCostItem && !readOnly && (
                  <CtxItem icon={<RefreshCw size={14}/>}
                    label={t('boq.position_cost.refresh', { defaultValue: 'Refresh cost item' })}
                    onClick={() => { onRefreshCostItem(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onCheckComposition && (
                  <CtxItem icon={<ClipboardCheck size={14}/>}
                    label={t('boq.position_cost.check', { defaultValue: 'Check composition' })}
                    onClick={() => { onCheckComposition(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onSaveAsAssembly && (
                  <CtxItem icon={<Layers size={14}/>}
                    label={t('boq.save_as_assembly', { defaultValue: 'Save as Assembly' })}
                    onClick={() => { onSaveAsAssembly(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onSaveQuantityAsVariable && (() => {
                  const qty = Number(d.quantity);
                  if (!Number.isFinite(qty)) return null;
                  const label = `${String(d.ordinal ?? '')} ${String(d.description ?? '')}`.trim().slice(0, 80);
                  return (
                    <CtxItem icon={<Variable size={14} className="text-oe-blue"/>}
                      label={t('boq.save_qty_as_variable', { defaultValue: 'Save quantity as variable…' })}
                      onClick={() => { onSaveQuantityAsVariable(qty, label); closeContextMenu(); }}
                    />
                  );
                })()}
                {costItemId && (
                  <CtxItem icon={<ExternalLink size={14}/>}
                    label={t('boq.view_in_cost_db', { defaultValue: 'View in Cost Database' })}
                    onClick={() => { navigate(`/costs?highlight=${costItemId}`); closeContextMenu(); }}
                  />
                )}
                {onOpenProvenance && lineProvenance(d as { metadata?: Record<string, unknown> | null }) && (
                  <CtxItem icon={<ShieldCheck size={14}/>}
                    label={t('boq.provenance.open', { defaultValue: 'Where this line comes from' })}
                    onClick={() => { onOpenProvenance(d.id as string); closeContextMenu(); }}
                  />
                )}
                {(() => {
                  const link = designModelLink(d as { metadata?: Record<string, unknown> | null; cad_model_id?: string | null });
                  if (!link) return null;
                  return (
                    <CtxItem icon={<Cuboid size={14}/>}
                      label={t('boq.show_in_design_model', { defaultValue: 'Show in design model ({{count}})', count: link.elementIds.length })}
                      onClick={() => {
                        // Element keys go in router state: a type can hold thousands of them.
                        navigate(`/bim/${encodeURIComponent(link.modelId)}`, { state: { isolate: link.elementIds } });
                        closeContextMenu();
                      }}
                    />
                  );
                })()}
                {(() => {
                  const cadIds = d.cad_element_ids as string[] | undefined;
                  const bimIds = Array.isArray(cadIds) ? cadIds.filter((x) => typeof x === 'string' && x.length > 0) : [];
                  // No links yet: offer to pick them in the project's model.
                  if (bimIds.length === 0) {
                    if (!onLinkFromModel || readOnly || !bimModelId) return null;
                    return (
                      <CtxItem icon={<Cuboid size={14}/>}
                        label={t('boq.link_from_model', { defaultValue: 'Pick elements in the 3D model' })}
                        onClick={() => { onLinkFromModel(d.id as string); closeContextMenu(); }}
                      />
                    );
                  }
                  return (
                    <CtxItem icon={<Cuboid size={14}/>}
                      label={t('boq.view_in_bim', { defaultValue: 'View in BIM 3D ({{count}})', count: bimIds.length })}
                      onClick={() => {
                        if (bimIds.length === 1) {
                          navigate(`/bim?element=${encodeURIComponent(bimIds[0]!)}&isolate=${encodeURIComponent(bimIds[0]!)}`);
                        } else {
                          navigate(`/bim?isolate=${bimIds.map((id) => encodeURIComponent(id)).join(',')}`);
                        }
                        closeContextMenu();
                      }}
                    />
                  );
                })()}
                {/* Everything below writes the line: currency, the AI
                    suggestions and delete. None of it on a locked bill. */}
                {!readOnly && <>
                {/* ── Currency (multi-currency BOQ) ──────────────────
                     Sets ``metadata.currency`` on the position so it can
                     be priced in a currency other than the project base.
                     The only entry point for leaf positions (resource
                     rows set currency per resource via the inline
                     combobox). The chosen currency shows as a badge on
                     the unit-rate cell and the total rebases to base. */}
                <CtxSeparator />
                {(() => {
                  const cur = (meta?.currency as string | undefined) || currencyCode;
                  return (
                    <CtxItem icon={<Banknote size={14} className="text-semantic-warning"/>}
                      label={t('boq.set_position_currency', {
                        defaultValue: 'Currency: {{code}}',
                        code: cur,
                      } as Record<string, unknown>)}
                      onClick={() => {
                        setPositionCurrencyDialog({ positionId: d.id as string, code: cur });
                        closeContextMenu();
                      }}
                    />
                  );
                })()}
                {/* ── AI features ─────────────────────────────────── */}
                <CtxSeparator />
                <CtxGroupLabel label="AI" />
                <CtxItem icon={<TrendingUp size={14} className="text-violet-500"/>}
                  label={t('boq.suggest_rate', { defaultValue: 'Suggest Rate' })}
                  onClick={() => { onSuggestRate?.(d.id as string); closeContextMenu(); }}
                />
                <CtxItem icon={<Tag size={14} className="text-violet-500"/>}
                  label={t('boq.suggest_classification', { defaultValue: 'Classify' })}
                  onClick={() => { onClassify?.(d.id as string); closeContextMenu(); }}
                />
                {anomalyMap?.has(d.id as string) && (() => {
                  const anomaly = anomalyMap.get(d.id as string)!;
                  return (
                    <CtxItem icon={<AlertTriangle size={14} className="text-semantic-warning"/>}
                      label={`${anomaly.message.slice(0, 35)}... → Apply ${anomaly.suggestion}`}
                      onClick={() => {
                        onApplyAnomalySuggestion?.(d.id as string, anomaly.suggestion);
                        closeContextMenu();
                      }}
                    />
                  );
                })()}
                {canDelete && <>
                <CtxSeparator />
                <CtxItem icon={<Trash2 size={14}/>}
                  label={t('common.delete', { defaultValue: 'Delete' })}
                  danger
                  onClick={() => { onDeletePosition(d.id as string); closeContextMenu(); }}
                />
                </>}
                </>}
              </>;
            })()}

            {/* — Resource context menu — */}
            {contextMenu.type === 'resource' && (() => {
              const d = contextMenu.data;
              const posId = d._parentPositionId as string;
              const resIdx = d._resourceIndex as number;
              return <>
                <CtxItem icon={<BookmarkPlus size={14}/>}
                  label={t('boq.save_to_catalog', { defaultValue: 'Save to Catalog' })}
                  onClick={() => { gridContext.onSaveResourceToCatalog(posId, resIdx); closeContextMenu(); }}
                />
                {!readOnly && <>
                <CtxSeparator />
                <CtxItem icon={<X size={14}/>}
                  label={t('boq.remove_resource', { defaultValue: 'Remove Resource' })}
                  danger
                  onClick={() => { gridContext.onRemoveResource(posId, resIdx); closeContextMenu(); }}
                />
                </>}
              </>;
            })()}

            {/* — Section context menu — */}
            {contextMenu.type === 'section' && (() => {
              const d = contextMenu.data;
              const isCollapsed = collapsedSections.has(d.id as string);
              const sectionCapped = childWouldExceedCap(d.id as string);
              return <>
                <CtxItem icon={<FileText size={14}/>}
                  label={t('boq.edit_section_texts', { defaultValue: 'Edit title and Langtext' })}
                  onClick={() => { openTextEditor(d.id as string, 'long'); closeContextMenu(); }}
                />
                {!readOnly && <>
                <CtxItem icon={<Plus size={14}/>}
                  label={t('boq.add_position', { defaultValue: 'Add Position' })}
                  disabled={sectionCapped}
                  title={sectionCapped ? depthCapTooltip : undefined}
                  onClick={() => { onAddPosition(d.id as string); closeContextMenu(); }}
                />
                {onAddSubSection && (
                  <CtxItem icon={<FolderPlus size={14}/>}
                    label={t('boq.add_sub_section', { defaultValue: 'Add Sub-section' })}
                    disabled={sectionCapped}
                    title={sectionCapped ? depthCapTooltip : undefined}
                    onClick={() => { onAddSubSection(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onReuseCode && (
                  <CtxItem icon={<Link2 size={14}/>}
                    label={t('boq.reuse_code_action', { defaultValue: 'Reuse Existing Code…' })}
                    onClick={() => { onReuseCode(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onSetSectionFactor && (
                  <CtxItem icon={<Scaling size={14}/>}
                    label={t('boq.qty_factor_section_default', { defaultValue: 'Default quantity factor for the section' })}
                    onClick={() => { onSetSectionFactor(d.id as string); closeContextMenu(); }}
                  />
                )}
                {onScaleSection && (
                  <CtxItem icon={<Scaling size={14}/>}
                    label={t('boq.scaling.scale_section', { defaultValue: 'Scale hours or cost…' })}
                    onClick={() => { onScaleSection(d.id as string); closeContextMenu(); }}
                  />
                )}
                {(() => {
                  const ids = d.cad_element_ids as unknown;
                  const count = Array.isArray(ids) ? ids.filter((x) => typeof x === 'string' && x.length > 0).length : 0;
                  const item = sectionModelLinkItem({ elementCount: count, canLink: !!onLinkFromModel && !!bimModelId });
                  if (!item) return null;
                  return (
                    <CtxItem icon={<Cuboid size={14}/>}
                      label={t(item.key, { defaultValue: item.defaultValue })}
                      onClick={() => { onLinkFromModel!(d.id as string); closeContextMenu(); }}
                    />
                  );
                })()}
                </>}
                <CtxItem icon={isCollapsed ? <ChevronDown size={14}/> : <ChevronRight size={14}/>}
                  label={isCollapsed ? t('boq.expand_section', { defaultValue: 'Expand Section' }) : t('boq.collapse_section', { defaultValue: 'Collapse Section' })}
                  onClick={() => { onToggleSection(d.id as string); closeContextMenu(); }}
                />
                {/* The editor page confirms, naming how many positions go with
                    the section, then deletes the subtree in one cascade call. */}
                {onDeleteSection && canDelete && !readOnly && <>
                <CtxSeparator />
                <CtxItem icon={<Trash2 size={14}/>}
                  label={t('boq.delete_section', { defaultValue: 'Delete section with all positions' })}
                  danger
                  onClick={() => { onDeleteSection(d.id as string); closeContextMenu(); }}
                />
                </>}
              </>;
            })()}

            {/* — Add Resource row context menu — */}
            {contextMenu.type === 'addResource' && !readOnly && (() => {
              const posId = contextMenu.data._parentPositionId as string;
              return <>
                <CtxItem icon={<Plus size={14}/>}
                  label={t('boq.add_resource_manual', { defaultValue: 'Add Resource' })}
                  onClick={() => { gridContext.onAddManualResource(posId); closeContextMenu(); }}
                />
                <CtxItem icon={<Database size={14}/>}
                  label={t('boq.add_from_database', { defaultValue: 'Add from Database' })}
                  onClick={() => { onOpenCostDbForPosition?.(posId); closeContextMenu(); }}
                />
                <CtxItem icon={<Boxes size={14}/>}
                  label={t('boq.add_from_catalog', { defaultValue: 'Pick from Catalog' })}
                  onClick={() => { onOpenCatalogForPosition?.(posId); closeContextMenu(); }}
                />
              </>;
            })()}
          </div>
        </>,
        document.body,
      )}

      {/* ── Manual Resource Dialog ─────────────────────────────────── */}
      {manualResourceDialog && createPortal(
        <div className="fixed inset-0 z-modal flex items-center justify-center bg-black/40" onClick={() => setManualResourceDialog(null)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="boq-manual-resource-title"
            className="bg-surface-elevated rounded-xl border border-border-light shadow-lg w-[380px] p-5 animate-scale-in"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 id="boq-manual-resource-title" className="oe-card-title mb-4 flex items-center gap-2">
              <Wrench size={16} className="text-oe-blue" />
              {t('boq.add_resource_manual', { defaultValue: 'Add Resource' })}
            </h3>

            {/* Issue #133 — code-collision prompt: insert the existing
                resource, or change the code and create a new one. */}
            {manualResourceDialog.collision && (
              <div className="mb-4 rounded-md border border-semantic-warning/30 bg-semantic-warning-bg p-3">
                <p className="text-2xs text-content-primary mb-1 font-medium">
                  {t('boq.resource_code_in_use', {
                    defaultValue: "Code '{{code}}' is already in use",
                    code: manualResourceDialog.collision.code,
                  })}
                </p>
                <p className="text-2xs text-content-secondary mb-2">
                  <span className="font-medium text-content-primary">
                    {manualResourceDialog.collision.name || manualResourceDialog.collision.code}
                  </span>
                  {manualResourceDialog.collision.position_ordinal ||
                  manualResourceDialog.collision.position_description
                    ? ` (${
                        manualResourceDialog.collision.position_ordinal ||
                        manualResourceDialog.collision.position_description
                      })`
                    : ''}
                  {'. '}
                  {t('boq.resource_code_in_use_detail', {
                    defaultValue:
                      'Insert that existing resource, or change the code to create a new one?',
                  })}
                </p>
                <div className="flex gap-2">
                  <button
                    onClick={handleInsertExistingResource}
                    className="h-7 px-3 rounded-md text-2xs font-medium text-white bg-oe-blue hover:bg-oe-blue-hover transition-colors"
                  >
                    {t('boq.resource_insert_existing', { defaultValue: 'Insert existing' })}
                  </button>
                  <button
                    onClick={handleChangeResourceCode}
                    className="h-7 px-3 rounded-md text-2xs font-medium text-content-secondary bg-surface-secondary hover:bg-surface-tertiary transition-colors"
                  >
                    {t('boq.resource_change_code', { defaultValue: 'Change code' })}
                  </button>
                </div>
              </div>
            )}

            {/* Name */}
            <label className="block text-2xs font-medium text-content-secondary mb-1">
              {t('boq.resource_name', { defaultValue: 'Name' })} *
            </label>
            <input
              ref={manualResNameRef}
              type="text"
              value={manualResourceDialog.name}
              onChange={(e) => setManualResourceDialog({ ...manualResourceDialog, name: e.target.value })}
              onKeyDown={(e) => { if (e.key === 'Enter') handleManualResourceSubmit(); if (e.key === 'Escape') setManualResourceDialog(null); }}
              className="w-full mb-3 h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue focus:ring-1 focus:ring-oe-blue/30"
              placeholder={t('boq.resource_name_placeholder', { defaultValue: 'e.g. Concrete C30/37' })}
            />

            {/* Code (Issue #133) — reusable resource code. Typing a code
                already used in the project triggers the reuse prompt. */}
            <label className="block text-2xs font-medium text-content-secondary mb-1">
              {t('boq.resource_code', { defaultValue: 'Code' })}
              <span className="text-content-tertiary font-normal ml-1">
                ({t('common.optional', { defaultValue: 'optional' })})
              </span>
            </label>
            <input
              ref={manualResCodeRef}
              type="text"
              value={manualResourceDialog.code}
              onChange={(e) =>
                setManualResourceDialog({
                  ...manualResourceDialog,
                  code: e.target.value,
                  // Editing the code invalidates a prior collision verdict.
                  collision: null,
                })
              }
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleManualResourceSubmit();
                if (e.key === 'Escape') setManualResourceDialog(null);
              }}
              className="w-full mb-3 h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue focus:ring-1 focus:ring-oe-blue/30"
              placeholder={t('boq.resource_code_placeholder', {
                defaultValue: 'e.g. MAT-001 - reuse an existing code to link',
              })}
            />

            {/* Type + Unit row */}
            <div className="flex gap-2 mb-3">
              <div className="flex-1">
                <label className="block text-2xs font-medium text-content-secondary mb-1">
                  {t('boq.resource_type', { defaultValue: 'Type' })}
                </label>
                <select
                  value={manualResourceDialog.type}
                  onChange={(e) => setManualResourceDialog({ ...manualResourceDialog, type: e.target.value })}
                  className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue"
                >
                  {RESOURCE_TYPES.map((rt) => (
                    <option key={rt.value} value={rt.value}>
                      {getResourceTypeLabel(rt.value, t)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="w-24">
                <label className="block text-2xs font-medium text-content-secondary mb-1">
                  {t('boq.unit', { defaultValue: 'Unit' })}
                </label>
                <input
                  type="text"
                  list="resource-units"
                  value={manualResourceDialog.unit}
                  onChange={(e) => setManualResourceDialog({ ...manualResourceDialog, unit: e.target.value })}
                  className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue"
                />
                <datalist id="resource-units">
                  {COMMON_UNITS.map((u) => <option key={u} value={u} />)}
                </datalist>
              </div>
            </div>

            {/* Quantity + Rate + Currency row */}
            <div className="flex gap-2 mb-3">
              <div className="flex-1">
                <label className="block text-2xs font-medium text-content-secondary mb-1">
                  {t('boq.quantity', { defaultValue: 'Quantity' })}
                </label>
                <input
                  type="text"
                  value={manualResourceDialog.quantity}
                  onChange={(e) => setManualResourceDialog({ ...manualResourceDialog, quantity: e.target.value })}
                  className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary tabular-nums text-right outline-none focus:border-oe-blue"
                />
              </div>
              <div className="flex-1">
                <label className="block text-2xs font-medium text-content-secondary mb-1">
                  {t('boq.unit_rate', { defaultValue: 'Unit Rate' })}
                </label>
                <input
                  type="text"
                  value={manualResourceDialog.unitRate}
                  onChange={(e) => setManualResourceDialog({ ...manualResourceDialog, unitRate: e.target.value })}
                  onKeyDown={(e) => { if (e.key === 'Enter') handleManualResourceSubmit(); }}
                  className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary tabular-nums text-right outline-none focus:border-oe-blue"
                />
              </div>
              <div className="w-24">
                <label className="block text-2xs font-medium text-content-secondary mb-1">
                  {t('boq.resource_currency', { defaultValue: 'Currency' })}
                </label>
                <select
                  value={manualResourceDialog.currency || currencyCode}
                  onChange={(e) => {
                    const v = e.target.value;
                    setManualResourceDialog({
                      ...manualResourceDialog,
                      currency: v === currencyCode ? '' : v,
                    });
                  }}
                  className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue"
                  title={t('boq.resource_currency_hint', {
                    defaultValue: 'Currency for this resource. Defaults to project base currency.',
                  })}
                >
                  {/* Base currency always first */}
                  <option value={currencyCode}>{currencyCode}</option>
                  {/* Project FX template currencies */}
                  {(fxRates ?? [])
                    .filter((fx) => fx.currency !== currencyCode)
                    .map((fx) => (
                      <option key={`fx-${fx.currency}`} value={fx.currency}>
                        {fx.currency}
                      </option>
                    ))}
                  {/* All other ISO currencies (collapsed list) */}
                  {ALL_CURRENCY_OPTIONS
                    .filter(
                      (c) =>
                        c.value !== currencyCode &&
                        !(fxRates ?? []).some((fx) => fx.currency === c.value),
                    )
                    .map((c) => (
                      <option key={`all-${c.value}`} value={c.value}>{c.value}</option>
                    ))}
                </select>
              </div>
            </div>

            {/* Total preview */}
            <div className="flex items-center justify-between mb-4 px-1">
              <span className="text-2xs text-content-tertiary">{t('boq.total', { defaultValue: 'Total' })}</span>
              <span className="text-sm font-semibold text-content-primary tabular-nums">
                {fmtWithCurrency(
                  parseTypedAmount(manualResourceDialog.quantity, 0) *
                  parseTypedAmount(manualResourceDialog.unitRate, 0),
                  locale,
                  currencyCode,
                )}
              </span>
            </div>

            {/* Actions */}
            <div className="flex gap-2 justify-end">
              <button
                onClick={() => setManualResourceDialog(null)}
                className="h-8 px-3 rounded-md text-xs font-medium text-content-secondary bg-surface-secondary hover:bg-surface-tertiary transition-colors"
              >
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                onClick={handleManualResourceSubmit}
                disabled={
                  !manualResourceDialog.name.trim() ||
                  !!manualResourceDialog.checkingCode ||
                  !!manualResourceDialog.collision
                }
                className="h-8 px-4 rounded-md text-xs font-medium text-white bg-oe-blue hover:bg-oe-blue-hover disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
              >
                {manualResourceDialog.checkingCode
                  ? t('boq.resource_checking_code', { defaultValue: 'Checking…' })
                  : t('boq.add_resource', { defaultValue: 'Add Resource' })}
              </button>
            </div>
          </div>
        </div>,
        document.body,
      )}

      {/* ── Kurztext / Langtext editor ──────────────────────────────── */}
      {(() => {
        const row = textEditor ? positions.find((p) => p.id === textEditor.id) : undefined;
        const order: string[] = [];
        if (row) {
          gridApiRef.current?.forEachNodeAfterFilterAndSort((n) => {
            const d = n.data as Record<string, unknown> | undefined;
            if (d && typeof d.id === 'string' && !d._isFooter && !d._isResource && !d._isAddResource && !d._isVariantHeader && !d._isCopilot) {
              order.push(d.id);
            }
          });
        }
        const idx = row ? order.indexOf(row.id) : -1;
        return (
          <LangtextEditor
            row={row ? {
              id: row.id,
              ordinal: row.ordinal ?? '',
              description: row.description ?? '',
              metadata: row.metadata as Record<string, unknown> | undefined,
              isSection: isSection(row),
            } : null}
            focus={textEditor?.focus ?? 'long'}
            readOnly={readOnly}
            hasPrev={idx > 0}
            hasNext={idx >= 0 && idx < order.length - 1}
            onNavigate={(dir) => {
              const nextId = order[idx + dir];
              if (!nextId) return;
              setTextEditor({ id: nextId, focus: 'long' });
              const node = gridApiRef.current?.getRowNode(nextId);
              if (node) gridApiRef.current?.ensureNodeVisible(node, 'middle');
            }}
            onSave={(id: string, next: LangtextTexts, old: LangtextTexts) => {
              const changed: UpdatePositionData = {};
              const prev: UpdatePositionData = {};
              if (next.description !== old.description.trim() && next.description) {
                changed.description = next.description;
                prev.description = old.description;
              }
              if (next.long_text !== old.long_text.trim()) {
                changed.long_text = next.long_text;
                prev.long_text = old.long_text;
              }
              if (Object.keys(changed).length > 0) onUpdatePosition(id, changed, prev);
            }}
            onClose={() => setTextEditor(null)}
          />
        );
      })()}

      {/* ── Position-level Variant Picker ─────────────────────────────
       *   Renders only when the description-cell "V" icon was clicked
       *   on a position whose variants live at position level (legacy
       *   CWICR position-mode applies). The picker reads the catalog
       *   directly from ``position.metadata.cost_item_variants`` and
       *   on apply patches the position's unit_rate + metadata.variant
       *   via ``onUpdatePosition``. */}
      {(() => {
        if (!positionVariantPicker) return null;
        const pos = positions.find((p) => p.id === positionVariantPicker.positionId);
        if (!pos) return null;
        const meta = (pos.metadata ?? {}) as Record<string, unknown>;
        const variants = meta.cost_item_variants as CostVariant[] | undefined;
        const stats = meta.cost_item_variant_stats as VariantStats | undefined;
        if (!Array.isArray(variants) || variants.length < 2 || !stats) return null;
        const currency = (meta.currency as string | undefined) || currencyCode;
        const currentVariant = (meta as { variant?: { index?: number } }).variant;
        return (
          <VariantPicker
            variants={variants}
            stats={stats}
            anchorEl={positionVariantPicker.anchorEl}
            unitLabel={pos.unit || ''}
            currency={currency}
            defaultStrategy="mean"
            defaultIndex={
              typeof currentVariant?.index === 'number' ? currentVariant.index : undefined
            }
            onApply={applyPositionVariant}
            onClose={closePositionVariantPicker}
          />
        );
      })()}

      {/* ── Per-position currency dialog (multi-currency BOQ) ──────────
       *   Sets ``metadata.currency`` on the position. Reached from the
       *   row context menu. Choosing the base currency clears the
       *   override. The unit-rate cell then shows the currency badge and
       *   the position total rebases to base via the project FX rate so
       *   currencies are never blended in the grand total. */}
      {positionCurrencyDialog && !readOnly && createPortal(
        <div
          className="fixed inset-0 z-modal flex items-center justify-center bg-black/40"
          onClick={() => setPositionCurrencyDialog(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="boq-position-currency-title"
            className="bg-surface-elevated rounded-xl border border-border-light shadow-lg w-[340px] p-5 animate-scale-in"
            onClick={(e) => e.stopPropagation()}
          >
            <h3
              id="boq-position-currency-title"
              className="oe-card-title mb-1 flex items-center gap-2"
            >
              <Banknote size={16} className="text-semantic-warning" />
              {t('boq.position_currency_title', { defaultValue: 'Position currency' })}
            </h3>
            <p className="text-2xs text-content-tertiary mb-4">
              {t('boq.position_currency_desc', {
                defaultValue:
                  'Price this position in a currency other than the project base. The total is converted back to {{base}} for the grand total.',
                base: currencyCode,
              } as Record<string, unknown>)}
            </p>
            <label className="block text-2xs font-medium text-content-secondary mb-1">
              {t('boq.resource_currency', { defaultValue: 'Currency' })}
            </label>
            <select
              value={positionCurrencyDialog.code || currencyCode}
              onChange={(e) =>
                setPositionCurrencyDialog({
                  ...positionCurrencyDialog,
                  code: e.target.value,
                })
              }
              className="w-full h-8 rounded-md border border-border-medium bg-surface-primary px-2 text-xs text-content-primary outline-none focus:border-oe-blue"
            >
              {/* Base currency first (selecting it clears the override). */}
              <option value={currencyCode}>
                {currencyCode} {t('boq.currency_base_suffix', { defaultValue: '(base)' })}
              </option>
              {(fxRates ?? [])
                .filter((fx) => fx.currency !== currencyCode)
                .map((fx) => (
                  <option key={`fx-${fx.currency}`} value={fx.currency}>
                    {fx.currency}
                  </option>
                ))}
              {ALL_CURRENCY_OPTIONS.filter(
                (c) =>
                  c.value !== currencyCode &&
                  !(fxRates ?? []).some((fx) => fx.currency === c.value),
              ).map((c) => (
                <option key={`all-${c.value}`} value={c.value}>
                  {c.value}
                </option>
              ))}
            </select>
            <div className="flex gap-2 justify-end mt-5">
              <button
                onClick={() => setPositionCurrencyDialog(null)}
                className="h-8 px-3 rounded-md text-xs font-medium text-content-secondary bg-surface-secondary hover:bg-surface-tertiary transition-colors"
              >
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                onClick={commitPositionCurrency}
                className="h-8 px-3 rounded-md text-xs font-semibold text-white bg-oe-blue hover:bg-oe-blue/90 transition-colors"
              >
                {t('common.save', { defaultValue: 'Save' })}
              </button>
            </div>
          </div>
        </div>,
        document.body,
      )}
    </div>
  );
});

/* ── Context menu sub-components ─────────────────────────────────── */

function CtxItem({ icon, label, onClick, danger, disabled, title }: {
  icon: React.ReactNode;
  label: string;
  onClick: () => void;
  danger?: boolean;
  /** Issue #136 — render greyed-out + non-interactive (e.g. depth cap). */
  disabled?: boolean;
  /** Native tooltip (Issue #136 — explains why an action is disabled). */
  title?: string;
}) {
  return (
    <button
      onClick={disabled ? undefined : onClick}
      disabled={disabled}
      title={title}
      aria-disabled={disabled || undefined}
      className={`flex w-full items-center gap-2 px-3 py-1.5 text-xs text-left transition-colors ${
        disabled
          ? 'text-content-tertiary opacity-50 cursor-not-allowed'
          : danger
          ? 'text-semantic-error hover:bg-semantic-error-bg'
          : 'text-content-primary hover:bg-surface-tertiary'
      }`}
    >
      <span className={`shrink-0 ${danger && !disabled ? '' : 'text-content-tertiary'}`}>{icon}</span>
      {label}
    </button>
  );
}

function CtxSeparator() {
  return <div className="my-1 border-t border-border-light" />;
}

function CtxGroupLabel({ label }: { label: string }) {
  return (
    <div className="flex items-center gap-1.5 px-3 py-1 select-none">
      <Sparkles size={10} className="text-violet-500" />
      <span className="oe-overline text-violet-500">{label}</span>
    </div>
  );
}

export default BOQGrid;
