// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useCallback, useRef, useMemo, useEffect, useLayoutEffect, forwardRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import type { ICellRendererParams, Column, GridApi } from 'ag-grid-community';
import type { Position } from '../api';
import { LinkedFormulaPanel } from './LinkedFormulaPanel';
import { InheritQuantityPopover, SectionBimChip, SectionElementsPopover, WarningTriangle, warningText } from './OuvragePanels';
import { elementIdsOf, findBimAncestor, type LinkWarning } from './formula/ouvrage';
import type { QuantityLink } from '../api';
import {
  ChevronDown,
  ChevronRight,
  GripVertical,
  Plus,
  FolderOpen,
  Folder,
  FolderPlus,
  X,
  BookmarkPlus,
  MoreHorizontal,
  Boxes,
  Cuboid,
  Ruler,
  ArrowRight,
  Loader2,
  Info,
  Trash2,
  Pencil,
  FileText,
  PencilRuler,
  CheckCircle2,
  ExternalLink,
  Check,
  AlertTriangle,
  Link2,
  ArrowLeftRight,
  RefreshCw,
} from 'lucide-react';
import { createPortal } from 'react-dom';
import { useQuery, useQueries } from '@tanstack/react-query';
import {
  COMMON_CURRENCIES,
  CURRENCY_SYMBOL,
  RESOURCE_TYPE_BADGE,
  fmtWithCurrency,
  getUnitsForLocale,
  hasContributingResources,
  resourceQuantityEdit,
  saveCustomUnit,
  type ResourceQuantityBasis,
  type UnitsSystem,
} from '../boqHelpers';
import { getGaebLongText } from './longText';
import { RESOURCE_TYPES, getResourceTypeLabel, getResourceTypeShortCode } from '../boqResourceTypes';
import { countComments } from '../CommentDrawer';
import { BIMQuantityPicker } from './BIMQuantityPicker';
import { resolveRowModelId } from './resolveRowModelId';
import { bimHighlightUrl } from '@/features/bim/bimModelPath';
import { MiniGeometryPreview } from '@/shared/ui/MiniGeometryPreview';
import { fetchBIMElementsByIds, fetchBIMElementProperties } from '@/features/bim/api';
import { SectionImageButton } from './PositionImageCell';
import type { BIMElementData } from '@/shared/ui/BIMViewer/ElementManager';
import { fmtList, fmtFixed } from '@/shared/lib/formatters';
import { reuseNumberFormat } from '@/shared/lib/money';
import { parseDecimalInput } from '@/shared/lib/parseDecimal';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { quantityFractionDigits } from './quantityFormat';
import { bimLinkState, bimLinkTooltip, readBimLinkRecord } from './bimLinkProvenance';
import { RestoreModelQuantityButton } from './RestoreModelQuantityButton';
import { PositionBimUnlinkButton, KEEP_POPOVER_ATTR } from './PositionBimUnlinkButton';
import { localizedUnitCode } from '@/shared/lib/unitLabels';
import type { DisplayQuantityApi } from '@/shared/hooks/useDisplayQuantity';
import { useFxRatesStore, getFxRate } from '@/stores/useFxRatesStore';
import { isFormula, evaluateFormula } from './cellEditors';
import { VariantPicker } from '@/features/costs/VariantPicker';
import type { CostVariant, VariantStats } from '@/features/costs/api';
import { designRecordText } from '@/shared/lib/designRecordName';
import { useUpdateFromTakeoff } from '../updateFromTakeoff';

/* ── Variant suffix stripper ──────────────────────────────────────────
 *  Legacy CWICR position-mode applies appended "(Variant: <label>)" /
 *  "(Вариант: <label>)" / "(Variante: <label>)" to the position
 *  description. The variant pick already surfaces via the blue Variant
 *  pill in DescriptionCellRenderer, so the trailing parenthetical is
 *  redundant noise — strip it on display.
 *
 *  Two passes are needed:
 *   1. ``WITH_PARENS_RE`` — the canonical "(Variant: …)" form with
 *      balanced parens at the very end. Uses ``[\s\S]`` (no anchored
 *      class) to allow nested parens / colons / multilingual chars
 *      inside the label.
 *   2. ``BARE_RE`` — fallback for descriptions where the parens were
 *      dropped (legacy migrations, hand-edits). Strips a trailing
 *      "Variant: …" / "Вариант: …" segment with no closing paren.
 *
 *  Both are case-insensitive, Unicode-aware, and cover Latin + Cyrillic
 *  spellings (incl. common typos: "Вриант", "Варинт"). ────────────── */
const VARIANT_KEYWORDS =
  '(?:Variant|Variante|Variantă|Variantti|Variation|Varianta|Variantas|Varianti|Wariant|Wariacja|Variabel|Sürüm|Вариант|Варіант|Варијанта|Вріант|Вриант|Варинт|Варіант|Vairantă)';
const VARIANT_SUFFIX_WITH_PARENS_RE = new RegExp(
  `\\s*[(（\\[]\\s*${VARIANT_KEYWORDS}\\s*[:：][\\s\\S]*?[)）\\]]\\s*$`,
  'iu',
);
const VARIANT_SUFFIX_BARE_RE = new RegExp(
  `\\s*[\\.,;·\\--]?\\s*${VARIANT_KEYWORDS}\\s*[:：][^\\n\\r]*$`,
  'iu',
);

function stripVariantSuffix(s: string | null | undefined): string {
  if (!s) return '';
  let out = String(s);
  // Loop the with-parens pass to strip multiple stacked suffixes.
  for (let i = 0; i < 3; i++) {
    const next = out.replace(VARIANT_SUFFIX_WITH_PARENS_RE, '');
    if (next === out) break;
    out = next;
  }
  out = out.replace(VARIANT_SUFFIX_BARE_RE, '');
  return out.trim();
}

/* ── Validation Status Dot ────────────────────────────────────────── */

const VALIDATION_DOT_STYLES: Record<string, string> = {
  passed: 'bg-semantic-success',
  warnings: 'bg-semantic-warning',
  errors: 'bg-semantic-error',
  pending: 'bg-border',
};

/**
 * Validation tooltip lookup — requires `t()` from context, so we return
 * a factory that the renderer calls.
 */
function getValidationTooltip(
  status: string,
  t: (key: string, opts?: Record<string, string>) => string,
): string {
  switch (status) {
    case 'passed':
      return t('boq.validation_passed', { defaultValue: 'Validation passed - position is complete' });
    // Not boq.validation_warnings/_errors: those are the counted toolbar
    // summary, and without a count they printed a literal "{{count}}" here.
    case 'warnings':
      return t('boq.validation_tooltip_warnings', { defaultValue: 'Validation warnings, review recommended' });
    case 'errors':
      return t('boq.validation_tooltip_errors', { defaultValue: 'Validation errors, action required' });
    case 'pending':
      return t('boq.validation_pending', { defaultValue: 'Validation pending - not yet checked' });
    default:
      return status;
  }
}

/* ── Section Full-Width Group Row Renderer ────────────────────────── */

export interface SectionGroupContext {
  collapsedSections: Set<string>;
  onToggleSection: (sectionId: string) => void;
  onAddPosition: (sectionId?: string) => void;
  /** Issue #136 — create a section nested under this one (sub-section). */
  onAddSubSection?: (parentSectionId: string) => void;
  /** Open the section's default quantity factor dialog. */
  onSetSectionFactor?: (sectionId: string) => void;
  currencySymbol: string;
  currencyCode?: string;
  locale?: string;
  fmt: Intl.NumberFormat;
  t: (key: string, opts?: Record<string, string | number>) => string;
  /**
   * ── Issue #88 — display-currency override.
   * Mirrors `BOQColumnContext.displayCurrency`. When set, the section's
   * subtotal banner divides by `rate` and prints in `code` so the
   * full-width section header stays in lock-step with the rest of the
   * BOQ (per-position totals, footer rows, grand total). View-only.
   */
  displayCurrency?: { code: string; rate: number } | null;
  /**
   * Base-currency direct cost of the whole estimate (sum of every line
   * total). Used only to show each section's share of the project total as
   * a small "X% of total" chip. A ratio, so it is currency-invariant and
   * needs no display-currency conversion. Undefined / 0 hides the chip.
   */
  sectionTotalBasis?: number;
}

export function SectionFullWidthRenderer(params: ICellRendererParams) {
  const { data, context } = params;
  const ctx = context as FullGridContext | undefined;

  // Every hook this component owns runs ABOVE the guard below, and has to.
  // AG Grid reuses a full-width renderer instance across rows as it scrolls,
  // so one instance can render a section row (hooks run) and then a row that
  // fails the guard (hooks skipped). React rejects that second render with
  // "rendered fewer hooks than expected" and takes the grid down with it.
  // Reading `data` optionally is the whole cost of keeping them up here.
  const description: string = data?.description ?? '';

  const [dragOver, setDragOver] = useState(false);

  // Issue #135 — sections had no rename affordance after creation. The
  // name is now double-click / pencil editable inline and persisted via
  // the same onUpdatePosition path used for every other field.
  const [renaming, setRenaming] = useState(false);
  const [nameDraft, setNameDraft] = useState(description);

  const startRename = useCallback(() => {
    setNameDraft(description);
    setRenaming(true);
  }, [description]);

  const commitRename = useCallback(() => {
    const next = nameDraft.trim();
    setRenaming(false);
    if (next && next !== description) {
      ctx?.onUpdatePosition?.(
        data.id,
        { description: next },
        { description },
      );
    }
  }, [nameDraft, description, ctx, data]);

  // Full-width rows have no checkbox column, so a section carries its own,
  // kept in step with the grid's selection (select-all included).
  const node = params.node;
  const [selected, setSelected] = useState<boolean>(() => Boolean(node?.isSelected?.()));
  // Issue #592: anchor of the section's model-elements panel.
  const [bimAnchor, setBimAnchor] = useState<DOMRect | null>(null);
  useEffect(() => {
    if (!node?.addEventListener) return undefined;
    setSelected(Boolean(node.isSelected()));
    const onSel = () => setSelected(Boolean(node.isSelected()));
    node.addEventListener('rowSelected', onSel);
    return () => node.removeEventListener('rowSelected', onSel);
  }, [node]);

  if (!data?._isSection || !ctx) return null;
  const readOnly = Boolean(ctx.readOnly);

  const isCollapsed = ctx.collapsedSections?.has(data.id) ?? false;
  const childCount: number = data._childCount ?? 0;
  const subtotal: number = data._subtotal ?? data.total ?? 0;
  // Issue #136 — nesting level drives left-indentation so a sub-section
  // reads as a real child of its parent section in the смета.
  const depth: number = typeof data._depth === 'number' ? data._depth : 0;
  const ordinal: string = data.ordinal ?? '';

  // Issue #88 — when a non-base display currency is active, divide the
  // subtotal by the rate before formatting and print in the active code.
  // The base value stored in `_subtotal` is unchanged; this is a pure
  // view conversion. Mirrors `totalFormatter` in columnDefs.ts.
  const dc = ctx.displayCurrency;
  const displayedSubtotal = dc && dc.rate > 0 ? subtotal / dc.rate : subtotal;
  const displayCode = dc && dc.rate > 0 ? dc.code : (ctx.currencyCode ?? 'EUR');
  const formattedSubtotal = ctx.fmt
    ? fmtWithCurrency(displayedSubtotal, ctx.locale ?? getNumberLocale(), displayCode)
    : `${fmtFixed(displayedSubtotal, 2)}`;

  const t = ctx.t ?? ((key: string, opts?: Record<string, string | number>) =>
    (opts?.defaultValue as string) ?? key);

  // Section Langtext (Vorbemerkung / Hinweistext): under the header, by the
  // same mode as the positions; the chip unfolds or folds it for this section.
  const longText = getGaebLongText(data.metadata);
  const textMode = ctx.descDensity ?? 'comfortable';
  const textUnfolded = ctx.expandedSectionTexts?.has(data.id) ?? false;
  const textShown = !!longText && (textMode !== 'compact' || textUnfolded);
  const textFull = textMode === 'tall' || textUnfolded;
  const openTexts = ctx.onOpenTextEditor ? () => ctx.onOpenTextEditor!(data.id, 'long') : undefined;
  const textIndent = (depth > 0 ? 8 + depth * 22 : 8) + (readOnly ? 52 : 90);

  return (
    <div className="flex flex-col w-full h-full">
    <div
      className={`flex items-center w-full h-[38px] shrink-0 px-2 gap-2 select-none group/section transition-colors ${
        depth > 0 ? 'border-l-[3px] border-oe-blue' : ''
      } ${
        dragOver ? 'bg-oe-blue-subtle border-t-2 border-oe-blue' : ''
      }`}
      style={depth > 0 ? { paddingLeft: 8 + depth * 22 } : undefined}
      draggable={!readOnly}
      onDragStart={(e) => {
        if (readOnly) return;
        e.dataTransfer.setData('text/x-section-id', data.id);
        e.dataTransfer.effectAllowed = 'move';
      }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('text/x-section-id')) {
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          setDragOver(true);
        }
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        const fromId = e.dataTransfer.getData('text/x-section-id');
        if (fromId && fromId !== data.id && !readOnly) {
          ctx.onReorderSections?.(fromId, data.id);
        }
      }}
    >
      {/* Drag handle. Rests at `secondary` like the assembly editor's, and the
          resting opacity is gone with it: dimming a token to 40% undoes the
          contrast the token was chosen for, so the class would have read as
          fixed while the grip stayed invisible. The step on hover is colour
          now, not opacity. */}
      {!readOnly && node?.setSelected && (
        <input
          type="checkbox"
          data-testid="section-select"
          className="shrink-0 h-3.5 w-3.5 cursor-pointer accent-oe-blue"
          checked={selected}
          aria-label={t('boq.select_section', { defaultValue: 'Select section' })}
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => node.setSelected(e.target.checked)}
        />
      )}
      {!readOnly && (
        <span
          data-testid="section-drag-grip"
          className="cursor-grab shrink-0 text-content-secondary group-hover/section:text-content-primary transition-colors"
        >
          <GripVertical size={14} />
        </span>
      )}

      <button
        onClick={(e) => {
          e.stopPropagation();
          ctx.onToggleSection?.(data.id);
        }}
        className="shrink-0 h-6 w-6 flex items-center justify-center rounded
                   text-content-secondary hover:text-content-primary
                   hover:bg-surface-tertiary/80 transition-colors"
        title={isCollapsed
          ? t('boq.expand_section', { defaultValue: 'Expand section' })
          : t('boq.collapse_section', { defaultValue: 'Collapse section' })
        }
      >
        {isCollapsed ? (
          <Folder size={16} className="text-content-tertiary" />
        ) : (
          <FolderOpen size={16} className="text-oe-blue" />
        )}
      </button>

      <span className="shrink-0 text-content-tertiary">
        {isCollapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
      </span>

      {ordinal && (
        <span className="shrink-0 inline-flex items-center h-4 px-1.5 rounded
                         bg-oe-blue-subtle text-oe-blue-text text-[10px] font-mono font-semibold
                         tabular-nums">
          {ordinal}
        </span>
      )}

      {renaming ? (
        <input
          autoFocus
          value={nameDraft}
          onChange={(e) => setNameDraft(e.target.value)}
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === 'Enter') commitRename();
            else if (e.key === 'Escape') {
              setNameDraft(description);
              setRenaming(false);
            }
          }}
          onBlur={commitRename}
          className="min-w-0 flex-1 text-xs font-bold text-content-primary uppercase
                     tracking-wide bg-surface-primary border border-oe-blue rounded
                     px-1.5 py-0.5 outline-none"
          aria-label={t('boq.rename_section', { defaultValue: 'Rename section' })}
        />
      ) : (
        <button
          type="button"
          onClick={(e) => e.stopPropagation()}
          onDoubleClick={(e) => {
            e.stopPropagation();
            if (!readOnly) startRename();
          }}
          title={readOnly ? undefined : t('boq.rename_section_hint', {
            defaultValue: 'Double-click to rename',
          })}
          className="text-xs font-bold text-content-primary uppercase tracking-wide
                     truncate min-w-0 text-left bg-transparent cursor-text"
        >
          {description || t('boq.untitled_section', {
            defaultValue: 'Untitled section',
          })}
        </button>
      )}

      {longText && textMode !== 'tall' && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            ctx.onToggleSectionText?.(data.id);
          }}
          aria-expanded={textFull}
          data-testid="section-langtext-toggle"
          className={`shrink-0 inline-flex items-center gap-0.5 h-5 px-1.5 rounded text-[10px] font-semibold
                     normal-case tracking-normal transition-colors ${
                       textShown
                         ? 'bg-oe-blue-subtle text-oe-blue-text hover:bg-oe-blue hover:text-white'
                         : 'bg-surface-tertiary text-content-secondary hover:bg-oe-blue-subtle hover:text-oe-blue-text'
                     }`}
          title={textFull
            ? t('boq.langtext_hide', { defaultValue: 'Hide full Langtext' })
            : t('boq.langtext_show', { defaultValue: 'Show full Langtext' })}
        >
          <FileText size={11} />
          {t('boq.text_editor_long', { defaultValue: 'Langtext' })}
          {textFull ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
        </button>
      )}

      <span className="shrink-0 inline-flex items-center h-4 px-1.5 rounded-full
                       bg-surface-tertiary text-[10px] font-medium text-content-tertiary
                       tabular-nums">
        {t('boq.item_count', {
          count: childCount,
          defaultValue_one: '{{count}} item',
          defaultValue_other: '{{count}} items',
        })}
      </span>

      {(() => {
        const sectionElementIds = elementIdsOf(data);
        const sectionModelId = resolveRowModelId(data.cad_model_id as string | null | undefined, ctx.bimModelId);
        if (sectionElementIds.length === 0 || !sectionModelId) return null;
        return (
          <>
            <SectionBimChip
              count={sectionElementIds.length}
              warnings={ctx.quantityLinkWarnings?.sections.get(data.id) ?? 0}
              onOpen={setBimAnchor}
            />
            {bimAnchor && (
              <SectionElementsPopover
                anchorRect={bimAnchor}
                boqId={ctx.boqId}
                sectionId={data.id}
                modelId={sectionModelId}
                elementIds={sectionElementIds}
                readOnly={readOnly}
                onAddFromModel={ctx.onLinkFromModel ? () => ctx.onLinkFromModel!(data.id) : undefined}
                onClose={() => setBimAnchor(null)}
              />
            )}
          </>
        );
      })()}

      <SectionImageButton {...params} />

      {data.quantity_factor != null && String(data.quantity_factor) !== '' && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            if (!readOnly) ctx.onSetSectionFactor?.(data.id);
          }}
          className="shrink-0 h-5 flex items-center px-1.5 rounded text-2xs font-semibold tabular-nums
                     bg-oe-blue-subtle text-oe-blue-text hover:bg-oe-blue hover:text-white transition-colors"
          title={t('boq.qty_factor_section_chip', {
            defaultValue: 'Section default factor {{factor}}: lines here without their own factor use it',
            factor: String(data.quantity_factor),
          })}
          data-testid="section-qty-factor"
        >
          x{String(data.quantity_factor)}
        </button>
      )}

      <div className="flex-1" />

      {!renaming && openTexts && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            openTexts();
          }}
          className="shrink-0 h-5 flex items-center gap-0.5 px-1.5 rounded
                     text-[10px] font-medium
                     text-content-tertiary hover:text-oe-blue
                     bg-transparent hover:bg-oe-blue-subtle
                     opacity-0 group-hover/section:opacity-100 focus-visible:opacity-100
                     transition-all"
          title={t('boq.edit_section_texts', { defaultValue: 'Edit title and Langtext' })}
          aria-label={t('boq.edit_section_texts', { defaultValue: 'Edit title and Langtext' })}
          data-testid="section-edit-texts"
        >
          <FileText size={10} />
        </button>
      )}

      {!renaming && !readOnly && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            startRename();
          }}
          className="shrink-0 h-5 flex items-center gap-0.5 px-1.5 rounded
                     text-[10px] font-medium
                     text-content-tertiary hover:text-oe-blue
                     bg-transparent hover:bg-oe-blue-subtle
                     opacity-0 group-hover/section:opacity-100
                     transition-all"
          title={t('boq.rename_section', { defaultValue: 'Rename section' })}
          aria-label={t('boq.rename_section', { defaultValue: 'Rename section' })}
        >
          <Pencil size={10} />
        </button>
      )}

      {ctx.onAddSubSection && !readOnly && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            ctx.onAddSubSection!(data.id);
          }}
          className="shrink-0 h-5 flex items-center gap-1 px-2 rounded ring-1 ring-oe-blue
                     text-[10px] font-semibold
                     bg-oe-blue-subtle text-oe-blue-text
                     hover:bg-oe-blue hover:text-white
                     transition-colors"
          title={t('boq.add_sub_section', { defaultValue: 'Add sub-section nested under this section' })}
          aria-label={t('boq.add_sub_section', { defaultValue: 'Add sub-section' })}
        >
          <FolderPlus size={12} />
          {t('boq.sub_section_short', { defaultValue: 'Sub' })}
        </button>
      )}

      {/* Issue #149 — the per-section "Add position" affordance is the most
          common action on a section and MUST be discoverable, so it stays
          visible at all times (not hover-revealed). It targets this exact
          section id, so the new partida lands in this section — never in the
          last one. Rendered as the primary section action; "Sub" sits beside
          it for the rarer nested-section case. */}
      {!readOnly && (
      <button
        onClick={(e) => {
          e.stopPropagation();
          ctx.onAddPosition?.(data.id);
        }}
        className="shrink-0 h-5 flex items-center gap-1 px-2 rounded ring-1 ring-oe-blue
                   text-[10px] font-semibold
                   bg-oe-blue text-white
                   hover:bg-oe-blue/90
                   transition-colors"
        title={t('boq.add_position_to_section', { defaultValue: 'Add position to this section' })}
        aria-label={t('boq.add_position_to_section', { defaultValue: 'Add position to this section' })}
      >
        <Plus size={12} />
        {t('boq.add_position', { defaultValue: 'Add Position' })}
      </button>
      )}

      {(ctx as FullGridContext | undefined)?.onDeleteSection && !readOnly && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            // Confirmation is handled by the parent BOQEditorPage via
            // useConfirm/ConfirmDialog — keeps modal lifecycle out of
            // ag-grid cell renderers (which mount/unmount unpredictably).
            (ctx as FullGridContext).onDeleteSection!(data.id);
          }}
          // Always drawn, dimmed at rest: a control that only hover reveals
          // does not exist on a touch screen, and a section once added could
          // not be removed there. Full strength on hover and keyboard focus.
          className="shrink-0 h-6 w-6 flex items-center justify-center rounded
                     text-content-tertiary hover:text-semantic-error
                     bg-transparent hover:bg-semantic-error-bg
                     opacity-50 group-hover/section:opacity-100 focus-visible:opacity-100
                     focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-semantic-error/60
                     transition-all"
          title={t('boq.delete_section', { defaultValue: 'Delete section with all positions' })}
          aria-label={t('boq.delete_section', { defaultValue: 'Delete section with all positions' })}
        >
          <Trash2 size={12} />
        </button>
      )}

      {/* A role that may add a section but not delete one still gets the
          control where it expects it. It is marked unavailable and a click
          says why, where a missing button would only look like a defect. */}
      {!(ctx as FullGridContext | undefined)?.onDeleteSection && !readOnly
        && (ctx as FullGridContext | undefined)?.onDeleteDenied && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            (ctx as FullGridContext).onDeleteDenied!();
          }}
          aria-disabled="true"
          className="shrink-0 h-6 w-6 flex items-center justify-center rounded
                     text-content-tertiary bg-transparent opacity-40 cursor-not-allowed
                     focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border"
          title={t('boq.delete_needs_editor', {
            defaultValue: 'Your role can add and edit rows but not delete them. Ask a project administrator for the editor role.',
          })}
          aria-label={t('boq.delete_section_unavailable', { defaultValue: 'Delete section (not available for your role)' })}
        >
          <Trash2 size={12} />
        </button>
      )}

      {/* The same actions button the position rows carry, opening the section
          context menu (add position, sub-section, collapse, delete) for
          anyone who does not know about right-click, or has none. */}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          ctx.onShowContextMenu?.(e, 'section', data);
        }}
        className="shrink-0 flex h-6 w-6 items-center justify-center rounded
                   text-content-tertiary hover:text-content-primary
                   hover:bg-surface-tertiary
                   focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue
                   transition-all"
        title={t('boq.section_actions', { defaultValue: 'Section actions' })}
        // Named per section: a screen reader lists every row's button, and
        // twenty identical "Section actions" say nothing about which is which.
        aria-label={t('boq.section_actions_named', {
          defaultValue: 'Actions for section {{name}}',
          name: description || ordinal,
        })}
        aria-haspopup="menu"
      >
        <MoreHorizontal size={14} />
      </button>

      {/* Issue #157 (skolodi) — FX-missing warning at the section level.
          Bubbled up by BOQGrid's collectFxWarnings: when any descendant
          resource is priced in a currency the project has no FX rate for,
          the section subtotal silently sums it in raw units, so a
          currency change appears not to update. Surface this as an amber
          badge next to the subtotal with a click target that opens
          Project Settings → FX Rates (same handler the resource-row "set
          FX" button uses). */}
      {Array.isArray((data as { _fxWarnings?: unknown })._fxWarnings) &&
        ((data as { _fxWarnings: string[] })._fxWarnings.length > 0) && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              ctx.onOpenFxRateSettings?.();
            }}
            className="shrink-0 inline-flex items-center gap-1 h-5 px-2 rounded
                       text-[10px] font-semibold
                       bg-semantic-warning-bg text-semantic-warning
                       hover:bg-semantic-warning-bg
                       ring-1 ring-semantic-warning
                       transition-colors"
            title={t('boq.section_fx_missing_tooltip', {
              defaultValue:
                'Section total may be incorrect - no FX rate for: {{codes}}. Click to set rates.',
              codes: fmtList((data as { _fxWarnings: string[] })._fxWarnings),
            })}
            aria-label={t('boq.section_fx_missing_tooltip', {
              defaultValue:
                'Section total may be incorrect - no FX rate for: {{codes}}. Click to set rates.',
              codes: fmtList((data as { _fxWarnings: string[] })._fxWarnings),
            })}
          >
            <AlertTriangle size={12} strokeWidth={2.2} />
            <span>
              {t('boq.section_fx_missing_short', {
                defaultValue: 'set FX: {{codes}}',
                codes: fmtList((data as { _fxWarnings: string[] })._fxWarnings),
              })}
            </span>
          </button>
        )}

      {/* Share of the whole estimate - helps the estimator see at a glance
          which sections carry the money. Ratio of the section subtotal to
          the project direct cost, so it is currency-invariant. Hidden when
          the basis is unknown or zero. */}
      {typeof ctx.sectionTotalBasis === 'number' &&
        ctx.sectionTotalBasis > 0 &&
        Number.isFinite(subtotal) && (
          <span
            className="shrink-0 inline-flex items-center h-4 px-1.5 rounded-full
                       bg-oe-blue-subtle text-oe-blue-text text-[10px] font-semibold
                       tabular-nums cursor-help"
            title={t('boq.section_pct_of_total_tip', {
              defaultValue: 'This section is {{pct}}% of the project direct cost.',
              pct: Math.round((subtotal / ctx.sectionTotalBasis) * 100),
            })}
          >
            {Math.round((subtotal / ctx.sectionTotalBasis) * 100)}%
          </span>
        )}

      <span className="shrink-0 text-xs font-semibold text-content-primary tabular-nums pl-2">
        {formattedSubtotal}
      </span>
    </div>
    {textShown && longText && (
      <div className="pr-6 pb-2" style={{ paddingLeft: textIndent }}>
        <LangtextBlock
          text={longText}
          clamp={!textFull}
          onOpen={openTexts}
          title={openTexts ? t('boq.langtext_dblclick_hint', { defaultValue: 'Double-click to edit the Langtext' }) : undefined}
          testId="section-long-text-body"
        />
      </div>
    )}
    </div>
  );
}

/* ── Grid Context ────────────────────────────────────────────────────
 * Unified context passed via AG Grid's `context` prop.
 * Contains all callbacks + formatting helpers.
 * ──────────────────────────────────────────────────────────────────── */

export interface ActionsContext {
  onDeletePosition: (id: string) => void;
  onSaveToDatabase: (id: string) => void;
  onAddComment: (id: string) => void;
  onOpenCostDbForPosition: (id: string) => void;
  onAddManualResource: (positionId: string) => void;
  onDuplicatePosition: (positionId: string) => void;
  onShowContextMenu: (e: React.MouseEvent, rowType: ContextMenuTarget, data: Record<string, unknown>) => void;
  anomalyMap?: Map<string, { severity: string; message: string; suggestion: number }>;
}

export type ContextMenuTarget = 'position' | 'resource' | 'section' | 'addResource' | 'footer';

export interface ResourceGridContext {
  expandedPositions: Set<string>;
  onToggleResources: (positionId: string) => void;
  onRemoveResource: (positionId: string, resourceIndex: number) => void;
  onUpdateResource: (positionId: string, resourceIndex: number, field: string, value: number | string) => void;
  /** Update multiple fields of a resource in ONE mutation. Use when two fields must
   *  change atomically (e.g. renaming a catalogued resource also clears its code).
   *  Without this, two sequential `onUpdateResource` calls race on the React Query
   *  cache and the second silently overwrites the first. */
  onUpdateResourceFields?: (positionId: string, resourceIndex: number, fields: Record<string, number | string>) => void;
  /** Switch how a position's resource quantities are entered (issue #555). */
  onSetResourceBasis?: (positionId: string, basis: ResourceQuantityBasis) => void;
  onSaveResourceToCatalog: (positionId: string, resourceIndex: number) => void;
  /** Save a variant-header synthetic row to the user's catalog under the
   *  user-edited custom name. Reads the chosen variant off the position
   *  directly (no resource index — the variant row is synthetic). */
  onSaveVariantHeaderToCatalog?: (positionId: string, customName: string) => void;
  /** Edit qty / rate on the variant-header synthetic row. The row mirrors
   *  the parent position, so qty edits flow into ``position.quantity``
   *  and rate edits into ``position.unit_rate`` (clearing the
   *  ``metadata.variant`` snapshot so the row "becomes a regular article"
   *  with a manually-overridden rate, per the user's spec). */
  onUpdateVariantHeader?: (positionId: string, fields: { quantity?: number; unit_rate?: number }) => void;
  onOpenCostDbForPosition: (positionId: string) => void;
  onOpenCatalogForPosition: (positionId: string) => void;
  /**
   * Re-pick the variant on an already-added resource row (v2.6.26+).
   * Surfaces the existing CWICR ``VariantPicker`` against the resource's
   * cached ``available_variants`` array, then PATCHes the backend.
   * Optional — when omitted, the row's re-pick pill is not rendered
   * (graceful degrade for grids that haven't wired the callback).
   */
  onRepickResourceVariant?: (
    positionId: string,
    resourceIndex: number,
    variantCode: string,
  ) => void;
  /**
   * One-shot signal that drives the auto-open of an ``EditableResourceRow``'s
   * VariantPicker after the user clicks the position-description "V" icon.
   * The DescriptionCellRenderer fires ``onOpenVariantPickerFor`` which sets
   * this signal AND ensures the position is expanded; the row whose
   * (positionId, resourceIdx) matches consumes the signal in a mount
   * effect, opens its picker, and calls ``onClearOpenVariantPicker`` so the
   * signal is not re-fired on the next render.
   */
  openVariantPickerFor?: { positionId: string; resourceIdx: number } | null;
  onClearOpenVariantPicker?: () => void;
  /** Click handler for the position-description "V" icon — see above.
   *  Used when the position has at least one resource with cached
   *  ``available_variants``. Expands the resource panel and signals the
   *  matching ``EditableResourceRow`` to auto-open its picker. */
  onOpenVariantPickerFor?: (positionId: string, resourceIdx: number) => void;
  /** Position-level fallback for the "V" icon: legacy CWICR position-mode
   *  applies stash the variant catalog on ``position.metadata.cost_item_variants``
   *  with no per-resource cache. Click here renders a portal-anchored
   *  VariantPicker against those catalog entries; ``onApply`` calls
   *  ``onRepickPositionVariant`` so the position's ``unit_rate`` /
   *  ``metadata.variant`` flip directly. ``anchorEl`` is the V button
   *  itself so the popover positions correctly. */
  onOpenPositionVariantPicker?: (positionId: string, anchorEl: HTMLElement | null) => void;
  /** Issue #105 — when a resource is in a foreign currency that has no FX
   *  rate configured for the project, the warning badge becomes clickable
   *  and routes the user straight to Project Settings → FX Rates. */
  onOpenFxRateSettings?: () => void;
  currencySymbol: string;
  currencyCode: string;
  locale: string;
  fmt: Intl.NumberFormat;
  t: (key: string, options?: Record<string, string | number>) => string;
}

/**
 * Issue #435 - what one line of a variation's bill says about its provenance,
 * in the shape the ordinal cell paints it. Built by the host (BOQEditorPage)
 * from the request's trace rows, translated there, so this renderer stays
 * ignorant of the variations module.
 */
export interface VariationLineTraceBadge {
  /** 'added' | 'removed' | 'modified' - drives the chip colour. */
  kind: string;
  /** True when the line names a contract line or an estimate position. */
  traced: boolean;
  /** One or two characters shown in the chip. */
  short: string;
  /** Tooltip and accessible name. */
  title: string;
}

export type FullGridContext = ActionsContext & ResourceGridContext & SectionGroupContext & {
  /** The bill is locked: renderers show values and offer no write. */
  readOnly?: boolean;
  /** Project of the bill; the unit picker remembers its "More units" picks per project. */
  projectId?: string | null;
  /** Units system of the project's market (falls back to the tenant default). */
  unitsSystem?: UnitsSystem;
  /**
   * Issue #435 - present only when the bill belongs to a variation request.
   * Keyed by position id; a line missing from the map is untraced and paints
   * `variationUntracedBadge`. Undefined on an estimating bill, where the
   * chip has no meaning and is not shown.
   */
  variationTraces?: Record<string, VariationLineTraceBadge>;
  variationUntracedBadge?: VariationLineTraceBadge;
  /** Langtext mode from the toolbar: compact = off (Kurztext only),
   *  comfortable = first two lines of the Langtext, tall = full Langtext. */
  descDensity?: 'compact' | 'comfortable' | 'tall';
  /** Open the Kurztext / Langtext editor panel on a position or section. */
  onOpenTextEditor?: (rowId: string, focus?: 'short' | 'long') => void;
  /** Sections whose Langtext is unfolded in full regardless of the mode. */
  expandedSectionTexts?: Set<string>;
  onToggleSectionText?: (sectionId: string) => void;
  /** When the dedicated Material/Labor/Equipment % columns are shown, the
   *  description cell hides its inline cost-driver split pill to avoid
   *  showing the same figures twice. */
  showResourceSplit?: boolean;
  /** Show the compact inline cost-driver split pill in the description cell.
   *  Set by the toolbar's tri-state button only in its `pill` position. */
  showResourceSplitPill?: boolean;
  /**
   * Render the inline AI copilot panel for a position id. Supplied by the host
   * (BOQEditorPage) so this renderer stays decoupled from the copilot
   * component; called by ResourceFullWidthRenderer for the injected copilot row.
   */
  renderInlineCopilot?: (positionId: string) => JSX.Element | null;
  onApplyAnomalySuggestion?: (positionId: string, suggestedRate: number) => void;
  /** First ready BIM model ID for the current project (used for mini 3D previews). */
  bimModelId?: string | null;
  /** Update a BOQ position — used by QuantityCellRenderer to apply BIM quantities. */
  onUpdatePosition?: (id: string, data: Record<string, unknown>, oldData: Record<string, unknown>) => void;
  /** Highlight linked BIM elements in the 3D viewer (triggered from ordinal badge). */
  onHighlightBIMElements?: (elementIds: string[]) => void;
  /** Open the project's BIM model to pick elements for a position that has
   *  no model links yet. Absent on a locked bill. */
  onLinkFromModel?: (positionId: string) => void;
  /** Issue #592: id of the bill, for the quantity-link writes of the ouvrage panels. */
  boqId?: string;
  /** Issue #592: quantity links of the bill by position id. */
  quantityLinksByPosition?: Map<string, QuantityLink[]>;
  /** Issue #592: line warnings by position id; per section the count of warning lines below. */
  quantityLinkWarnings?: { lines: Map<string, LinkWarning>; sections: Map<string, number> };
  /** Delete a section with all its child positions. */
  onDeleteSection?: (sectionId: string) => void;
  /** Set instead of ``onDeleteSection`` when the caller's role may edit the
   *  bill but not delete from it: says so, rather than leave no control. */
  onDeleteDenied?: () => void;
  /** Reorder sections via drag-and-drop. */
  onReorderSections?: (fromId: string, toId: string) => void;
  /** Issue #90: persist a Quantity-cell formula on the row's metadata. */
  onFormulaApplied?: (positionId: string, formula: string, result: number) => void;
  /**
   * RFC 37 / Issue #93 — project-level FX template used by the per-resource
   * currency picker. Empty / undefined ⇒ single-currency project.
   */
  fxRates?: { currency: string; rate: number; label?: string }[];
  /**
   * Issue #157 (skolodi) — persist an FX rate the estimator types in the
   * resource currency popover straight into the PROJECT ``fx_rates`` so the
   * section subtotal (which converts only via project rates), the backend
   * rollup, and every export agree. ``code`` is the foreign currency,
   * ``rate`` is "1 unit of code = rate units of base". When omitted the
   * popover edit only updates the device-local global FX store.
   */
  onUpsertProjectFxRate?: (code: string, rate: number) => void;
  /**
   * Live BOQ positions — used by full-width resource rows to render
   * per-resource custom-field values (read-only) without a separate
   * round-trip. Optional; when omitted, custom-column slots on resource
   * rows render empty placeholders that still preserve grid alignment.
   */
  positions?: Position[];
  /** Custom column definitions — used to map ``custom_*`` colIds back to
   *  the stored ``custom_fields`` key. Optional. */
  customColumns?: { name: string; display_name?: string }[];
  /**
   * ── Imperial-units display seam (Issue #285).
   * Measurement-system-aware quantity API (built once by BOQGrid via
   * ``useDisplayQuantity``). Renderers convert a metric-canonical
   * quantity for DISPLAY (``convert`` / ``unitFor``) and re-express the
   * paired per-unit rate reciprocally (``convertRate``) so the line
   * reconciles (2.31 m @ 50/m -> 7.58 ft @ 15.24/ft, total unchanged).
   * Inline editors on full-width resource / variant rows convert the
   * typed value back to metric storage (``toMetric`` / ``toMetricRate``)
   * before committing. Undefined ⇒ metric pass-through (helpers are
   * identity for metric / unmapped units, so callers use them
   * unconditionally once present). The money TOTAL is never converted.
   */
  displayQuantity?: DisplayQuantityApi;
};

/* ── Actions Cell Renderer ────────────────────────────────────────── */

export function ActionsCellRenderer(params: ICellRendererParams) {
  const { data, context } = params;
  const ctx = context as FullGridContext | undefined;

  if (!data || data._isSection || data._isFooter) return null;

  const t = ctx?.t ?? ((key: string, opts?: Record<string, string | number>) => (opts?.defaultValue as string) ?? key);
  const commentCount = countComments(data.metadata as Record<string, unknown> | undefined);
  const anomaly = ctx?.anomalyMap?.get(data.id as string);

  return (
    <div className="flex items-center justify-end gap-0.5 h-full w-full pr-1">
      {/* Anomaly warning badge */}
      {anomaly && (
        <span
          className={`flex h-4 items-center px-1 rounded shrink-0 ${
            anomaly.severity === 'error'
              ? 'bg-semantic-error-bg text-semantic-error'
              : 'bg-semantic-warning-bg text-semantic-warning'
          }`}
          title={anomaly.message}
        >
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" className="shrink-0">
            <path d="M8 1L1 14h14L8 1z" fill="currentColor" opacity="0.8" />
            <path d="M7.5 6v4h1V6h-1zm0 5v1h1v-1h-1z" fill="white" />
          </svg>
        </span>
      )}
      {/* Comment count badge */}
      {commentCount > 0 && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            ctx?.onAddComment?.(data.id as string);
          }}
          className="flex h-4 items-center gap-0.5 px-1 rounded bg-semantic-warning-bg text-semantic-warning
                     dark:bg-amber-900/30 dark:text-amber-400
                     hover:bg-semantic-warning-bg transition-colors shrink-0"
          title={t('boq.comment_count', { defaultValue: '{{count}} comment(s)', count: commentCount })}
          aria-label={t('boq.comment_count', { defaultValue: '{{count}} comment(s)', count: commentCount })}
        >
          <span className="text-2xs font-semibold tabular-nums">{commentCount}</span>
        </button>
      )}
      {/* More actions button — triggers context menu */}
      <button
        onClick={(e) => {
          e.stopPropagation();
          ctx?.onShowContextMenu?.(e, 'position', data);
        }}
        className="flex h-6 w-6 items-center justify-center rounded
                   text-content-tertiary/50 hover:text-content-primary
                   hover:bg-surface-tertiary transition-all"
        title={t('common.actions', { defaultValue: 'Actions' })}
        aria-label={t('common.actions', { defaultValue: 'Actions' })}
      >
        <MoreHorizontal size={14} />
      </button>
    </div>
  );
}

/* ── Expand / Collapse Resources Cell Renderer (own non-editable column) */

export function ExpandCellRenderer(params: ICellRendererParams) {
  const { data, context } = params;
  const ctx = context as FullGridContext | undefined;

  if (!data || data._isSection || data._isFooter || data._isResource || data._isAddResource) return null;

  const t = ctx?.t ?? ((key: string, opts?: Record<string, string>) => (opts?.defaultValue as string) ?? key);
  const hasResources = Array.isArray(data.metadata?.resources) && data.metadata.resources.length > 0;
  const hasLongText = getGaebLongText(data.metadata) !== null;
  if (!hasResources && !hasLongText) return null;

  const resCount = Array.isArray(data.metadata?.resources)
    ? data.metadata.resources.length
    : 0;
  const isExpanded = ctx?.expandedPositions?.has(data.id) ?? false;
  const expandTitle = !hasResources
    ? isExpanded
      ? t('boq.langtext_hide', { defaultValue: 'Hide full Langtext' })
      : t('boq.langtext_show', { defaultValue: 'Show full Langtext' })
    : isExpanded
    ? t('boq.collapse_resources', { defaultValue: 'Collapse {{count}} resources', count: resCount })
    : t('boq.expand_resources', { defaultValue: 'Show {{count}} resources', count: resCount });

  // Solid theme tokens ONLY. `--oe-blue` is a hex-valued CSS variable, so
  // Tailwind opacity modifiers over it (`bg-oe-blue/10`, `ring-oe-blue/30`)
  // emit `rgb(#0071e3 / 0.1)` — invalid CSS the browser drops, leaving the
  // chip transparent + ring-less (it read as "missing"). Every class here
  // is a real solid token. Modern soft-affordance: a low-contrast tinted
  // chip at rest (calm, not loud), full blue only on hover/expanded so
  // it's still unmistakably a control. Size pinned inline so it can never
  // collapse to icon width.
  return (
    <div className="flex items-center justify-center h-full w-full">
      <button
        // One-click expand. Fire on mousedown, which runs BEFORE the blur that
        // commits an in-progress cell edit and re-renders the rows — that
        // re-render used to unmount this button between mousedown and mouseup,
        // so the native click never fired and only the SECOND click worked.
        // preventDefault stops the button stealing focus. The onClick path runs
        // only for keyboard activation (detail === 0) so a real mouse click,
        // already handled by mousedown, never double-toggles (which would net
        // to a no-op).
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          e.preventDefault();
          ctx?.onToggleResources?.(data.id);
        }}
        onClick={(e) => {
          if (e.detail === 0) ctx?.onToggleResources?.(data.id);
        }}
        style={{ width: 22, height: 22 }}
        className={`shrink-0 flex items-center justify-center rounded-md ring-1 transition-colors cursor-pointer hover:bg-oe-blue hover:text-white hover:ring-oe-blue ${
          isExpanded
            ? 'bg-oe-blue-subtle text-oe-blue-text ring-oe-blue'
            : 'bg-oe-blue-subtle text-oe-blue-text ring-oe-blue-subtle'
        }`}
        title={expandTitle}
        aria-label={expandTitle}
        aria-expanded={isExpanded}
      >
        {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
      </button>
    </div>
  );
}

/* ── Scope-of-work (i) hint ─────────────────────────────────────────
 *  Inline (i) icon shown next to the position description when the
 *  underlying cost item carried a non-empty ``scope_of_work`` list
 *  (sourced from CWICR's ``work_composition_text`` column — the
 *  ordered steps describing HOW the position is performed). Clicking
 *  the icon opens a portaled popover with the steps as a bullet list.
 *
 *  Portal-positioned because AG Grid cells have ``overflow: hidden``
 *  that would otherwise clip the popover. Closes on outside click,
 *  Esc, or scroll. No new dependencies — uses the already-imported
 *  ``Info`` icon, ``createPortal``, and lucide ``X``. ───────────── */
function ScopeOfWorkHint({
  steps,
  longText,
  t,
}: {
  steps: string[];
  /** GAEB Langtext: when set the popover shows this text instead of the steps. */
  longText?: string;
  t: (key: string, opts?: Record<string, string | number>) => string;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocMouseDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (popRef.current?.contains(target)) return;
      if (btnRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    const onScroll = () => setOpen(false);
    document.addEventListener('mousedown', onDocMouseDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mousedown', onDocMouseDown);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [open]);

  const onClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (open) {
      setOpen(false);
      return;
    }
    if (btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      setPos({ top: rect.bottom + 4, left: rect.left });
    }
    setOpen(true);
  };

  const label = longText
    ? t('boq.gaeb_long_text', { defaultValue: 'Langtext' })
    : t('boq.scope_of_work_label', {
        defaultValue: 'What work is included in this rate',
      });

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        tabIndex={-1}
        onClick={onClick}
        onMouseDown={(e) => e.stopPropagation()}
        className="shrink-0 ml-1 inline-flex items-center justify-center
                   text-content-tertiary hover:text-content-secondary
                   transition-colors cursor-help outline-none
                   focus-visible:ring-1 focus-visible:ring-oe-blue rounded-sm"
        title={label}
        aria-label={label}
        aria-expanded={open}
        data-testid={longText ? 'boq-long-text-hint' : 'boq-scope-of-work-hint'}
      >
        <Info size={12} strokeWidth={2} />
      </button>
      {open && pos && createPortal(
        <div
          ref={popRef}
          role="tooltip"
          className="fixed z-tooltip w-[320px] max-w-[90vw]
                     rounded-lg border border-border-light bg-surface-primary
                     shadow-lg p-3 text-xs text-content-secondary"
          style={{ top: pos.top, left: pos.left }}
          onMouseDown={(e) => e.stopPropagation()}
        >
          <div className="oe-overline mb-1.5">
            {label}
          </div>
          {longText ? (
            <div className="whitespace-pre-wrap break-words leading-relaxed max-h-[280px] overflow-auto text-content-primary">
              {longText}
            </div>
          ) : (
            <ul className="list-disc pl-4 space-y-1 leading-relaxed max-h-[280px] overflow-auto">
              {steps.map((step, i) => (
                <li key={i} className="text-content-primary">
                  {step}
                </li>
              ))}
            </ul>
          )}
        </div>,
        document.body,
      )}
    </>
  );
}

/* ── Langtext block + text-edit pencil ──────────────────────────────
 *  Both sit inside AG Grid cells of a singleClickEdit grid, so they listen
 *  natively: a click on the Langtext must not open the Kurztext editor, and a
 *  double-click (or the pencil) opens the text panel instead. */
export function LangtextBlock({
  text,
  clamp,
  onOpen,
  title,
  className = '',
  testId = 'boq-long-text-body',
}: {
  text: string;
  clamp: boolean;
  onOpen?: () => void;
  title?: string;
  className?: string;
  testId?: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const stop = (e: Event) => e.stopPropagation();
    const open = (e: Event) => {
      e.stopPropagation();
      e.preventDefault();
      openRef.current?.();
    };
    node.addEventListener('click', stop);
    node.addEventListener('dblclick', open);
    return () => {
      node.removeEventListener('click', stop);
      node.removeEventListener('dblclick', open);
    };
  }, []);
  return (
    <div
      ref={ref}
      data-testid={testId}
      title={title}
      className={`border-l-2 border-border pl-2 text-xs font-normal normal-case tracking-normal leading-[18px] text-content-secondary whitespace-pre-wrap break-words ${
        clamp ? 'line-clamp-2' : ''
      } ${onOpen ? 'cursor-text' : ''} ${className}`}
    >
      {text}
    </div>
  );
}

function TextEditButton({ onOpen, label }: { onOpen: () => void; label: string }) {
  const ref = useRef<HTMLButtonElement | null>(null);
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const open = (e: Event) => {
      e.stopPropagation();
      e.stopImmediatePropagation();
      e.preventDefault();
      openRef.current();
    };
    const stop = (e: Event) => {
      e.stopPropagation();
      e.stopImmediatePropagation();
    };
    node.addEventListener('pointerdown', open, true);
    node.addEventListener('mousedown', stop, true);
    node.addEventListener('click', stop, true);
    return () => {
      node.removeEventListener('pointerdown', open, true);
      node.removeEventListener('mousedown', stop, true);
      node.removeEventListener('click', stop, true);
    };
  }, []);
  return (
    <button
      ref={ref}
      type="button"
      tabIndex={-1}
      title={`${label} (Alt+L)`}
      aria-label={label}
      data-testid="boq-edit-texts"
      style={{ position: 'relative', zIndex: 10 }}
      className="shrink-0 inline-flex h-[18px] w-[18px] items-center justify-center rounded
                 text-content-tertiary hover:text-oe-blue hover:bg-oe-blue-subtle
                 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 transition-opacity"
    >
      <Pencil size={12} />
    </button>
  );
}

/* ── Description + CWICR Variant Badge ────────────────────────────── */

/**
 * Position-description renderer that surfaces a CWICR abstract-resource
 * marker when the position was applied from a cost item that carries
 * variants (concrete C25 / C30 / C35, …).  Two visual states:
 *
 *   • `metadata.variant = { label, price, index }` → user picked a
 *     specific variant.  Renders a bold blue pill "Variant: <label>"
 *     so the choice is unmistakable at a glance.
 *
 *   • `metadata.variant_default ∈ {"mean","median"}` → user accepted
 *     the auto-suggested rate without picking.  Renders a softer
 *     amber pill "Default · refine ▾" prompting the user to click and
 *     pick a real variant.
 *
 * The pill itself is decorative (pointer-events: none on the inner
 * text) — actual variant editing happens via the inline picker on the
 * unit_rate cell.  The description cell remains plain-text editable;
 * the renderer only owns the read-only view.
 */
export function DescriptionCellRenderer(params: ICellRendererParams) {
  const { data, value, context } = params;
  const ctx = context as FullGridContext | undefined;
  const t =
    ctx?.t ??
    ((key: string, opts?: Record<string, string | number>) =>
      (opts?.defaultValue as string) ?? key);

  // Hooks must run unconditionally (Rules of Hooks) — declared up here
  // so the bail-out below for non-position rows doesn't change the hook
  // call order between renders. ``positionId`` is intentionally derived
  // safely with optional chaining so the hook deps stay stable for non-
  // position rows too.
  const positionId = (data?.id as string | undefined) ?? '';
  const handleVClick = useCallback(() => {
    if (!positionId) return;
    ctx?.onToggleResources?.(positionId);
  }, [ctx, positionId]);
  const vBtnRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    const node = vBtnRef.current;
    if (!node) return;
    // CAPTURE-phase listener so we run BEFORE any AG Grid handler —
    // both React synthetic onClick and AG Grid's native cell-level
    // mousedown listeners are bubble-phase, so a capture-phase
    // pointerdown wins the race unconditionally regardless of which
    // library happened to register first. Previously relied on
    // ``nativeEvent.stopImmediatePropagation()`` in onClick + onMouseDown
    // — that proved unreliable when the description column was editable
    // and AG Grid attached its listener earlier in the event chain.
    // Reported: still not working, possibly overlapped by something.
    const stopAndToggle = (e: Event) => {
      e.stopPropagation();
      e.stopImmediatePropagation();
      e.preventDefault();
      handleVClick();
    };
    const stopOnly = (e: Event) => {
      e.stopPropagation();
      e.stopImmediatePropagation();
    };
    node.addEventListener('pointerdown', stopAndToggle, true);
    node.addEventListener('mousedown', stopOnly, true);
    node.addEventListener('click', stopOnly, true);
    return () => {
      node.removeEventListener('pointerdown', stopAndToggle, true);
      node.removeEventListener('mousedown', stopOnly, true);
      node.removeEventListener('click', stopOnly, true);
    };
  }, [handleVClick]);

  // Sections + footer + resource rows have their own renderers; bail
  // out cleanly so AG Grid falls back to the default text rendering
  // for those (driven by `colDef.cellClass`).
  if (!data || data._isSection || data._isFooter || data._isResource || data._isAddResource) {
    return <span>{value ?? ''}</span>;
  }

  // Strip legacy "(Variant: …)" trailing parenthetical — variant choice
  // is already displayed via the blue Variant pill on this row, so the
  // duplicated text is just noise on legacy applies.
  const displayValue = designRecordText(t as never, stripVariantSuffix(value as string | null | undefined));

  // Langtext mode: off keeps the single truncated Kurztext line; "first
  // lines" clamps Kurztext and Langtext to two lines each; full (or a row
  // unfolded by its chevron) shows both whole. getRowHeight sizes the row to
  // match, so nothing scrolls inside a cell.
  const textMode = ctx?.descDensity ?? 'comfortable';
  const rowUnfolded = ctx?.expandedPositions?.has(positionId) ?? false;
  const descMultiline = textMode !== 'compact' || rowUnfolded;
  const textFull = textMode === 'tall' || rowUnfolded;
  const descTextCls = !descMultiline
    ? // flex-1 + min-w-24: the position text keeps the room, the chips beside it shrink first.
      'truncate min-w-24 flex-1'
    : `whitespace-pre-wrap break-words min-w-24 flex-1 ${textFull ? '' : 'line-clamp-2'}`;
  const descAlignCls = descMultiline ? 'items-start leading-[18px]' : 'items-center';

  const meta = (data.metadata ?? {}) as Record<string, unknown>;
  const variant = (meta as { variant?: { label?: string; price?: number; index?: number } }).variant;
  const variantDefault = (meta as { variant_default?: 'mean' | 'median' }).variant_default;
  const hasVariant = !!variant && typeof variant.label === 'string' && typeof variant.price === 'number';
  const hasDefault = !hasVariant && (variantDefault === 'mean' || variantDefault === 'median');

  // Scope-of-work hint — non-empty list sourced from the catalog when
  // the position was applied from CWICR (universal scope detector:
  // non-empty ``work_composition_text`` + empty ``resource_name``).
  // We render an inline (i) icon that opens a portaled bullet-list
  // popover; absent metadata = no icon, no chrome.
  const scopeRaw = (meta as { scope_of_work?: unknown }).scope_of_work;
  const scopeSteps: string[] = Array.isArray(scopeRaw)
    ? scopeRaw.filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
    : [];
  const gaebLongText = getGaebLongText(meta);
  // With the Langtext hidden, the (i) popover still lets it be read in place.
  const longTextHidden = !!gaebLongText && !descMultiline;
  const scopeHint = scopeSteps.length > 0 || longTextHidden ? (
    <>
      {longTextHidden ? <ScopeOfWorkHint steps={[]} longText={gaebLongText!} t={t} /> : null}
      {scopeSteps.length > 0 ? <ScopeOfWorkHint steps={scopeSteps} t={t} /> : null}
    </>
  ) : null;
  const descBody = <span className={descTextCls}>{displayValue}</span>;
  const openTexts = ctx?.onOpenTextEditor && positionId
    ? () => ctx.onOpenTextEditor!(positionId, 'long')
    : undefined;
  const editLabel = t('boq.edit_texts', { defaultValue: 'Edit Kurztext and Langtext' });
  const longBlock = gaebLongText && descMultiline ? (
    <LangtextBlock
      text={gaebLongText}
      clamp={!textFull}
      onOpen={openTexts}
      title={openTexts ? t('boq.langtext_dblclick_hint', { defaultValue: 'Double-click to edit the Langtext' }) : undefined}
      className="mt-1"
    />
  ) : null;
  const editBtn = openTexts ? <TextEditButton onOpen={openTexts} label={editLabel} /> : null;
  // Kurztext line(s) on top, Langtext under it, the edit pencil at the right.
  const withTexts = (head: JSX.Element): JSX.Element => {
    if (!longBlock && !editBtn) return head;
    return (
      <div className={`flex w-full min-w-0 gap-1 ${descMultiline ? 'items-start py-[5px]' : 'items-center h-full'}`}>
        <div className="flex min-w-0 flex-1 flex-col">
          {head}
          {longBlock}
        </div>
        {editBtn}
      </div>
    );
  };

  /* ── "V" icon — surfaces when EITHER:
   *     (a) at least one resource on this position carries cached
   *         ``available_variants`` (>= 2) [resource-mode applies], OR
   *     (b) the position itself has ``metadata.cost_item_variants``
   *         (>= 2) [legacy position-mode CWICR applies — the catalog
   *         was stashed at position level, not per-resource].
   *
   *     Click in case (a): expand resource panel + auto-open picker on
   *     that resource (in-place re-pick, fans through onRepickResourceVariant).
   *     Click in case (b): open a position-level picker anchored to the
   *     V button itself; on apply, the position's unit_rate + metadata.variant
   *     flip directly via onRepickPositionVariant.
   *
   *     The icon stays even when a variant is already picked so the user
   *     can re-pick from the same affordance. */
  const resourcesArr = (meta as { resources?: unknown[] }).resources;
  const variantResourceIdx = Array.isArray(resourcesArr)
    ? resourcesArr.findIndex((r) => {
        if (!r || typeof r !== 'object') return false;
        const av = (r as { available_variants?: unknown }).available_variants;
        return Array.isArray(av) && av.length >= 2;
      })
    : -1;
  const hasResourceVariants = variantResourceIdx >= 0;

  const posLevelVariants = (meta as { cost_item_variants?: unknown }).cost_item_variants;
  const hasPositionVariants =
    Array.isArray(posLevelVariants) && posLevelVariants.length >= 2;

  const hasVariantResource = hasResourceVariants || hasPositionVariants;

  const variantIconButton = hasVariantResource ? (
    <button
      ref={vBtnRef}
      type="button"
      // Keep the button out of AG Grid's keyboard-navigation tab order
      // so the description cell's editor doesn't try to claim focus when
      // the V badge is clicked. Capture-phase listener handles activation.
      tabIndex={-1}
      // Stack above any AG Grid focus / selection overlay that may sit
      // on top of the cell content (cause of the "nothing happens" case
      // where the click landed on an invisible overlay).
      style={{ position: 'relative', zIndex: 10 }}
      className="shrink-0 inline-flex h-[18px] w-[18px] items-center justify-center
                 rounded-md cursor-pointer
                 bg-violet-50 dark:bg-violet-900/30
                 text-violet-700 dark:text-violet-300
                 text-[11px] font-bold leading-none
                 ring-1 ring-violet-200 dark:ring-violet-700/50
                 hover:bg-violet-100 dark:hover:bg-violet-800/40
                 hover:ring-violet-300 dark:hover:ring-violet-600
                 transition-colors duration-150"
      title={t('boq.position_variant_v_tooltip', {
        defaultValue:
          'This position carries a variant resource - click to expand the resource panel.',
      })}
      aria-label={t('boq.position_variant_v_label', {
        defaultValue: 'Expand resources',
      })}
      data-testid={`position-variant-v-${positionId}`}
    >
      V
    </button>
  ) : null;

  // Assembly-sourced positions carry a structured ``resource_breakdown``
  // (per-type total + pct) that the apply-to-BOQ flow stamps into
  // metadata. Render it as a tiny "60% Mat · 30% Lab · 10% Eq" pill so
  // the estimator sees the cost-driver split without having to expand
  // the resources sub-rows. Skipped silently when the field is absent
  // (manual or non-assembly positions).
  // Compute the cost-driver split from the LIVE ``resources`` array first so
  // the pill stays correct after an inline resource edit, mirroring the grid
  // split-columns. Fall back to the pre-rolled ``resource_breakdown`` when a
  // position carries the rollup but no resources list, OR when the live
  // array yields a zero subtotal (defense in depth - zero-rate resources
  // must not blank a pill the server-side rollup can still supply). Skipped
  // silently when neither source is usable (manual / non-assembly positions).
  const liveResources = (meta as { resources?: unknown }).resources;
  let breakdownEntries: Array<{ rt: string; pct: number }> = [];
  if (Array.isArray(liveResources) && liveResources.length > 0) {
    const totals: Record<string, number> = {};
    let subtotal = 0;
    for (const r of liveResources) {
      if (!r || typeof r !== 'object') continue;
      const rr = r as { type?: string; total?: number; quantity?: number; unit_rate?: number };
      const ttl =
        typeof rr.total === 'number'
          ? rr.total
          : (Number(rr.quantity) || 0) * (Number(rr.unit_rate) || 0);
      if (!Number.isFinite(ttl)) continue;
      const rt = rr.type || 'other';
      totals[rt] = (totals[rt] || 0) + ttl;
      subtotal += ttl;
    }
    if (subtotal > 0) {
      breakdownEntries = Object.entries(totals)
        .map(([rt, ttl]) => ({ rt, pct: Math.round((ttl / subtotal) * 100) }))
        .filter((e) => e.pct > 0)
        .sort((a, b) => b.pct - a.pct);
    }
  }
  if (breakdownEntries.length === 0) {
    const breakdownRaw = (meta as { resource_breakdown?: Record<string, { pct?: number }> })
      .resource_breakdown;
    if (breakdownRaw && typeof breakdownRaw === 'object') {
      breakdownEntries = Object.entries(breakdownRaw)
        .map(([rt, v]) => ({ rt, pct: typeof v?.pct === 'number' ? Math.round(v.pct) : 0 }))
        .filter((e) => e.pct > 0)
        .sort((a, b) => b.pct - a.pct);
    }
  }
  const breakdownPill =
    breakdownEntries.length > 0 && ctx?.showResourceSplitPill ? (
      <span
        className="min-w-0 max-w-[40%] truncate rounded text-2xs font-medium px-1 py-0.5 bg-indigo-50 dark:bg-indigo-900/30 text-indigo-700 dark:text-indigo-300 cursor-help"
        title={t('boq.resource_breakdown_tip', {
          defaultValue: 'Cost driver split - sourced from the linked assembly',
        })}
        data-testid="boq-resource-breakdown-pill"
      >
        {/* Localised driver codes (de: MAT/LOH/GER) so the pill matches the
            resource-split toolbar toggle's vocabulary on the same screen. */}
        {breakdownEntries
          .slice(0, 3)
          .map((e) => `${e.pct}% ${getResourceTypeShortCode(e.rt, t)}`)
          .join(' · ')}
      </span>
    ) : null;

  // ── Price provenance chip ───────────────────────────────────────────
  // Where this line's price came from, so the estimator can trust it or go
  // check the source. Catalogue applies stamp `metadata.cost_item_code` and
  // set source to 'cost_database'; GAEB and CAD imports set their own source.
  // Manual lines carry no provenance, so no chip renders for them (the most
  // common case stays clean). AI-sourced lines are covered by the confidence
  // badge on the ordinal, so they are not repeated here.
  const posSource = typeof data.source === 'string' ? data.source : '';
  const costItemCode =
    (typeof (meta as { cost_item_code?: unknown }).cost_item_code === 'string'
      ? ((meta as { cost_item_code?: string }).cost_item_code as string)
      : '') ||
    (typeof data.reference_code === 'string' ? (data.reference_code as string) : '');
  const lineage = (meta as { provenance?: { source?: unknown; element_ids?: unknown } }).provenance;
  let provenance: { label: string; tip: string } | null = null;
  if (lineage && lineage.source === 'design') {
    provenance = {
      label: t('boq.provenance_design_short', { defaultValue: 'Design' }),
      tip: t('boq.provenance_design', {
        defaultValue: 'Created from the design model: {{count}} elements.',
        count: Array.isArray(lineage.element_ids) ? lineage.element_ids.length : 0,
      }),
    };
  } else if (posSource === 'cost_database') {
    provenance = costItemCode
      ? {
          label: costItemCode,
          tip: t('boq.provenance_catalogue_code', {
            defaultValue: 'Priced from catalogue item {{code}}.',
            code: costItemCode,
          }),
        }
      : {
          label: t('boq.provenance_catalogue_short', { defaultValue: 'Catalogue' }),
          tip: t('boq.provenance_catalogue', { defaultValue: 'Priced from a cost catalogue.' }),
        };
  } else if (posSource === 'gaeb_import') {
    provenance = {
      label: t('boq.provenance_gaeb_short', { defaultValue: 'GAEB' }),
      tip: t('boq.provenance_gaeb', { defaultValue: 'Imported from a GAEB tender file.' }),
    };
  } else if (posSource === 'cad_import') {
    provenance = {
      label: t('boq.provenance_cad_short', { defaultValue: 'CAD' }),
      tip: t('boq.provenance_cad', { defaultValue: 'Imported from a CAD or BIM model.' }),
    };
  }
  const provenanceChip = provenance ? (
    <span
      className="shrink-0 inline-flex items-center gap-0.5 rounded text-[10px] font-medium px-1 py-0.5
                 bg-surface-tertiary text-content-tertiary cursor-help max-w-[140px] truncate"
      title={provenance.tip}
      aria-label={provenance.tip}
      data-testid="boq-provenance-chip"
    >
      <FileText size={10} strokeWidth={2} className="shrink-0" />
      <span className="truncate">{provenance.label}</span>
    </span>
  ) : null;

  // GAEB Bedarfsposition: labelled so nobody reads its amount as part of the total.
  const provis = typeof meta.gaeb_provis === 'string' ? meta.gaeb_provis.trim().toLowerCase() : '';
  const provisChip =
    provis === 'withouttotal' || provis === 'withtotal' ? (
      <span
        className="shrink-0 inline-flex items-center rounded text-[10px] font-medium px-1 py-0.5
                   bg-semantic-warning-bg text-semantic-warning cursor-help"
        title={
          provis === 'withouttotal'
            ? t('boq.provis_without_total_tip', {
                defaultValue: 'Bedarfsposition without total: priced, but not counted in any total.',
              })
            : t('boq.provis_with_total_tip', {
                defaultValue: 'Bedarfsposition with total: counted in the totals.',
              })
        }
        data-testid="boq-provis-chip"
      >
        {t('boq.provis_badge', { defaultValue: 'Optional' })}
      </span>
    ) : null;

  if (!hasVariant && !hasDefault) {
    if (!variantIconButton && !scopeHint && !breakdownPill && !provenanceChip && !provisChip) {
      return withTexts(
        descMultiline ? (
          <span className={`block w-full leading-[18px] whitespace-pre-wrap break-words ${textFull ? '' : 'line-clamp-2'}`}>
            {displayValue}
          </span>
        ) : (
          <span className="truncate">{displayValue}</span>
        ),
      );
    }
    return withTexts(
      <span className={`inline-flex ${descAlignCls} gap-1.5 min-w-0 max-w-full`}>
        {variantIconButton}
        {descBody}
        {scopeHint}
        {breakdownPill}
        {provisChip}
        {provenanceChip}
      </span>,
    );
  }

  const fmt = (n: number) => {
    try {
      // Shared instance keyed on the locale, see reuseNumberFormat in money.ts.
      return reuseNumberFormat(`cell.fixed2|${getNumberLocale()}`, () => new Intl.NumberFormat(getNumberLocale(), {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })).format(n);
    } catch {
      return String(n);
    }
  };

  if (hasVariant) {
    // Variant choice is surfaced through the V button + the synthetic
    // VARIANT row inside the expanded resource panel \u2014 the blue
    // "Variant: <label>" pill that used to render here was redundant.
    return withTexts(
      <span className={`inline-flex ${descAlignCls} gap-1.5 min-w-0 max-w-full`}>
        {variantIconButton}
        {descBody}
        {scopeHint}
        {breakdownPill}
        {provisChip}
        {provenanceChip}
      </span>,
    );
  }

  // Auto-default branch: surface the "options" count + the average rate
  // so the user knows there are alternatives behind the locked-in price.
  // Stats / option count come from `cost_item_variant_count` /
  // `cost_item_variant_mean` snapshots if the apply path stamped them;
  // otherwise we fall back to a generic "default · refine" hint.
  const optsRaw = (meta as { cost_item_variant_count?: number }).cost_item_variant_count;
  const meanRaw = (meta as { cost_item_variant_mean?: number }).cost_item_variant_mean;
  const opts = typeof optsRaw === 'number' && optsRaw >= 2 ? optsRaw : null;
  const mean = typeof meanRaw === 'number' && meanRaw > 0 ? meanRaw : null;

  const tooltip = t('boq.variant_default_pill_tooltip', {
    defaultValue:
      'Auto-applied with the {{strategy}} rate. Click the unit_rate cell to pick a specific variant.',
    strategy:
      variantDefault === 'mean'
        ? t('costs.variant_mean_word', { defaultValue: 'average' })
        : t('costs.variant_median_word', { defaultValue: 'median' }),
  });

  return withTexts(
    <span className="inline-flex items-center gap-1.5 min-w-0 max-w-full">
      {variantIconButton}
      <span className="truncate min-w-0">{displayValue}</span>
      {scopeHint}
      {breakdownPill}
      {provisChip}
      {provenanceChip}
      <span
        className="shrink-0 inline-flex items-center gap-1 rounded
                   bg-semantic-warning-bg
                   text-semantic-warning
                   px-1.5 py-0.5 text-2xs font-medium cursor-help"
        title={tooltip}
        data-testid="boq-variant-default-pill"
      >
        {opts != null
          ? t('boq.variant_default_pill_with_count', {
              defaultValue: 'Abstract \u00B7 {{count}} options',
              count: opts,
            })
          : t('boq.variant_default_pill', { defaultValue: 'Default \u00B7 refine \u25BE' })}
        {mean != null && (
          <span className="text-content-tertiary tabular-nums">
            {'\u00A0\u00B7\u00A0'}
            {t('costs.variant_avg_short', { defaultValue: 'avg' })} {fmt(mean)}
          </span>
        )}
      </span>
    </span>,
  );
}

/* ── Ordinal + Validation Dot ─────────────────────────────────────── */

export function OrdinalCellRenderer(params: ICellRendererParams) {
  const { data, value, context } = params;
  if (!data || data._isSection || data._isFooter) return <span>{value}</span>;

  const ctx = context as FullGridContext | undefined;
  const t = ctx?.t ?? ((key: string, opts?: Record<string, string | number>) => (opts?.defaultValue as string) ?? key);
  const status = data.validation_status ?? 'pending';
  const dotColor = VALIDATION_DOT_STYLES[status] ?? VALIDATION_DOT_STYLES.pending;

  // ── Issue #127: linked-position indicator ──────────────────────────
  // A "master" is the definition of record for a shared reference_code; an
  // "instance" follows the master's definition but keeps its own ordinal &
  // quantity. Distinct styling + a tooltip showing the shared code and how
  // many positions share it.
  const linkRole = data.link_role as 'master' | 'instance' | 'peer' | null | undefined;
  const refCode = (data.reference_code as string | null | undefined) ?? '';
  const linkedCount =
    typeof data.linked_instance_count === 'number'
      ? data.linked_instance_count
      : 0;
  const linkTooltip =
    linkRole === 'peer'
      ? t('boq.link_badge_peer', {
          defaultValue:
            'Linked occurrence - shares its rate and resources with {{count}} other line(s); an edit here reaches them',
          count: linkedCount,
        })
      : linkRole === 'master'
      ? t('boq.link_badge_master', {
          defaultValue: 'Master of code {{code}} - {{count}} linked',
          code: refCode || (value as string),
          count: linkedCount,
        })
      : t('boq.link_badge_instance', {
          defaultValue:
            'Linked instance of code {{code}} - edits to its definition will diverge it',
          code: refCode || (value as string),
        });

  // ── AI-confidence badge ─────────────────────────────────────────────
  // AI-sourced positions carry a confidence in [0, 1]. Surface it as a
  // small percent chip so the estimator can see, without opening anything,
  // how sure the AI was and knows to confirm the line. Manual / imported
  // lines carry no confidence, so the chip simply does not render for them
  // (the "AI proposes, human confirms" principle made visible).
  const rawConfidence = data.confidence;
  const source = typeof data.source === 'string' ? data.source : '';
  const isAiSourced = source.includes('ai') || source.includes('takeoff');
  const confidence =
    typeof rawConfidence === 'number' && Number.isFinite(rawConfidence)
      ? Math.max(0, Math.min(1, rawConfidence))
      : null;
  const showConfidence = confidence !== null && (isAiSourced || rawConfidence !== undefined);
  const confidencePct = confidence !== null ? Math.round(confidence * 100) : 0;
  const confidenceTone =
    confidencePct >= 80
      ? 'bg-semantic-success/15 text-semantic-success'
      : confidencePct >= 50
        ? 'bg-semantic-warning/15 text-semantic-warning'
        : 'bg-semantic-error/15 text-semantic-error';
  const confidenceTooltip = t('boq.ai_confidence_tooltip', {
    defaultValue:
      'AI suggested this line with {{pct}}% confidence. Review the quantity and rate, then confirm.',
    pct: confidencePct,
  });

  return (
    <div className="flex items-center justify-end gap-1 overflow-hidden w-full">
      {(linkRole === 'master' || linkRole === 'instance' || linkRole === 'peer') && (
        <span
          className={`inline-flex h-4 shrink-0 items-center gap-0.5 rounded px-1 text-2xs font-semibold ${
            linkRole === 'master'
              ? 'bg-semantic-warning/15 text-semantic-warning'
              : linkRole === 'peer'
                ? 'bg-oe-blue/15 text-oe-blue'
                : 'bg-oe-blue/10 text-oe-blue'
          } cursor-help`}
          title={linkTooltip}
          aria-label={linkTooltip}
          data-testid={linkRole === 'peer' ? 'boq-peer-link-badge' : undefined}
        >
          <Link2 size={9} />
          {(linkRole === 'master' || linkRole === 'peer') && linkedCount > 0 ? linkedCount : null}
        </span>
      )}
      <span className="text-xs font-mono truncate min-w-0">{value}</span>
      {showConfidence && (
        <span
          className={`inline-flex h-4 shrink-0 items-center rounded px-1 text-2xs font-semibold tabular-nums ${confidenceTone} cursor-help`}
          title={confidenceTooltip}
          aria-label={confidenceTooltip}
          data-testid="boq-ai-confidence-badge"
        >
          {confidencePct}%
        </span>
      )}
      {/* Issue #435: on a variation bill, what this line does to the contract
          and whether it traces anywhere. The host decides the words; the
          renderer only paints them, and paints nothing on an ordinary bill. */}
      {ctx?.variationTraces && (() => {
        const badge = ctx.variationTraces[data.id as string] ?? ctx.variationUntracedBadge;
        if (!badge) return null;
        const tone = !badge.traced
          ? 'border border-dashed border-border text-content-tertiary'
          : badge.kind === 'removed'
            ? 'bg-semantic-error/15 text-semantic-error'
            : badge.kind === 'modified'
              ? 'bg-semantic-warning/15 text-semantic-warning'
              : 'bg-semantic-success/15 text-semantic-success';
        return (
          <span
            className={`inline-flex h-4 shrink-0 items-center rounded px-1 text-2xs font-semibold ${tone} cursor-help`}
            title={badge.title}
            aria-label={badge.title}
            data-testid="boq-variation-trace-badge"
            data-kind={badge.traced ? badge.kind : 'untraced'}
          >
            {badge.short}
          </span>
        );
      })()}
      <span
        className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${dotColor} cursor-help`}
        title={getValidationTooltip(status, t)}
        aria-label={getValidationTooltip(status, t)}
      />
    </div>
  );
}

/* ── BIM Link Badge + Mini 3D Preview (own column) ───────────────── */

export function BimLinkCellRenderer(params: ICellRendererParams) {
  const { data, context } = params;
  const ctx = context as FullGridContext | undefined;
  const t = ctx?.t ?? ((key: string, opts?: Record<string, string | number>) => (opts?.defaultValue as string) ?? key);

  if (!data || data._isFooter || data._isResource || data._isAddResource || data._isSection) {
    return null;
  }

  const bimLinks: unknown = data.cad_element_ids;
  const bimLinkIds: string[] = Array.isArray(bimLinks)
    ? bimLinks.filter((x): x is string => typeof x === 'string' && x.length > 0)
    : [];
  const bimLinkCount = bimLinkIds.length;
  // Issue #347: resolve against the row's own model when it has one, falling
  // back to the project-level model only for legacy / single-model rows.
  const bimModelId = resolveRowModelId(data.cad_model_id as string | null | undefined, ctx?.bimModelId);
  const hasBimLink = bimLinkCount > 0 && !!bimModelId;

  // PDF + DWG link metadata is stored under position.metadata so the
  // relationship is persistent and survives reloads.
  const meta = (data.metadata ?? {}) as Record<string, unknown>;
  const pdfMeasurementId = meta.pdf_measurement_id as string | undefined;
  const pdfDocumentId = meta.pdf_document_id as string | undefined;
  const pdfPage = meta.pdf_page as number | undefined;
  const pdfSource = meta.pdf_measurement_source as string | undefined;
  // Convention: ordinals prefixed "TK." come from the PDF takeoff flow,
  // even when the source metadata is missing (legacy rows, seed data).
  // Treat the prefix as a soft link so the red icon surfaces and the
  // user can at least jump back to the PDF takeoff page for context.
  const isTakeoffOrdinal = typeof data.ordinal === 'string'
    && /^TK\.\d+$/.test(data.ordinal.trim());
  const hasPdfLink = !!pdfMeasurementId || !!pdfSource || isTakeoffOrdinal;

  const dwgAnnotationId = meta.dwg_annotation_id as string | undefined;
  const dwgDrawingId = meta.dwg_drawing_id as string | undefined;
  const dwgSource = meta.dwg_annotation_source as string | undefined;
  const hasDwgLink = !!dwgAnnotationId || !!dwgDrawingId || !!dwgSource;

  const [showPreview, setShowPreview] = useState(false);
  const [showPdfPopover, setShowPdfPopover] = useState(false);
  const [showDwgPopover, setShowDwgPopover] = useState(false);
  const btnRef = useRef<HTMLButtonElement>(null);
  const pdfBtnRef = useRef<HTMLButtonElement>(null);
  const dwgBtnRef = useRef<HTMLButtonElement>(null);
  const [anchorRect, setAnchorRect] = useState<DOMRect | null>(null);
  const [pdfAnchor, setPdfAnchor] = useState<DOMRect | null>(null);
  const [dwgAnchor, setDwgAnchor] = useState<DOMRect | null>(null);
  const popoverRef = useRef<HTMLDivElement>(null);

  const handleOpen = useCallback(() => {
    if (btnRef.current) {
      setAnchorRect(btnRef.current.getBoundingClientRect());
    }
    setShowPreview(true);
    ctx?.onHighlightBIMElements?.(bimLinkIds);
  }, [bimLinkIds, ctx]);

  const navigate = useNavigate();

  const handleOpenPdf = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (pdfBtnRef.current) setPdfAnchor(pdfBtnRef.current.getBoundingClientRect());
    setShowPdfPopover(true);
  }, []);

  const handleOpenDwg = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (dwgBtnRef.current) setDwgAnchor(dwgBtnRef.current.getBoundingClientRect());
    setShowDwgPopover(true);
  }, []);

  /** Build the deep-link URL for the PDF takeoff viewer, focused on the
   *  linked measurement so the user lands on the exact annotation. */
  const pdfDeepLink = useMemo(() => {
    const params = new URLSearchParams();
    params.set('tab', 'measurements');
    if (pdfMeasurementId) params.set('focus', pdfMeasurementId);
    if (pdfDocumentId) params.set('name', pdfDocumentId);
    if (pdfPage) params.set('page', String(pdfPage));
    return `/takeoff?${params.toString()}`;
  }, [pdfMeasurementId, pdfDocumentId, pdfPage]);

  /** Same for DWG. */
  const dwgDeepLink = useMemo(() => {
    const params = new URLSearchParams();
    if (dwgDrawingId) params.set('drawingId', dwgDrawingId);
    if (dwgAnnotationId) params.set('focus', dwgAnnotationId);
    return `/dwg-takeoff?${params.toString()}`;
  }, [dwgDrawingId, dwgAnnotationId]);

  if (!hasBimLink && !hasPdfLink && !hasDwgLink) return null;

  // Opened centred at the top: the popover is taller than most row anchors
  // leave room for, so anchoring it to the row pushed its lower half off screen.
  const popoverStyle = anchorRect
    ? {
        position: 'fixed' as const,
        left: Math.max(8, Math.round((window.innerWidth - 660) / 2)),
        top: 8,
        maxHeight: window.innerHeight - 16,
        overflowY: 'auto' as const,
        zIndex: 9999,
      }
    : undefined;

  return (
    <div className="flex items-center justify-center gap-0.5 h-full w-full">
      {hasBimLink && (
        <button
          ref={btnRef}
          onClick={(e) => {
            e.stopPropagation();
            handleOpen();
          }}
          onMouseDown={(e) => e.stopPropagation()}
          className="h-6 px-1.5 inline-flex items-center gap-0.5 rounded
                     bg-oe-blue/10 text-oe-blue text-[10px] font-semibold
                     hover:bg-oe-blue/25 transition-colors cursor-pointer"
          title={t('boq.bim_link_tooltip', { defaultValue: '{{count}} BIM element(s) linked - click to preview', count: bimLinkCount })}
          aria-label={t('boq.bim_link_tooltip', { defaultValue: '{{count}} BIM element(s) linked - click to preview', count: bimLinkCount })}
        >
          <Cuboid size={12} />
          {bimLinkCount}
        </button>
      )}
      {hasPdfLink && (
        <button
          ref={pdfBtnRef}
          onClick={handleOpenPdf}
          onMouseDown={(e) => e.stopPropagation()}
          className="h-6 w-6 inline-flex items-center justify-center rounded
                     bg-oe-blue/10 text-oe-blue
                     hover:bg-oe-blue/25 transition-colors cursor-pointer"
          title={pdfSource
            ? `${t('boq.pdf_link_tooltip_v2', { defaultValue: 'PDF takeoff - click for details & navigation' })} - ${pdfSource}`
            : t('boq.pdf_link_tooltip_v2', { defaultValue: 'PDF takeoff - click for details & navigation' })}
          aria-label={t('boq.pdf_link_tooltip_v2', { defaultValue: 'PDF takeoff - click for details & navigation' })}
        >
          <Ruler size={12} aria-hidden />
        </button>
      )}
      {hasDwgLink && (
        <button
          ref={dwgBtnRef}
          onClick={handleOpenDwg}
          onMouseDown={(e) => e.stopPropagation()}
          className="h-6 w-6 inline-flex items-center justify-center rounded
                     bg-oe-blue/10 text-oe-blue
                     hover:bg-oe-blue/25 transition-colors cursor-pointer"
          title={dwgSource
            ? `${t('boq.dwg_link_tooltip_v2', { defaultValue: 'DWG drawing - click for details & navigation' })} - ${dwgSource}`
            : t('boq.dwg_link_tooltip_v2', { defaultValue: 'DWG drawing - click for details & navigation' })}
          aria-label={t('boq.dwg_link_tooltip_v2', { defaultValue: 'DWG drawing - click for details & navigation' })}
        >
          <PencilRuler size={12} aria-hidden />
        </button>
      )}

      {/* PDF source info popover */}
      {showPdfPopover && pdfAnchor &&
        createPortal(
          <>
            <div
              className="fixed inset-0 bg-black/20 backdrop-blur-[2px] z-modal animate-fade-in"
              onClick={() => setShowPdfPopover(false)}
            />
            <PdfDwgSourcePopover
              kind="pdf"
              anchor={pdfAnchor}
              sourceName={pdfSource || pdfDocumentId || null}
              page={pdfPage ?? null}
              measurementId={pdfMeasurementId ?? null}
              positionData={data as Record<string, unknown>}
              deepLink={pdfDeepLink}
              onClose={() => setShowPdfPopover(false)}
              onNavigate={() => {
                setShowPdfPopover(false);
                navigate(pdfDeepLink);
              }}
              onApplyQuantity={ctx?.readOnly ? undefined : ctx?.onUpdatePosition}
              displayQuantity={ctx?.displayQuantity}
            />
          </>,
          document.body,
        )}

      {/* DWG source info popover */}
      {showDwgPopover && dwgAnchor &&
        createPortal(
          <>
            <div
              className="fixed inset-0 bg-black/20 backdrop-blur-[2px] z-modal animate-fade-in"
              onClick={() => setShowDwgPopover(false)}
            />
            <PdfDwgSourcePopover
              kind="dwg"
              anchor={dwgAnchor}
              sourceName={dwgSource || null}
              drawingId={dwgDrawingId ?? null}
              annotationId={dwgAnnotationId ?? null}
              positionData={data as Record<string, unknown>}
              deepLink={dwgDeepLink}
              onClose={() => setShowDwgPopover(false)}
              onNavigate={() => {
                setShowDwgPopover(false);
                navigate(dwgDeepLink);
              }}
              onApplyQuantity={ctx?.readOnly ? undefined : ctx?.onUpdatePosition}
              displayQuantity={ctx?.displayQuantity}
            />
          </>,
          document.body,
        )}
      {showPreview && anchorRect && bimModelId &&
        createPortal(
          <>
            {/* Backdrop blur overlay */}
            <div
              className="fixed inset-0 bg-black/30 backdrop-blur-sm z-modal animate-fade-in"
              onClick={() => setShowPreview(false)}
            />
            <BimLinkPopover
              ref={popoverRef}
              modelId={bimModelId}
              elementIds={bimLinkIds}
              style={popoverStyle!}
              onClose={() => setShowPreview(false)}
              positionData={data}
              onUpdatePosition={ctx?.readOnly ? undefined : ctx?.onUpdatePosition}
            />
          </>,
          document.body,
        )}
    </div>
  );
}

/* ── BIM Link Popover — 3D preview + element info + navigate ─────── */

const BimLinkPopover = forwardRef<
  HTMLDivElement,
  {
    modelId: string;
    elementIds: string[];
    style: React.CSSProperties;
    onClose: () => void;
    positionData?: Record<string, unknown>;
    onUpdatePosition?: (id: string, data: Record<string, unknown>, oldData: Record<string, unknown>) => void;
  }
>(function BimLinkPopover({ modelId, elementIds, style, onClose, positionData, onUpdatePosition }, ref) {
  const { t } = useTranslation();
  const popoverNavigate = useNavigate();
  const innerRef = useRef<HTMLDivElement>(null);
  const combinedRef = useCallback(
    (node: HTMLDivElement | null) => {
      (innerRef as React.MutableRefObject<HTMLDivElement | null>).current = node;
      if (typeof ref === 'function') ref(node);
      else if (ref) (ref as React.MutableRefObject<HTMLDivElement | null>).current = node;
    },
    [ref],
  );

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      const target = e.target as Element | null;
      if (target?.closest?.(`[${KEEP_POPOVER_ATTR}]`)) return;
      if (innerRef.current && !innerRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [onClose]);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  const [glbOk, setGlbOk] = useState(true);
  const [showAllProps, setShowAllProps] = useState(false);
  const [showAllSums, setShowAllSums] = useState(false);
  const [applyTab, setApplyTab] = useState<'sums' | 'formula'>('sums');
  const { data, isLoading } = useQuery({
    queryKey: ['bim-link-preview', modelId, ...elementIds],
    queryFn: () => fetchBIMElementsByIds(modelId, elementIds),
    enabled: elementIds.length > 0,
    staleTime: 5 * 60_000,
  });
  const elements = data?.items ?? [];

  // Parquet fallback: some BIM elements have empty `quantities` in the DB
  // because DDC's "standard" Excel extract skips Area/Volume for certain
  // Revit categories (e.g. tapered roofs, planting). The full DDC
  // dataframe stored in Parquet often still has useful numerics
  // (thickness, level offset, rafter cut, …). We fetch the Parquet row
  // for each linked element keyed by its Revit ElementId (`mesh_ref`)
  // and merge those numeric values into the view so the user always
  // has something actionable to apply.
  const parquetFetches = useQueries({
    queries: elements.map((el) => ({
      queryKey: ['bim-parquet-row', modelId, el.mesh_ref || el.id],
      queryFn: () => fetchBIMElementProperties(modelId, el.mesh_ref || el.stable_id || el.id),
      enabled: !!modelId && !!el.mesh_ref,
      staleTime: 5 * 60_000,
    })),
  });
  const parquetByElementId = useMemo(() => {
    const out: Record<string, Record<string, unknown>> = {};
    elements.forEach((el, i) => {
      const row = parquetFetches[i]?.data;
      if (row) out[el.id] = row;
    });
    return out;
  }, [elements, parquetFetches]);

  /** Extract numeric entries from an element, with Parquet fallback
   *  when DB quantities are empty. Keys already present in `quantities`
   *  are preferred (they're the canonical Area/Volume/Length fields);
   *  Parquet fills the rest. */
  const extractNumerics = useCallback(
    (el: BIMElementData, includeAllProperties: boolean) => {
      const entries: { key: string; value: number; source: 'qty' | 'prop' | 'parquet' }[] = [];
      const seen = new Set<string>();
      if (el.quantities) {
        for (const [k, v] of Object.entries(el.quantities)) {
          const num = typeof v === 'number' ? v : parseFloat(String(v));
          if (!isNaN(num) && num !== 0) {
            entries.push({ key: k, value: num, source: 'qty' });
            seen.add(k);
          }
        }
      }
      if (includeAllProperties && el.properties) {
        for (const [k, v] of Object.entries(el.properties)) {
          if (seen.has(k)) continue;
          const num = typeof v === 'number' ? v : parseFloat(String(v));
          if (!isNaN(num) && num !== 0) {
            entries.push({ key: k, value: num, source: 'prop' });
            seen.add(k);
          }
        }
      }
      // Parquet-sourced numerics — surface them when the DB has no
      // direct quantities (so the panel always has SOMETHING), and
      // when the user explicitly asks for all properties.
      const parquet = parquetByElementId[el.id];
      if (parquet && (entries.length === 0 || includeAllProperties)) {
        for (const [k, v] of Object.entries(parquet)) {
          if (seen.has(k)) continue;
          // Skip the `id` column (that's the Revit ElementId, not a quantity)
          if (k === 'id') continue;
          const num = typeof v === 'number' ? v : parseFloat(String(v));
          if (!isNaN(num) && num !== 0) {
            entries.push({ key: k, value: num, source: 'parquet' });
            seen.add(k);
          }
        }
      }
      return entries;
    },
    [parquetByElementId],
  );

  const isEnriching = parquetFetches.some((q) => q.isLoading);

  const formulaElements = useMemo(
    () =>
      elements.map((el) => ({
        id: el.id,
        label: el.name || el.element_type || el.id,
        quantities: el.quantities as Record<string, unknown> | null | undefined,
        properties: { ...(parquetByElementId[el.id] ?? {}), ...(el.properties ?? {}) } as Record<string, unknown>,
      })),
    [elements, parquetByElementId],
  );

  const currentQuantity = typeof positionData?.quantity === 'number' ? positionData.quantity : 0;
  const canApply = !!positionData?.id && !!onUpdatePosition;

  const handleUseQuantity = useCallback(
    (value: number, source: string, extraMeta?: Record<string, unknown>) => {
      if (!positionData?.id || !onUpdatePosition) return;
      const id = positionData.id as string;
      const oldMeta = (positionData.metadata ?? {}) as Record<string, unknown>;
      onUpdatePosition(
        id,
        {
          quantity: value,
          metadata: {
            ...oldMeta,
            bim_qty_source: source,
            ...(extraMeta
              ? { bim_qty_formula: extraMeta.formula, bim_qty_formula_aggregation: extraMeta.aggregation }
              : {}),
          },
        },
        { ...positionData, quantity: currentQuantity },
      );
    },
    [positionData, onUpdatePosition, currentQuantity],
  );

  // Aggregation across linked elements — two semantics:
  //
  //   SUM — additive totals: area, volume, length, perimeter, weight, count.
  //         Σ across all elements is what the BOQ position quantity should be.
  //
  //   DISTINCT — per-element constants: thickness, width, height, material
  //         type, fire rating. Summing them is meaningless (five 240 mm walls
  //         aren't "1200 mm thick"). We keep the list of unique values so the
  //         user can pick one to apply, or just see the distribution.
  //
  // We classify each key with a keyword heuristic. Unknown → DISTINCT (safer
  // default: showing "N unique values" never lies; an unwarranted sum might).
  const quantitySums = useMemo(() => {
    if (elements.length === 0) {
      return [] as {
        key: string;
        label: string;
        agg: 'sum' | 'distinct';
        sum: number;
        unit: string;
        count: number;
        uniqueValues: number[];
      }[];
    }
    type Entry = {
      key: string;
      label: string;
      agg: 'sum' | 'distinct';
      sum: number;
      unit: string;
      count: number;
      uniqueValues: number[];
    };
    const classify = (k: string): 'sum' | 'distinct' => {
      const low = k.toLowerCase();
      // Additive — quantities that roll up
      if (
        low.includes('area') ||
        low.endsWith('_m2') ||
        low.includes('volume') ||
        low.endsWith('_m3') ||
        low === 'length' ||
        low.endsWith('_length') ||
        low.endsWith('_m') ||
        low.includes('perimeter') ||
        low.includes('weight') ||
        low.endsWith('_kg') ||
        low.includes('count') ||
        low === 'qty' ||
        low === 'quantity'
      ) {
        return 'sum';
      }
      // Per-element constants — thickness, width, height, span, rating…
      return 'distinct';
    };
    const unitOf = (k: string): string => {
      const low = k.toLowerCase();
      if (low.includes('area') || low.endsWith('_m2')) return 'm\u00B2';
      if (low.includes('volume') || low.endsWith('_m3')) return 'm\u00B3';
      if (
        low.includes('length') ||
        low.endsWith('_m') ||
        low.includes('height') ||
        low.includes('width') ||
        low.includes('perimeter')
      )
        return 'm';
      if (low.includes('thickness')) return 'mm';
      if (low.includes('weight') || low.endsWith('_kg')) return 'kg';
      if (low.includes('count')) return 'pcs';
      return '';
    };
    const map = new Map<string, Entry>();
    const bump = (k: string, num: number) => {
      const existing = map.get(k);
      const label = k
        .replace(/_m2$|_m3$|_m$|_kg$/, '')
        .replace(/_/g, ' ')
        .replace(/\b\w/g, (c) => c.toUpperCase());
      if (existing) {
        existing.sum += num;
        existing.count += 1;
        if (!existing.uniqueValues.includes(num)) existing.uniqueValues.push(num);
      } else {
        map.set(k, {
          key: k,
          label,
          agg: classify(k),
          sum: num,
          unit: unitOf(k),
          count: 1,
          uniqueValues: [num],
        });
      }
    };
    for (const el of elements) {
      const dbKeys = new Set<string>();
      if (el.quantities) {
        for (const [k, v] of Object.entries(el.quantities)) {
          const num = typeof v === 'number' ? v : parseFloat(String(v));
          if (isNaN(num) || num === 0) continue;
          bump(k, num);
          dbKeys.add(k);
        }
      }
      // Parquet enrichment.
      //   - Default (collapsed): only fire if the DB had no numeric
      //     quantities at all, to avoid polluting sums with cosmetic
      //     numerics (material id, color code, …) when real area/volume
      //     already came through.
      //   - Expanded (showAllSums=true): merge every numeric Parquet
      //     column so the Apply panel surfaces the same set the BIM
      //     Quantities picker shows. Keys already counted from the DB
      //     are skipped to avoid double-counting.
      if (dbKeys.size === 0 || showAllSums) {
        const parquet = parquetByElementId[el.id];
        if (parquet) {
          for (const [k, v] of Object.entries(parquet)) {
            if (k === 'id') continue;
            if (dbKeys.has(k)) continue;
            const num = typeof v === 'number' ? v : parseFloat(String(v));
            if (isNaN(num) || num === 0) continue;
            bump(k, num);
          }
        }
      }
    }
    // Sort: SUM entries first (they're the headline numbers), then DISTINCT
    // in descending order of "informativeness" (variety of values).
    return Array.from(map.values()).sort((a, b) => {
      if (a.agg !== b.agg) return a.agg === 'sum' ? -1 : 1;
      if (a.agg === 'sum') return b.sum - a.sum;
      return b.uniqueValues.length - a.uniqueValues.length;
    });
  }, [elements, parquetByElementId, showAllSums]);

  return (
    <div
      ref={combinedRef}
      className="rounded-xl shadow-2xl border border-border-light dark:border-border-dark
                 bg-white dark:bg-surface-elevated overflow-hidden flex flex-col"
      style={{ ...style, width: canApply ? 900 : 380, maxHeight: 'calc(100vh - 48px)' }}
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-border-light dark:border-border-dark bg-surface-secondary/30">
        <div className="flex items-center gap-2">
          <Cuboid size={14} className="text-oe-blue" />
          <span className="text-xs font-semibold text-content-primary">
            {t('boq.linked_geometry', { defaultValue: 'Linked Geometry' })}
          </span>
          <span className="text-2xs text-content-tertiary tabular-nums">
            ({t('boq.element_count', { defaultValue: '{{count}} element(s)', count: elementIds.length })})
          </span>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              popoverNavigate(bimHighlightUrl(modelId, elementIds));
              onClose();
            }}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold
                       text-oe-blue hover:bg-oe-blue/10 transition-colors"
            title={t('boq.open_in_bim_title', { defaultValue: 'Open in 3D viewer with the linked element pre-selected' })}
          >
            <ExternalLink size={12} />
            {t('boq.open_in_bim', { defaultValue: 'Open in BIM' })}
          </button>
          {canApply && (
            <PositionBimUnlinkButton
              positionId={positionData!.id as string}
              boqId={(positionData?.boq_id as string | undefined) ?? null}
              elementCount={elementIds.length}
              onDone={onClose}
            />
          )}
          <button
            onClick={onClose}
            aria-label={t('common.close', { defaultValue: 'Close' })}
            className="h-6 w-6 flex items-center justify-center rounded text-content-tertiary
                       hover:text-content-primary hover:bg-surface-tertiary transition-colors"
          >
            <X size={14} />
          </button>
        </div>
      </div>

      <div className={canApply ? 'flex flex-1 min-h-0 overflow-hidden' : ''}>
        {/* LEFT column: properties (moved out of the middle so the BIM
            properties read first, like a spec sheet next to the
            geometry).  Header is a static label — the toggle that
            expands the list is an explicit "Show all" pill button on
            the right so the affordance is obvious. */}
        {canApply && (
          <div className="w-[260px] shrink-0 flex flex-col border-r border-border-light dark:border-border-dark">
            <div className="flex items-center gap-1.5 px-3 py-1.5 w-full bg-blue-50/50 dark:bg-blue-950/20 border-b border-border-light/50 dark:border-border-dark/50 shrink-0">
              <Info size={12} className="text-blue-600 shrink-0" />
              <span className="oe-overline text-blue-700 dark:text-blue-400 flex-1 text-left">
                {t('boq.bim_properties', { defaultValue: 'Properties' })}
              </span>
              <button
                type="button"
                onClick={() => setShowAllProps((v) => !v)}
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-2xs font-semibold transition-colors ${
                  showAllProps
                    ? 'bg-oe-blue text-white hover:bg-oe-blue-hover'
                    : 'bg-white dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 border border-blue-300 dark:border-blue-700 hover:bg-blue-100 dark:hover:bg-blue-900/60'
                }`}
                title={
                  showAllProps
                    ? t('boq.bim_props_show_basic_title', { defaultValue: 'Hide non-quantity properties' })
                    : t('boq.bim_props_show_all_title', { defaultValue: 'Include every numeric property from BIM' })
                }
              >
                {showAllProps
                  ? t('boq.bim_show_less', { defaultValue: 'Show less' })
                  : t('boq.bim_show_all', { defaultValue: 'Show all' })}
                <ChevronDown size={10} className={`transition-transform ${showAllProps ? 'rotate-180' : ''}`} />
              </button>
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto">
              {isLoading && (
                <div className="flex items-center justify-center gap-2 py-4">
                  <Loader2 size={12} className="animate-spin text-content-tertiary" />
                </div>
              )}
              {!isLoading && elements.map((el) => {
                const numericEntries = extractNumerics(el, showAllProps);
                if (numericEntries.length === 0) return null;
                return (
                  <div key={el.id} className="px-3 py-1.5 border-b border-border-light/30 dark:border-border-dark/30 last:border-b-0">
                    {elements.length > 1 && (
                      <div className="text-2xs font-medium text-content-tertiary mb-0.5 truncate">{el.name || el.element_type}</div>
                    )}
                    {numericEntries.map(({ key, value, source }) => {
                      const isCurrent = canApply && Math.abs(value - currentQuantity) < 0.001;
                      const paramLabel = key.replace(/_/g, ' ');
                      return (
                        <div
                          key={key}
                          className="group/prow flex items-center justify-between gap-1.5 py-0.5 rounded-sm hover:bg-blue-50/40 dark:hover:bg-blue-950/20 transition-colors"
                        >
                          <span
                            className={`text-2xs truncate ${
                              source === 'qty'
                                ? 'text-content-secondary'
                                : source === 'parquet'
                                  ? 'text-semantic-success'
                                  : 'text-content-tertiary italic'
                            }`}
                            title={source === 'parquet' ? 'From Parquet row (DDC export)' : source === 'prop' ? 'From element properties' : 'From element quantities'}
                          >
                            {paramLabel}
                          </span>
                          <div className="flex items-center gap-1 shrink-0">
                            <span className="text-2xs font-mono text-content-primary tabular-nums font-medium">
                              {value.toLocaleString(getNumberLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 4 })}
                            </span>
                            {canApply && (
                              isCurrent ? (
                                <span
                                  className="text-2xs font-semibold uppercase text-semantic-success bg-semantic-success-bg px-1 py-0.5 rounded"
                                  title={t('boq.bim_qty_current_title', { defaultValue: 'Already the position quantity' })}
                                >
                                  {t('boq.bim_qty_current', { defaultValue: 'current' })}
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleUseQuantity(value, `BIM: ${paramLabel}`);
                                  }}
                                  className="inline-flex items-center gap-0.5 px-1.5 h-4 rounded-sm text-[9px] font-semibold
                                             text-semantic-success
                                             bg-semantic-success-bg
                                             hover:bg-semantic-success hover:text-white
                                             opacity-0 group-hover/prow:opacity-100 transition-all"
                                  title={t('boq.set_as_quantity_title', { defaultValue: 'Push this value into the BOQ quantity field' })}
                                >
                                  {t('boq.set_as_quantity', { defaultValue: 'Set as qty' })}
                                  <ArrowRight size={8} />
                                </button>
                              )
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
              {!isLoading && !isEnriching && elements.every((el) => extractNumerics(el, showAllProps).length === 0) && (
                <div className="py-3 text-center text-2xs text-content-tertiary">
                  {!showAllProps
                    ? t('boq.no_quantities_hint_button', { defaultValue: 'No quantities - press "Show all" above to surface every BIM property' })
                    : t('boq.no_numeric_found', { defaultValue: 'No numeric values in this element' })}
                </div>
              )}
              {isEnriching && !isLoading && (
                <div className="flex items-center justify-center gap-2 py-2 text-2xs text-content-tertiary">
                  <Loader2 size={10} className="animate-spin" />
                  {t('boq.loading_full_properties', { defaultValue: 'Loading full properties…' })}
                </div>
              )}
            </div>
          </div>
        )}

        {/* MIDDLE column: 3D preview + element cards */}
        <div className={canApply ? 'w-[380px] shrink-0 border-r border-border-light dark:border-border-dark flex flex-col' : 'w-full'}>
          {/* 3D Preview — render the viewer while the model still serves
              geometry. When the GLB request fails (e.g. the linked element
              belongs to a data-only DWG model that is `needs_converter`, so
              the geometry endpoint 404s), `onError` flips `glbOk` to false.
              Previously the preview was simply dropped, leaving a blank
              panel with no explanation. Show a clear, actionable message
              in the same footprint instead, keeping the "Open in BIM"
              affordance reachable from the header above. */}
          {glbOk ? (
            <MiniGeometryPreview
              modelId={modelId}
              elementIds={elementIds}
              width={380}
              height={220}
              className="bg-surface-secondary border-b border-border-light dark:border-border-dark"
              onError={() => setGlbOk(false)}
            />
          ) : (
            <div
              className="flex flex-col items-center justify-center gap-2 px-6 text-center
                         bg-surface-secondary border-b border-border-light dark:border-border-dark"
              style={{ width: canApply ? 380 : '100%', height: 220 }}
              data-testid="bim-link-no-geometry"
            >
              <AlertTriangle size={22} className="text-semantic-warning" />
              <p className="text-xs font-medium text-content-secondary">
                {t('boq.linked_geometry_unavailable', {
                  defaultValue: 'No 3D geometry to preview',
                })}
              </p>
              <p className="text-2xs leading-snug text-content-tertiary max-w-[300px]">
                {t('boq.linked_geometry_unavailable_hint', {
                  defaultValue:
                    'The linked element belongs to a model that has no displayable mesh yet (for example a data-only drawing still waiting on the CAD converter). The link and its quantities are intact.',
                })}
              </p>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  popoverNavigate(bimHighlightUrl(modelId, elementIds));
                  onClose();
                }}
                className="mt-1 inline-flex items-center gap-1 px-2.5 py-1 rounded text-[10px] font-semibold
                           text-oe-blue bg-oe-blue/10 hover:bg-oe-blue/20 transition-colors"
              >
                <ExternalLink size={12} />
                {t('boq.open_in_bim', { defaultValue: 'Open in BIM' })}
              </button>
            </div>
          )}

          {/* Element info cards */}
          <div className="max-h-[180px] overflow-y-auto">
            {isLoading && (
              <div className="flex items-center justify-center py-6 text-content-tertiary text-xs">
                {t('boq.loading_element_data', { defaultValue: 'Loading element data...' })}
              </div>
            )}
            {!isLoading && elements.map((el) => (
              <div key={el.id} className="px-3 py-2 border-b border-border-light/50 dark:border-border-dark/50 last:border-b-0">
                <div className="flex items-center gap-2">
                  <Cuboid size={12} className="text-oe-blue/60 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="text-2xs font-medium text-content-primary truncate">
                      {el.name || el.element_type}
                    </div>
                    <div className="text-2xs text-content-tertiary font-mono">{el.element_type}</div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* RIGHT column: Apply to BOQ — quantity sums that drop values
            into the position quantity on click. Own scroll container so
            the "Use" buttons are always reachable even when the
            properties column has many rows. Header is a static label;
            an explicit "Show all" pill toggles whether every Parquet
            numeric is summed (vs only the headline area/volume/length). */}
        {canApply && (
          <div className="w-[260px] shrink-0 flex flex-col">
            <div className="flex items-center gap-1.5 px-3 py-1.5 w-full bg-semantic-success/10 border-b border-border-light/50 dark:border-border-dark/50 shrink-0">
              <Ruler size={12} className="text-semantic-success shrink-0" />
              <span className="text-2xs font-semibold uppercase tracking-wider text-semantic-success flex-1 text-left">
                {t('boq.apply_to_boq', { defaultValue: 'Apply to BOQ' })}
              </span>
              {isEnriching && (
                <Loader2 size={10} className="animate-spin text-semantic-success shrink-0" />
              )}
              <button
                type="button"
                onClick={() => setShowAllSums((v) => !v)}
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-2xs font-semibold transition-colors ${
                  showAllSums
                    ? 'bg-semantic-success text-white hover:bg-semantic-success'
                    : 'bg-white text-semantic-success border border-semantic-success/30 hover:bg-semantic-success-bg'
                }`}
                title={
                  showAllSums
                    ? t('boq.bim_collapse_sums', { defaultValue: 'Show only headline quantities' })
                    : t('boq.bim_expand_sums', { defaultValue: 'Show all numeric values from BIM' })
                }
              >
                {showAllSums
                  ? t('boq.bim_show_less', { defaultValue: 'Show less' })
                  : t('boq.bim_show_all', { defaultValue: 'Show all' })}
                <ChevronDown size={10} className={`transition-transform ${showAllSums ? 'rotate-180' : ''}`} />
              </button>
            </div>
            <div className="flex shrink-0 border-b border-border-light/50 text-2xs font-semibold">
              {(['sums', 'formula'] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setApplyTab(tab)}
                  className={`flex-1 px-2 py-1 ${applyTab === tab ? 'border-b-2 border-semantic-success/60 text-semantic-success' : 'text-content-tertiary'}`}
                  data-testid={`apply-tab-${tab}`}
                >
                  {tab === 'sums'
                    ? t('boq.apply_tab_sums', { defaultValue: 'Property sums' })
                    : t('boq.apply_tab_formula', { defaultValue: 'Formula' })}
                </button>
              ))}
            </div>
            {applyTab === 'formula' && (
              <div className="flex-1 min-h-0 overflow-y-auto">
                <LinkedFormulaPanel
                  elements={formulaElements}
                  modelId={modelId}
                  elementStableIds={elements.map((el) => el.stable_id || el.id)}
                  boqId={positionData?.boq_id as string | undefined}
                  positionId={positionData?.id as string}
                  currentQuantity={currentQuantity}
                  onSetQuantity={(value, formula, aggregation) =>
                    handleUseQuantity(value, `BIM formula (${aggregation}): ${formula}`, { formula, aggregation })
                  }
                  onLinked={onClose}
                />
              </div>
            )}
            <div className={`flex-1 min-h-0 overflow-y-auto ${applyTab === 'formula' ? 'hidden' : ''}`}>
              {isLoading && (
                <div className="flex items-center justify-center gap-2 py-4">
                  <Loader2 size={12} className="animate-spin text-content-tertiary" />
                </div>
              )}
              {!isLoading && quantitySums.length === 0 && (
                <div className="py-3 text-center text-2xs text-content-tertiary">
                  {t('boq.no_numeric_quantities', { defaultValue: 'No numeric quantities' })}
                </div>
              )}
              {!isLoading && quantitySums.map((s) => {
                // SUM entries get the traditional "Use this number" row.
                if (s.agg === 'sum') {
                  const isCurrent = Math.abs(s.sum - currentQuantity) < 0.001;
                  const fmt = Number.isInteger(s.sum)
                    ? s.sum.toLocaleString(getNumberLocale())
                    : s.sum.toLocaleString(getNumberLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 4 });
                  return (
                    <div
                      key={s.key}
                      className={`flex items-center gap-1 px-3 py-1.5 group/qrow transition-colors ${
                        isCurrent
                          ? 'bg-semantic-success/10'
                          : 'hover:bg-semantic-success/10'
                      }`}
                    >
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-1">
                          <span className="text-2xs text-content-secondary truncate">{s.label}</span>
                          <span
                            className="oe-overline text-semantic-success shrink-0"
                            title={t('boq.bim_agg_sum_title', { defaultValue: 'Summed across all linked elements' })}
                          >
                            Σ
                          </span>
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-xs tabular-nums text-content-primary font-semibold">{fmt}</span>
                          {s.unit && <span className="text-2xs text-content-quaternary font-mono">{s.unit}</span>}
                          {elements.length > 1 && s.count > 1 && (
                            <span className="text-2xs text-content-quaternary">({s.count} el.)</span>
                          )}
                        </div>
                      </div>
                      {isCurrent ? (
                        <span className="text-2xs text-semantic-success font-semibold shrink-0 bg-semantic-success-bg px-1.5 py-0.5 rounded inline-flex items-center gap-0.5">
                          <CheckCircle2 size={9} />
                          {t('boq.bim_qty_current', { defaultValue: 'current' })}
                        </span>
                      ) : (
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            handleUseQuantity(s.sum, `BIM: ${s.label} (Σ)`);
                          }}
                          className="shrink-0 h-6 flex items-center gap-1 px-2.5 rounded-md text-[10px] font-semibold
                                     text-white bg-gradient-to-r from-emerald-500 to-emerald-600
                                     hover:from-emerald-600 hover:to-emerald-700
                                     shadow-sm hover:shadow-md ring-1 ring-semantic-success/20 hover:ring-semantic-success/40
                                     active:scale-[0.97] transition-all"
                          title={t('boq.bim_qty_use_as_quantity', { defaultValue: 'Set as quantity' })}
                        >
                          {t('boq.bim_qty_use_as_quantity', { defaultValue: 'Set as quantity' })}
                          <ArrowRight size={10} />
                        </button>
                      )}
                    </div>
                  );
                }
                // DISTINCT entries: list unique values (e.g. wall thicknesses
                // across a multi-wall selection). Single value → one chip.
                // Many values → scrollable chip strip, each individually
                // clickable to apply that specific number.
                const unique = s.uniqueValues;
                const sortedUnique = [...unique].sort((a, b) => a - b);
                const fmtVal = (n: number) =>
                  Number.isInteger(n)
                    ? n.toLocaleString(getNumberLocale())
                    : n.toLocaleString(getNumberLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 4 });
                return (
                  <div key={s.key} className="px-3 py-1.5 border-b border-border-light/30 dark:border-border-dark/30 last:border-b-0 hover:bg-semantic-info/10 transition-colors">
                    <div className="flex items-center gap-1 mb-0.5">
                      <span className="text-2xs text-content-secondary truncate">{s.label}</span>
                      <span
                        className="oe-overline text-semantic-info shrink-0"
                        title={t('boq.bim_agg_distinct_title', {
                          defaultValue:
                            'Per-element value - summing is meaningless, so each unique value is listed. Click one to apply it.',
                        })}
                      >
                        {sortedUnique.length === 1
                          ? '='
                          : t('boq.bim_agg_distinct_label', {
                              defaultValue: '{{n}} values',
                              n: sortedUnique.length,
                            })}
                      </span>
                    </div>
                    <div className="flex items-center gap-1 flex-wrap">
                      {sortedUnique.map((v) => {
                        const isCurrent = Math.abs(v - currentQuantity) < 0.001;
                        return (
                          <button
                            key={v}
                            onClick={(e) => {
                              e.stopPropagation();
                              if (!isCurrent) handleUseQuantity(v, `BIM: ${s.label} = ${fmtVal(v)}`);
                            }}
                            disabled={isCurrent}
                            className={`group/chip inline-flex items-center gap-0.5 px-2 py-1 rounded-md border text-2xs tabular-nums font-mono transition-all ${
                              isCurrent
                                ? 'bg-semantic-success-bg text-semantic-success border-semantic-success/30 cursor-default'
                                : 'bg-surface-primary text-content-primary border-border-light hover:bg-semantic-success hover:text-white hover:border-semantic-success/60 hover:shadow-sm active:scale-[0.97]'
                            }`}
                            title={
                              isCurrent
                                ? t('boq.bim_qty_current', { defaultValue: 'current' })
                                : t('boq.bim_qty_use_as_quantity', { defaultValue: 'Set as quantity' })
                            }
                          >
                            <span className="font-semibold">{fmtVal(v)}</span>
                            {s.unit && <span className="text-2xs opacity-70 group-hover/chip:opacity-100">{s.unit}</span>}
                            {!isCurrent && (
                              <ArrowRight size={8} className="opacity-0 group-hover/chip:opacity-100 transition-opacity -mr-0.5" />
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Footer — navigate to BIM viewer */}
      <div className="px-4 py-2 border-t border-border-light dark:border-border-dark bg-surface-secondary/20">
        <a
          href={bimHighlightUrl(modelId, elementIds)}
          className="flex items-center justify-center gap-2 w-full h-8 rounded-lg
                     bg-oe-blue/10 hover:bg-oe-blue/20 text-oe-blue text-xs font-medium
                     transition-colors"
          onClick={(e) => {
            e.preventDefault();
            onClose();
            window.location.href = bimHighlightUrl(modelId, elementIds);
          }}
        >
          <Cuboid size={14} />
          {t('boq.open_in_bim_viewer', { defaultValue: 'Open in BIM Viewer' })}
        </a>
      </div>
    </div>
  );
});

/* ── PDF / DWG source info popover ───────────────────────────────── */
/* Compact popover for non-BIM source links. Shows what the linked
 * measurement / annotation is worth (area / length / volume) and gives
 * the user a single click to jump into the source viewer with the
 * exact item pre-focused. Picks the quantity apply action when the
 * cell grid context exposes an update callback, so the same popover
 * doubles as a "set quantity from source" affordance. */
interface PdfDwgSourcePopoverProps {
  kind: 'pdf' | 'dwg';
  anchor: DOMRect;
  sourceName: string | null;
  page?: number | null;
  measurementId?: string | null;
  drawingId?: string | null;
  annotationId?: string | null;
  positionData: Record<string, unknown> | null;
  deepLink: string;
  onClose: () => void;
  onNavigate: () => void;
  onApplyQuantity?: (id: string, data: Record<string, unknown>, oldData: Record<string, unknown>) => void;
  /**
   * Issue #285: measurement-system-aware quantity API. When present the
   * source measurement value + unit are SHOWN converted into the user's
   * system; the value APPLIED via "Set as quantity" stays metric-canonical
   * (it is written straight into the position's quantity field).
   */
  displayQuantity?: DisplayQuantityApi;
}

function PdfDwgSourcePopover(props: PdfDwgSourcePopoverProps) {
  const {
    kind,
    anchor,
    sourceName,
    page,
    measurementId,
    drawingId,
    annotationId,
    positionData,
    onClose,
    onNavigate,
    onApplyQuantity,
    displayQuantity,
  } = props;
  const { t } = useTranslation();
  const popRef = useRef<HTMLDivElement>(null);

  // Pull numeric quantities out of the position metadata. Both the PDF
  // takeoff editor and the DWG annotation editor write the computed
  // measurement back to position.metadata at link time, so we don't need
  // an API round-trip here — the data is already local.
  const meta = (positionData?.metadata ?? {}) as Record<string, unknown>;
  const numericFromMeta = (keys: string[]): number | null => {
    for (const k of keys) {
      const raw = meta[k];
      const num = typeof raw === 'number' ? raw : parseFloat(String(raw));
      if (Number.isFinite(num) && num !== 0) return num;
    }
    return null;
  };
  const measurementValue =
    kind === 'pdf'
      ? numericFromMeta(['pdf_measurement_value', 'pdf_area', 'pdf_length'])
      : numericFromMeta(['dwg_measurement_value', 'dwg_area', 'dwg_length']);
  const measurementUnit = (meta[kind === 'pdf' ? 'pdf_measurement_unit' : 'dwg_measurement_unit'] as string | undefined)
    ?? (meta[kind === 'pdf' ? 'pdf_unit' : 'dwg_unit'] as string | undefined)
    ?? '';
  const measurementType = (meta[kind === 'pdf' ? 'pdf_measurement_type' : 'dwg_annotation_type'] as string | undefined) ?? null;

  // Issue #285: DISPLAY the source measurement in the user's measurement
  // system. The stored value + the value APPLIED as the quantity stay
  // metric-canonical (see ``applyQuantity`` below). Identity for metric /
  // unmapped units, so this is a no-op outside imperial.
  const displayMeasurementValue =
    measurementValue !== null && displayQuantity
      ? displayQuantity.convert(measurementValue, measurementUnit).value
      : measurementValue;
  const displayMeasurementUnit = displayQuantity
    ? displayQuantity.unitFor(measurementUnit)
    : measurementUnit;

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (popRef.current && !popRef.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  const width = 320;
  const left = Math.min(anchor.right + 8, window.innerWidth - width - 8);
  const top = Math.max(8, Math.min(anchor.top, window.innerHeight - 240));

  const canApply =
    !!positionData?.id && !!onApplyQuantity && measurementValue !== null;
  // A row fed by a takeoff measurement can always pull the live figure from the
  // server, even when no value was copied into its metadata at link time.
  const updateFromTakeoff = useUpdateFromTakeoff();
  const canUpdateFromTakeoff = kind === 'pdf' && !!positionData?.id && !!onApplyQuantity && !!measurementId;

  const applyQuantity = () => {
    if (!canApply || measurementValue === null) return;
    const id = positionData!.id as string;
    const oldMeta = meta;
    // Build a provenance label using the same shape the picker / takeoff
    // module use, so the quantity-cell icon and unit-cell short label both
    // appear (cellRenderers QuantityCellRenderer/UnitCellRenderer key off
    // ``pdf_measurement_source`` / ``dwg_annotation_source``).
    const label =
      kind === 'pdf'
        ? `Takeoff: ${sourceName ?? measurementType ?? 'measurement'}${page != null ? ` (page ${page})` : ''}`
        : `DWG: ${sourceName ?? measurementType ?? 'annotation'}`;
    const linkKey = kind === 'pdf' ? 'pdf_measurement_source' : 'dwg_annotation_source';
    onApplyQuantity!(
      id,
      {
        quantity: measurementValue,
        metadata: {
          ...oldMeta,
          [linkKey]: label,
        },
      },
      { ...positionData, quantity: positionData?.quantity },
    );
    onClose();
  };

  const accent = kind === 'pdf'
    ? 'from-rose-500 to-rose-600 ring-semantic-error/20'
    : 'from-amber-500 to-amber-600 ring-semantic-warning/20';
  const accentBg = 'bg-oe-blue/10 text-oe-blue';

  return (
    <div
      ref={popRef}
      style={{ position: 'fixed', left, top, width, zIndex: 9999 }}
      className="rounded-xl shadow-2xl border border-border-light dark:border-border-dark
                 bg-white dark:bg-surface-elevated overflow-hidden animate-card-in"
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
      role="dialog"
      aria-label={kind === 'pdf' ? 'PDF takeoff source' : 'DWG drawing source'}
    >
      {/* Header */}
      <div className="flex items-center justify-between px-3.5 py-2 border-b border-border-light dark:border-border-dark bg-surface-secondary/30">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className={`h-5 w-5 inline-flex items-center justify-center rounded ${accentBg}`}>
            {kind === 'pdf' ? <Ruler size={12} /> : <PencilRuler size={12} />}
          </span>
          <span className="oe-overline">
            {kind === 'pdf'
              ? t('boq.source_pdf', { defaultValue: 'PDF takeoff' })
              : t('boq.source_dwg', { defaultValue: 'DWG drawing' })}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="h-5 w-5 flex items-center justify-center rounded text-content-tertiary
                     hover:text-content-primary hover:bg-surface-tertiary transition-colors"
          aria-label={t('common.close', { defaultValue: 'Close' })}
        >
          <X size={12} />
        </button>
      </div>

      {/* Body */}
      <div className="px-3.5 py-3 space-y-2">
        {/* Source document name */}
        <div>
          <div className="oe-overline mb-0.5">
            {t('boq.source_doc_label', { defaultValue: 'Source document' })}
          </div>
          <div className="text-xs font-medium text-content-primary truncate" title={sourceName || ''}>
            {sourceName || t('boq.source_doc_unknown', { defaultValue: 'Unknown document' })}
          </div>
          {kind === 'pdf' && page && (
            <div className="text-2xs text-content-tertiary mt-0.5">
              {t('boq.source_pdf_page', { defaultValue: 'Page {{page}}', page })}
            </div>
          )}
          {kind === 'dwg' && drawingId && (
            <div className="text-2xs text-content-tertiary font-mono mt-0.5 truncate">
              {drawingId.slice(0, 8)}…
            </div>
          )}
        </div>

        {/* Measurement value(s) */}
        <div>
          <div className="oe-overline mb-1">
            {t('boq.source_measurement_label', { defaultValue: 'Measurement' })}
          </div>
          {measurementValue !== null ? (
            <div className="flex items-baseline gap-1.5">
              <span className="text-[20px] font-semibold tabular-nums text-content-primary leading-none">
                {(displayMeasurementValue ?? measurementValue).toLocaleString(getNumberLocale(), { minimumFractionDigits: 2, maximumFractionDigits: 4 })}
              </span>
              {displayMeasurementUnit && (
                <span className="text-2xs text-content-secondary font-medium">{displayMeasurementUnit}</span>
              )}
              {measurementType && (
                <span className="ml-auto text-2xs uppercase tracking-wide text-content-tertiary bg-surface-secondary/60 px-1.5 py-0.5 rounded">
                  {measurementType}
                </span>
              )}
            </div>
          ) : (
            <div className="text-2xs text-content-tertiary italic">
              {t('boq.source_no_measurement', { defaultValue: 'Measurement data not stored locally - open the source to view details.' })}
            </div>
          )}
        </div>

        {/* Identifier (debug-friendly but readable) */}
        {(measurementId || annotationId) && (
          <div>
            <div className="oe-overline mb-0.5">
              {t('boq.source_id_label', { defaultValue: 'Item id' })}
            </div>
            <div className="text-2xs font-mono text-content-tertiary truncate">
              {(measurementId || annotationId || '').slice(0, 12)}…
            </div>
          </div>
        )}
      </div>

      {/* Footer actions */}
      <div className="px-3.5 py-2.5 border-t border-border-light dark:border-border-dark bg-surface-secondary/20 flex items-center gap-2">
        {canApply && (
          <button
            type="button"
            onClick={applyQuantity}
            className={`flex-1 h-8 flex items-center justify-center gap-1.5 rounded-md text-2xs font-semibold text-white bg-gradient-to-r ${accent} ring-1 shadow-sm hover:shadow-md active:scale-[0.98] transition-all`}
            title={t('boq.source_apply_qty_title', { defaultValue: 'Set this value as the BOQ position quantity' })}
          >
            <ArrowRight size={12} />
            {t('boq.source_apply_qty', { defaultValue: 'Set as quantity' })}
          </button>
        )}
        {canUpdateFromTakeoff && (
          <button
            type="button"
            onClick={() => {
              void updateFromTakeoff(positionData!.id as string);
              onClose();
            }}
            className="h-8 px-2.5 flex items-center justify-center gap-1.5 rounded-md text-2xs font-semibold text-semantic-warning bg-semantic-warning/10 hover:bg-semantic-warning/20 transition-colors"
            title={t('takeoff_drift.update_row_hint', { defaultValue: 'Write the linked measured quantity into this position, replacing a hand-typed figure' })}
            data-testid="pdf-popover-update-from-takeoff"
          >
            <RefreshCw size={12} />
            {t('takeoff_drift.update_from_takeoff', { defaultValue: 'Update from takeoff' })}
          </button>
        )}
        <button
          type="button"
          onClick={onNavigate}
          className={`${canApply ? 'h-8 px-3' : 'flex-1 h-8'} flex items-center justify-center gap-1.5 rounded-md text-2xs font-semibold text-oe-blue bg-oe-blue/10 hover:bg-oe-blue/20 transition-colors`}
          title={t('boq.source_open_title', { defaultValue: 'Open the source document in its viewer, focused on this item' })}
        >
          <ExternalLink size={12} />
          {t('boq.source_open', { defaultValue: 'Open source' })}
        </button>
      </div>
    </div>
  );
}

/* ── Inline Number Input ──────────────────────────────────────────── */

/**
 * Read what was typed into a resource row's quantity or rate: a formula
 * (`=2*PI()*3`, `12.5 x 4`) is evaluated, anything else goes through the
 * shared decimal grammar, so `1.234,56` and `1 234,56` are 1234.56 rather than
 * the 1.234 and 1 that a first-comma replace produced. NaN when unreadable.
 */
export function parseInlineNumber(text: string): number {
  const trimmed = text.trim();
  if (isFormula(trimmed)) {
    const evaluated = evaluateFormula(trimmed);
    return evaluated !== null ? evaluated : NaN;
  }
  return parseDecimalInput(trimmed) ?? NaN;
}

function InlineNumberInput({
  value,
  onCommit,
  className,
  fmt,
}: {
  value: number;
  onCommit: (v: number) => void;
  className?: string;
  fmt: Intl.NumberFormat;
}) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  const startEdit = useCallback(() => {
    setText(String(value));
    setEditing(true);
    setTimeout(() => inputRef.current?.select(), 0);
  }, [value]);

  // Resource-row qty/rate use this input. Like the position quantity cell,
  // we want Excel-style formulas: typing "=2*PI()*3" or "12.5 x 4" commits
  // the evaluated number. isFormula gates the formula path so a plain number
  // goes through the locale-aware decimal parser (see parseInlineNumber).
  const commit = useCallback(() => {
    setEditing(false);
    const parsed = parseInlineNumber(text);
    if (!isNaN(parsed) && parsed !== value) {
      onCommit(parsed);
    }
  }, [text, value, onCommit]);

  // Live formula preview in edit mode — same fx feedback as the position
  // quantity editor, scaled down for the resource row's tighter footprint.
  const livePreview = useMemo(() => {
    if (!editing) return null;
    const trimmed = text.trim();
    if (!isFormula(trimmed)) return null;
    const v = evaluateFormula(trimmed);
    return v !== null ? v : NaN;
  }, [editing, text]);

  if (editing) {
    return (
      <span className="relative inline-block w-full">
        <input
          ref={inputRef}
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit();
            if (e.key === 'Escape') setEditing(false);
          }}
          className={`bg-white dark:bg-surface-primary border border-oe-blue rounded px-1 py-0 text-right tabular-nums outline-none w-full ${className ?? ''}`}
          aria-label={t('boq.inline_edit_number', { defaultValue: 'Edit value' })}
          placeholder="123  or  =2*PI()*3"
          autoFocus
        />
        {livePreview !== null && (
          <span
            className={`absolute right-0 top-full mt-0.5 text-2xs tabular-nums pointer-events-none whitespace-nowrap z-10 px-1 rounded shadow-sm bg-surface-elevated border ${
              isNaN(livePreview)
                ? 'border-semantic-error/30 text-semantic-error'
                : 'border-semantic-success/30 text-semantic-success font-semibold'
            }`}
          >
            {isNaN(livePreview) ? <AlertTriangle size={10} strokeWidth={2} /> : '= ' + fmt.format(livePreview)}
          </span>
        )}
      </span>
    );
  }

  return (
    <span
      onDoubleClick={startEdit}
      className={`cursor-text hover:bg-oe-blue-subtle/50 rounded px-1 transition-colors ${className ?? ''}`}
      title={t('boq.double_click_to_edit', { defaultValue: 'Double-click to edit' })}
    >
      {fmt.format(value)}
    </span>
  );
}

function InlineTextInput({
  value,
  onCommit,
  className,
}: {
  value: string;
  onCommit: (v: string) => void;
  className?: string;
}) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  const startEdit = useCallback(() => {
    setText(value);
    setEditing(true);
    setTimeout(() => inputRef.current?.select(), 0);
  }, [value]);

  const commit = useCallback(() => {
    setEditing(false);
    const trimmed = text.trim();
    if (trimmed && trimmed !== value) {
      onCommit(trimmed);
    }
  }, [text, value, onCommit]);

  if (editing) {
    return (
      <input
        ref={inputRef}
        type="text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit();
          if (e.key === 'Escape') setEditing(false);
        }}
        className={`bg-white dark:bg-surface-primary border border-oe-blue rounded px-1 py-0 outline-none ${className ?? ''}`}
        aria-label={t('boq.inline_edit_text', { defaultValue: 'Edit text' })}
        autoFocus
      />
    );
  }

  return (
    <span
      onDoubleClick={startEdit}
      className={`cursor-text hover:bg-oe-blue-subtle/50 rounded px-1 transition-colors truncate ${className ?? ''}`}
      title={t('boq.double_click_to_edit', { defaultValue: 'Double-click to edit' })}
    >
      {value}
    </span>
  );
}

/* ── Editable Resource Row ───────────────────────────────────────── */

/* ── Column slot model ───────────────────────────────────────────────
 *  v2.9.29 — full-width resource rows now drive their layout from the
 *  live AG Grid column list rather than from a fixed ``ColWidths`` map.
 *  This is what fixes the "custom regional-preset columns shift the
 *  resource numeric slots" bug: with N custom columns inserted between
 *  ``total`` and ``_actions``, the resource row used to absorb that N×W
 *  width into its ``flex-1`` name slot, knocking unit/qty/rate/total
 *  out of vertical alignment with the position rows above. By iterating
 *  ``api.getAllDisplayedColumns()`` and rendering one fixed-width slot
 *  per column, the resource row now matches the grid's column geometry
 *  exactly — custom columns included. */
interface ColumnSlot {
  colId: string;
  width: number;
}

/**
 * Subscribe to AG Grid's column-state events and return the live list
 * of displayed columns (id + actual width). The resource full-width
 * renderer reads this list every render so its slot geometry stays in
 * lock-step with the grid (drag-resize, custom-column add/remove, hide
 * via Manage Columns dialog, etc.).
 *
 * Why state + event listeners instead of `useMemo([api])`: AG Grid does
 * NOT change `api` identity when columns resize or visibility toggles,
 * so a memo keyed only on `api` would never invalidate. We mirror the
 * same pattern BOQGrid uses for `refreshCells` after positions change.
 */
function useDisplayedColumnSlots(api: GridApi | undefined | null): ColumnSlot[] {
  const [, force] = useState(0);
  useEffect(() => {
    if (!api) return undefined;
    const bump = () => force((n) => n + 1);
    // Cover every event that can change column geometry. AG Grid v32
    // fires individual events for resize / visibility / move; covering
    // all three keeps the resource row aligned during any user gesture.
    api.addEventListener('columnResized', bump);
    api.addEventListener('columnVisible', bump);
    api.addEventListener('columnMoved', bump);
    api.addEventListener('displayedColumnsChanged', bump);
    return () => {
      api.removeEventListener('columnResized', bump);
      api.removeEventListener('columnVisible', bump);
      api.removeEventListener('columnMoved', bump);
      api.removeEventListener('displayedColumnsChanged', bump);
    };
  }, [api]);
  if (!api) return [];
  const cols: Column[] = api.getAllDisplayedColumns?.() ?? [];
  return cols.map((c) => ({ colId: c.getColId(), width: c.getActualWidth() }));
}

/**
 * v2.9.31: ``leftPad`` is now exactly the combined width of the three
 * pre-ordinal helper columns (``_drag`` + ``_checkbox`` + ``_expand``).
 * The earlier ``+56`` indent nudge made every downstream slot start 56px
 * right of the corresponding position cell, so Unit/Qty/Rate/Total no
 * longer aligned column-for-column with the position row above —
 * exactly the regression the v2.9.29 column-driven refactor was meant
 * to fix. Visual differentiation between position and resource rows
 * still comes from background tone, inset shadow, and the provenance
 * left-edge bar; we don't need a horizontal shift on top of that.
 */
function computeLeftPad(slots: ColumnSlot[]): number {
  const get = (id: string) => slots.find((s) => s.colId === id)?.width ?? 0;
  return get('_drag') + get('_checkbox') + get('_expand');
}

/** Columns that contribute to ``leftPad`` and therefore should NOT be
 *  rendered as standalone slots (their width is already in the pad). */
const LEFT_PAD_COL_IDS = new Set<string>(['_drag', '_checkbox', '_expand']);

/**
 * Inline unit input for resource rows. Accepts free-form values and
 * persists novel ones via `saveCustomUnit` so they appear next time.
 *
 * Mirrors the position-row ``UnitCellEditor`` UX: portaled dropdown
 * anchored to the input, ArrowUp/ArrowDown navigation, Enter/Tab to
 * commit the highlighted option (or the typed text if nothing is
 * highlighted), Escape to cancel, click-to-pick on any option, and
 * filtering as the user types.
 *
 * The dropdown is rendered via ``createPortal`` to ``document.body``
 * so the row's ``overflow:hidden`` containers don't clip it. Resources
 * are full-width custom rows (not AG Grid editable cells), so this
 * component owns the entire edit lifecycle — no AG Grid editor
 * registry is involved. Double-click on the display span enters edit
 * mode (matches ``InlineTextInput`` and AG Grid's standard cell-edit
 * activation gesture).
 */
function InlineUnitInput({
  value,
  onCommit,
  className,
  displayValue,
}: {
  value: string;
  onCommit: (v: string) => void;
  className?: string;
  /**
   * Issue #285: optional at-rest label shown WHEN NOT editing (e.g. the
   * imperial form "sq ft"). The edit lifecycle still seeds from and
   * commits the canonical ``value`` (metric token), so storage never
   * receives an imperial unit string. Omit ⇒ display the canonical
   * ``value`` (unchanged behaviour for every non-imperial caller).
   */
  displayValue?: string;
}) {
  const { t, i18n } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState('');
  const [open, setOpen] = useState(true);
  const [activeIdx, setActiveIdx] = useState(0);
  const [anchorRect, setAnchorRect] = useState<DOMRect | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  // Idempotency guard so the trailing onBlur doesn't double-commit
  // after Enter/Tab/click-pick already committed.
  const committedRef = useRef(false);

  const allOptions = useMemo(() => {
    const list = getUnitsForLocale(i18n.language);
    if (value && !list.includes(value)) return [...list, value];
    return list;
  }, [i18n.language, value]);

  const filtered = useMemo(() => {
    const q = text.trim().toLowerCase();
    if (!q || q === value.trim().toLowerCase()) return allOptions;
    const starts: string[] = [];
    const contains: string[] = [];
    for (const u of allOptions) {
      const lc = u.toLowerCase();
      if (lc.startsWith(q)) starts.push(u);
      else if (lc.includes(q)) contains.push(u);
    }
    return [...starts, ...contains];
  }, [text, value, allOptions]);

  // Keep activeIdx within bounds when filter shrinks.
  useEffect(() => {
    if (activeIdx >= filtered.length) setActiveIdx(0);
  }, [filtered.length, activeIdx]);

  const startEdit = useCallback(() => {
    setText(value);
    setEditing(true);
    setOpen(true);
    setActiveIdx(0);
    committedRef.current = false;
    setTimeout(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    }, 0);
  }, [value]);

  const commitWith = useCallback(
    (raw: string) => {
      if (committedRef.current) return;
      committedRef.current = true;
      setEditing(false);
      setOpen(false);
      const trimmed = raw.trim();
      if (trimmed && trimmed !== value) {
        // Persist user-typed unit so it shows up in future suggestions.
        saveCustomUnit(trimmed);
        onCommit(trimmed);
      }
    },
    [value, onCommit],
  );
  const commit = useCallback(() => commitWith(text), [text, commitWith]);

  const cancelEdit = useCallback(() => {
    committedRef.current = true;
    setEditing(false);
    setOpen(false);
  }, []);

  // Recompute the anchor rect every time the dropdown is shown / the
  // window scrolls / resizes, so the portal stays glued to the input.
  useLayoutEffect(() => {
    if (!editing || !open) return;
    const updateAnchor = () => {
      if (inputRef.current) setAnchorRect(inputRef.current.getBoundingClientRect());
    };
    updateAnchor();
    window.addEventListener('scroll', updateAnchor, true);
    window.addEventListener('resize', updateAnchor);
    return () => {
      window.removeEventListener('scroll', updateAnchor, true);
      window.removeEventListener('resize', updateAnchor);
    };
  }, [editing, open]);

  // Scroll the active option into view as the user navigates.
  useEffect(() => {
    if (!editing || !open || !listRef.current) return;
    const el = listRef.current.querySelector<HTMLLIElement>(`[data-idx="${activeIdx}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [activeIdx, editing, open]);

  // Native mousedown listener on the portaled <ul>. Mirrors the
  // ``UnitCellEditor`` rationale: a synthetic React handler may miss
  // the event if the host re-renders the row mid-flush; reading the
  // picked value off ``data-unit-value`` on the closest <li> is
  // resilient because the attribute is set at render time.
  useEffect(() => {
    if (!editing || !open) return;
    const ul = listRef.current;
    if (!ul) return;
    const handler = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      const li = target?.closest?.('li[role="option"]') as HTMLElement | null;
      if (!li || !ul.contains(li)) return;
      const picked = li.getAttribute('data-unit-value');
      if (picked == null) return;
      // Prevent the input from blurring (which would close the editor
      // before our commit runs) and stop outside-click detectors.
      e.preventDefault();
      commitWith(picked);
    };
    ul.addEventListener('mousedown', handler);
    return () => ul.removeEventListener('mousedown', handler);
  }, [editing, open, commitWith]);

  if (editing) {
    return (
      <div className="relative w-full h-full">
        <input
          ref={inputRef}
          type="text"
          value={text}
          maxLength={20}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActiveIdx(0);
          }}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              const sel = filtered[activeIdx];
              if (open && sel != null) commitWith(sel);
              else commit();
            } else if (e.key === 'Escape') {
              e.preventDefault();
              if (open) setOpen(false);
              else cancelEdit();
            } else if (e.key === 'ArrowDown') {
              e.preventDefault();
              setOpen(true);
              setActiveIdx((i) => Math.min(filtered.length - 1, i + 1));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setActiveIdx((i) => Math.max(0, i - 1));
            } else if (e.key === 'Tab') {
              // Plain Tab commits the current text — same behaviour as Enter
              // on a free-typed value, lets the user blow past the dropdown.
              commit();
            }
          }}
          onBlur={(e) => {
            // Defer so a click on a list item commits the picked value first.
            const next = e.relatedTarget as HTMLElement | null;
            if (next && listRef.current?.contains(next)) return;
            setTimeout(() => {
              if (committedRef.current) return;
              setOpen(false);
              commit();
            }, 100);
          }}
          className={`w-full h-full bg-white dark:bg-surface-primary border border-oe-blue rounded px-1 py-0 outline-none text-xs text-center font-mono ${className ?? ''}`}
          aria-label={t('boq.inline_edit_unit', { defaultValue: 'Edit unit' })}
          autoComplete="off"
          role="combobox"
          aria-expanded={open}
          aria-autocomplete="list"
        />
        {open && filtered.length > 0 && anchorRect && createPortal(
          (() => {
            const MAX_HEIGHT = 256;
            const GUTTER = 4;
            const spaceBelow = window.innerHeight - anchorRect.bottom;
            const flipAbove = spaceBelow < 160 && anchorRect.top > spaceBelow;
            const top = flipAbove
              ? Math.max(8, anchorRect.top - GUTTER - MAX_HEIGHT)
              : anchorRect.bottom + GUTTER;
            const left = Math.min(
              anchorRect.left,
              window.innerWidth - 200,
            );
            return (
              <ul
                ref={listRef}
                role="listbox"
                tabIndex={-1}
                className="fixed z-[10001] max-h-64
                           overflow-y-auto rounded border border-border-light bg-surface-elevated
                           shadow-xl text-xs"
                style={{
                  top: `${top}px`,
                  left: `${Math.max(0, left)}px`,
                  minWidth: `${Math.max(160, anchorRect.width)}px`,
                }}
                onMouseDown={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  e.nativeEvent.stopImmediatePropagation();
                }}
                onClick={(e) => {
                  e.stopPropagation();
                  e.nativeEvent.stopImmediatePropagation();
                }}
              >
                {filtered.map((u, idx) => (
                  <li
                    key={u + idx}
                    data-idx={idx}
                    data-unit-value={u}
                    role="option"
                    aria-selected={idx === activeIdx}
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={(e) => {
                      e.stopPropagation();
                      e.nativeEvent.stopImmediatePropagation();
                      if (!committedRef.current) commitWith(u);
                    }}
                    className={`cursor-pointer px-2 py-1 font-mono whitespace-nowrap ${
                      idx === activeIdx
                        ? 'bg-oe-blue text-white'
                        : 'text-content-primary hover:bg-surface-secondary'
                    }`}
                  >
                    {u}
                  </li>
                ))}
              </ul>
            );
          })(),
          document.body,
        )}
      </div>
    );
  }

  return (
    <span
      onDoubleClick={startEdit}
      className={`cursor-text hover:bg-oe-blue-subtle/50 rounded px-1 transition-colors truncate ${className ?? ''}`}
      title={t('boq.double_click_to_edit', { defaultValue: 'Double-click to edit' })}
    >
      {displayValue ?? value}
    </span>
  );
}

/**
 * Resource type picker — fit-content badge button with portal popover.
 *
 * The native &lt;select&gt; element sizes itself to its longest option, which
 * left every resource-type badge stretched to the width of "EQUIPMENT".
 * Replacing it with a button lets the badge fit its own current label
 * (MATERIAL / LABOR / EQUIPMENT) and gives us a popover we can style.
 */
function ResourceTypePicker({
  value,
  onChange,
  t,
  isVariant = false,
}: {
  value: string;
  onChange: (next: string) => void;
  t: (key: string, opts?: Record<string, string>) => string;
  /** Override the displayed chip label/colour with a clear "Variant" tag
   *  when the underlying resource has a variant catalog. The dropdown still
   *  exposes the full Material / Labor / Equipment / … list so the user can
   *  reclassify if needed; only the BUTTON face changes. */
  isVariant?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const btnRef = useRef<HTMLButtonElement>(null);

  const baseBadge = RESOURCE_TYPE_BADGE[value] ?? RESOURCE_TYPE_BADGE.other ?? { bg: 'bg-surface-secondary text-content-secondary', label: '?' };
  const baseLabel = getResourceTypeLabel(value, t);
  const variantLabel = t('boq.resource_type_variant_chip', { defaultValue: 'Variant' });
  const label = isVariant ? variantLabel : baseLabel;
  const badge = isVariant
    ? {
        ...baseBadge,
        bg: 'bg-gradient-to-br from-violet-500 to-purple-600 text-white ring-1 ring-violet-300/40 shadow-[0_1px_3px_rgba(139,92,246,0.45)]',
      }
    : baseBadge;

  useEffect(() => {
    if (!open) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (btnRef.current && btnRef.current.contains(e.target as Node)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocMouseDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocMouseDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const togglePicker = (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (open) {
      setOpen(false);
      return;
    }
    if (btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      setPos({ top: rect.bottom + 4, left: rect.left });
    }
    setOpen(true);
  };

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        onClick={togglePicker}
        className={`shrink-0 inline-flex items-center justify-center h-4 px-1.5 rounded
                    text-2xs font-semibold uppercase tracking-wider whitespace-nowrap
                    cursor-pointer outline-none border-0 focus:ring-1 focus:ring-oe-blue ${badge.bg}`}
        title={
          isVariant
            ? t('boq.resource_type_variant_tooltip', {
                defaultValue:
                  'Variant resource - pick from {{base}} catalog. Click to reclassify resource type.',
                base: baseLabel,
              })
            : t('boq.resource_type', { defaultValue: 'Resource type' })
        }
        aria-label={
          isVariant
            ? t('boq.resource_type_variant_tooltip', {
                defaultValue:
                  'Variant resource - pick from {{base}} catalog. Click to reclassify resource type.',
                base: baseLabel,
              })
            : t('boq.resource_type', { defaultValue: 'Resource type' })
        }
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        {label}
      </button>
      {open && pos && createPortal(
        <div
          role="listbox"
          className="fixed z-popover bg-surface-primary border border-border-light rounded-md
                     shadow-lg py-1 min-w-[160px] max-h-[260px] overflow-auto"
          style={{ top: pos.top, left: pos.left }}
          onMouseDown={(e) => e.stopPropagation()}
        >
          {RESOURCE_TYPES.map((rt) => {
            const b = RESOURCE_TYPE_BADGE[rt.value] ?? RESOURCE_TYPE_BADGE.other ?? { bg: 'bg-surface-secondary text-content-secondary', label: '?' };
            const selected = rt.value === value;
            return (
              <button
                key={rt.value}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={(e) => {
                  e.stopPropagation();
                  onChange(rt.value);
                  setOpen(false);
                }}
                className={`flex items-center gap-2 w-full px-2 py-1.5 text-2xs text-left
                            hover:bg-surface-secondary transition-colors
                            ${selected ? 'bg-oe-blue-subtle/30' : ''}`}
              >
                <span className={`inline-flex items-center justify-center h-4 w-4 rounded
                                  text-2xs font-semibold ${b.bg}`}>
                  {b.label}
                </span>
                <span className="text-content-primary uppercase tracking-wider font-medium">
                  {getResourceTypeLabel(rt.value, t)}
                </span>
                {selected && <Check size={12} strokeWidth={2.5} className="ml-auto text-oe-blue" />}
              </button>
            );
          })}
        </div>,
        document.body,
      )}
    </>
  );
}

/**
 * Resource currency combobox — picks from suggestions OR accepts a
 * custom 3-letter code. Native <input list="…"> was hiding its
 * dropdown for narrow inputs (60px) and gave no visible chevron, so
 * users couldn't tell a list existed and the saved free-text value
 * wasn't surfacing in the UI. This explicit combobox solves both:
 * a button shows the current code + chevron, clicking opens a portal
 * popover with a search-and-add input on top, the project FX group,
 * and the global ISO 4217 list.  Hitting Enter on a non-empty
 * search saves whatever the user typed as a custom currency, which
 * is then highlighted amber wherever it appears.
 */
function ResourceCurrencyCombobox({
  value,
  onCommit,
  projectGroup,
  otherGroup,
  fxRate,
  fxSource,
  baseCode,
  onCommitFxRate,
  isForeign,
  t,
}: {
  value: string;
  onCommit: (next: string) => void;
  projectGroup: string[];
  otherGroup: string[];
  /** Foreign→base rate (1 unit of `value` in `baseCode`). */
  fxRate?: number | undefined;
  fxSource?: 'project' | 'global' | 'none';
  baseCode?: string;
  onCommitFxRate?: (rate: number) => void;
  /** True iff `value !== baseCode`. */
  isForeign?: boolean;
  t: (key: string, opts?: Record<string, string>) => string;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const [search, setSearch] = useState('');
  const btnRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const projectSet = useMemo(() => new Set(projectGroup), [projectGroup]);
  const otherSet = useMemo(() => new Set(otherGroup), [otherGroup]);
  const isUserDefined = value.length > 0 && !projectSet.has(value) && !otherSet.has(value);

  useEffect(() => {
    if (!open) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (btnRef.current?.contains(e.target as Node)) return;
      // Allow clicks inside the popover (handled via stopPropagation in popover root)
      const popover = document.getElementById('oe-currency-popover');
      if (popover?.contains(e.target as Node)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDocMouseDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocMouseDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const togglePopover = (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (open) { setOpen(false); return; }
    if (btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      setPos({ top: rect.bottom + 4, left: rect.left });
    }
    setSearch('');
    setOpen(true);
    // Focus the search input on next tick once the popover is mounted.
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const commit = (raw: string) => {
    const next = raw.trim().toUpperCase().slice(0, 6);
    if (next === '' || next === value) { setOpen(false); return; }
    onCommit(next);
    // Issue #157 — when the user picks a foreign currency, keep the popover
    // open so the inline FX-rate row (which persists into the project) is
    // the next thing they touch. Only auto-close when they pick the base
    // currency (no rate needed). The previous check read the PREVIOUS
    // currency's ``fxRate`` (a stale prop — the parent hasn't re-rendered
    // with the new currency's rate yet), so it closed on some foreign picks
    // that actually still needed a project rate, hiding the input and
    // leaving the section subtotal looking "stuck".
    const nextIsForeign = !!baseCode && next !== baseCode;
    if (!nextIsForeign) {
      setOpen(false);
    }
  };

  // Filter both groups by the search prefix (case-insensitive); when the
  // search yields no exact match, show an "Add custom" affordance so the
  // user knows a free-text submission is supported.
  const q = search.trim().toUpperCase();
  const matchProject = projectGroup.filter((c) => !q || c.includes(q));
  const matchOther = otherGroup.filter((c) => !q || c.includes(q));
  const exactMatch = q.length > 0 && (matchProject.includes(q) || matchOther.includes(q));
  const canAddCustom = q.length >= 2 && !exactMatch;

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        onClick={togglePopover}
        className={`shrink-0 h-4 px-1 rounded text-2xs font-mono uppercase tracking-wide
                    text-center cursor-pointer outline-none focus:ring-1 focus:ring-oe-blue
                    inline-flex items-center justify-center gap-0.5
                    ${isUserDefined
                      ? 'bg-semantic-warning-bg border border-semantic-warning/60 text-semantic-warning font-semibold'
                      : 'bg-surface-primary border border-border-light text-content-secondary'}`}
        style={{ minWidth: '36px' }}
        title={isUserDefined
          ? t('boq.resource_currency_custom', {
              defaultValue: 'Custom currency: {{code}} (not in project FX or ISO 4217 list)',
              code: value,
            })
          : t('boq.resource_currency_pick', {
              defaultValue: 'Currency - {{symbol}} {{code}}',
              symbol: CURRENCY_SYMBOL[value] ?? '',
              code: value,
            })}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t('boq.resource_currency', { defaultValue: 'Currency' })}
      >
        <span className="truncate">{value}</span>
        <ChevronDown size={8} className="opacity-60" />
      </button>
      {open && pos && createPortal(
        <div
          id="oe-currency-popover"
          role="listbox"
          className="fixed z-popover bg-surface-primary border border-border-light rounded-md
                     shadow-lg w-[220px] max-h-[320px] flex flex-col"
          style={{ top: pos.top, left: pos.left }}
          onMouseDown={(e) => e.stopPropagation()}
        >
          <div className="p-2 border-b border-border-light">
            <input
              ref={inputRef}
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value.toUpperCase().slice(0, 6))}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  if (canAddCustom) commit(q);
                  else if (matchProject[0] || matchOther[0]) commit(matchProject[0] ?? matchOther[0]!);
                }
              }}
              placeholder={t('boq.resource_currency_search', { defaultValue: 'Type or search (e.g. EUR, MYC)' })}
              className="w-full h-7 px-2 text-[11px] font-mono uppercase tracking-wide
                         text-center bg-surface-secondary border border-border-light rounded
                         outline-none focus:ring-1 focus:ring-oe-blue"
              autoComplete="off"
              spellCheck={false}
            />
            {canAddCustom && (
              <button
                type="button"
                onClick={() => commit(q)}
                className="mt-1.5 w-full h-6 rounded text-[10px] font-bold uppercase tracking-wide
                           bg-semantic-warning-bg hover:bg-semantic-warning-bg
                           text-semantic-warning border border-semantic-warning
                           flex items-center justify-center gap-1"
              >
                <Plus size={10} />
                <span>{t('boq.resource_currency_add_custom', { defaultValue: 'Add custom: {{code}}', code: q })}</span>
              </button>
            )}
            {/* FX rate editor — visible when the row's currency differs
                from the project base. Lets the estimator confirm or
                tweak the rate without leaving the picker. Project-
                scoped FX rates (set by the BOQ owner) are read-only
                here; the global localStorage rate is editable. */}
            {isForeign && baseCode && onCommitFxRate && (
              <div className="mt-2 pt-2 border-t border-border-light/60">
                <div className="text-2xs uppercase tracking-wider text-content-tertiary mb-1">
                  {t('boq.fx_rate_label', { defaultValue: 'FX rate' })}
                  {fxSource === 'project' ? (
                    <span className="ml-1 px-1 rounded bg-oe-blue-subtle text-oe-blue-text text-2xs font-semibold">
                      {t('boq.fx_rate_project_badge', { defaultValue: 'PROJECT' })}
                    </span>
                  ) : (
                    // Issue #157 — a 'global' (device/seed) rate converts the
                    // resource ROW but NOT the section subtotal, which only
                    // reads project rates. So anything that isn't a project
                    // rate must prompt the estimator to set one, otherwise the
                    // section sum silently stays unconverted.
                    <span className="ml-1 px-1 rounded bg-semantic-warning-bg text-semantic-warning text-2xs font-semibold">
                      {t('boq.fx_rate_missing_badge', { defaultValue: 'SET RATE' })}
                    </span>
                  )}
                </div>
                <PopoverFxRateRow
                  foreignCode={value}
                  baseCode={baseCode}
                  rate={fxRate}
                  readOnly={fxSource === 'project'}
                  isProjectRate={fxSource === 'project'}
                  onCommit={onCommitFxRate}
                  t={t}
                  autoFocus={fxSource !== 'project'}
                />
                {fxSource !== 'project' && (
                  <p className="mt-1 text-2xs text-semantic-warning leading-tight">
                    {fxSource === 'global'
                      ? t('boq.fx_rate_confirm_hint', {
                          defaultValue:
                            'Default rate filled in - press Enter to apply it to this project so the section subtotal converts, or type your own.',
                        })
                      : t('boq.fx_rate_required_hint', {
                          defaultValue:
                            'Enter the exchange rate so the section subtotal recomputes.',
                        })}
                  </p>
                )}
              </div>
            )}
          </div>
          <div className="overflow-auto flex-1 py-1">
            {matchProject.length > 0 && (
              <div className="oe-overline px-2 py-1">
                {t('boq.currency_group_project', { defaultValue: 'Project' })}
              </div>
            )}
            {matchProject.map((code) => (
              <CurrencyOption
                key={`p-${code}`}
                code={code}
                selected={code === value}
                custom={false}
                onPick={() => commit(code)}
              />
            ))}
            {matchOther.length > 0 && (
              <div className="oe-overline px-2 py-1 border-t border-border-light/60">
                {t('boq.currency_group_world', { defaultValue: 'World currencies' })}
              </div>
            )}
            {matchOther.map((code) => (
              <CurrencyOption
                key={`w-${code}`}
                code={code}
                selected={code === value}
                custom={false}
                onPick={() => commit(code)}
              />
            ))}
            {/* Surface the currently saved custom value at the bottom so
                the user can confirm it's persisted. */}
            {isUserDefined && (!q || value.includes(q)) && (
              <>
                <div className="px-2 py-1 text-2xs font-semibold uppercase tracking-wider text-semantic-warning border-t border-border-light/60">
                  {t('boq.currency_group_custom', { defaultValue: 'Custom (saved)' })}
                </div>
                <CurrencyOption
                  code={value}
                  selected
                  custom
                  onPick={() => setOpen(false)}
                />
              </>
            )}
            {matchProject.length === 0 && matchOther.length === 0 && !canAddCustom && (
              <div className="px-2 py-3 text-2xs text-center text-content-quaternary">
                {t('boq.resource_currency_no_match', { defaultValue: 'No matches - type at least 2 letters to add a custom code.' })}
              </div>
            )}
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}

/**
 * FX rate row inside the currency popover. Shows "1 ¤foreign = X ¤base"
 * with X editable in place. Replaces the previous inline FX widget
 * which used to live on the row itself; moving it into the popover
 * frees horizontal space and keeps unit/qty/rate column boundaries
 * aligned with the parent position row.
 */
function PopoverFxRateRow({
  foreignCode,
  baseCode,
  rate,
  readOnly,
  isProjectRate,
  onCommit,
  t,
  autoFocus,
}: {
  foreignCode: string;
  baseCode: string;
  rate: number | undefined;
  readOnly: boolean;
  /** True when ``rate`` is already a PROJECT fx_rate (vs a device/seed
   *  suggestion). When false, committing the pre-filled value — even
   *  unchanged — persists it to the project so the section subtotal
   *  converts (Issue #157). */
  isProjectRate?: boolean;
  onCommit: (next: number) => void;
  t: (key: string, opts?: Record<string, string>) => string;
  /** Focus the input when the popover opens with a foreign currency that
   *  has no project FX rate yet — issue #157 follow-up so the section
   *  subtotal recompute is visibly tied to the rate the user must confirm. */
  autoFocus?: boolean;
}) {
  const [draft, setDraft] = useState(rate != null ? String(Number(rate.toFixed(6))) : '');
  const inputRef = useRef<HTMLInputElement>(null);
  // Only commit on blur when the field was actually edited, so navigating
  // away from a pre-filled seed rate doesn't silently persist it. An
  // explicit Enter forces the commit (the "press Enter to apply" flow).
  const dirtyRef = useRef(false);
  const lastCommittedRef = useRef<number | null>(null);
  useEffect(() => {
    setDraft(rate != null ? String(Number(rate.toFixed(6))) : '');
  }, [rate]);
  useEffect(() => {
    if (autoFocus && !readOnly && inputRef.current) {
      inputRef.current.focus();
      inputRef.current.select();
    }
  }, [autoFocus, readOnly]);

  const reset = () => setDraft(rate != null ? String(Number(rate.toFixed(6))) : '');

  const commit = (force: boolean) => {
    if (readOnly) return;
    // Shared decimal grammar: a first-comma replace read `1.234,56` as 1.234.
    const n = parseDecimalInput(draft) ?? NaN;
    if (!Number.isFinite(n) || n <= 0) {
      reset();
      dirtyRef.current = false;
      return;
    }
    // Commit when: the user edited the value (dirty), OR an explicit Enter
    // forced it. Skip a value we just committed to avoid a double write
    // from the Enter→blur sequence. For a non-project (seed) rate the
    // committed value can equal ``rate`` — that's the whole point: it
    // promotes the seed into the project so the section converts.
    const changedVsRate = n !== rate;
    const alreadyCommitted = lastCommittedRef.current === n;
    if ((force || dirtyRef.current || (!isProjectRate && changedVsRate)) && !alreadyCommitted) {
      lastCommittedRef.current = n;
      onCommit(n);
    }
    dirtyRef.current = false;
  };

  return (
    <div className="flex items-center gap-1 text-2xs font-mono">
      <span className="text-content-secondary">1 {foreignCode} =</span>
      <input
        ref={inputRef}
        type="text"
        value={draft}
        onChange={(e) => { setDraft(e.target.value); dirtyRef.current = true; }}
        onBlur={() => commit(false)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); commit(true); (e.target as HTMLInputElement).blur(); }
          if (e.key === 'Escape') {
            reset();
            dirtyRef.current = false;
            (e.target as HTMLInputElement).blur();
          }
        }}
        readOnly={readOnly}
        placeholder="—"
        spellCheck={false}
        autoComplete="off"
        className={`flex-1 min-w-0 h-5 px-1 rounded text-center tabular-nums
                    outline-none focus:ring-1 focus:ring-oe-blue
                    ${readOnly
                      ? 'bg-surface-secondary/40 border border-border-light/60 text-content-tertiary cursor-not-allowed'
                      : rate == null
                      ? 'bg-semantic-warning-bg border border-semantic-warning/60 text-semantic-warning cursor-text'
                      : 'bg-surface-primary border border-border-light text-content-primary cursor-text'}`}
        aria-label={t('boq.fx_rate_input', { defaultValue: 'FX rate {{from}}→{{to}}', from: foreignCode, to: baseCode })}
      />
      <span className="text-content-secondary">{baseCode}</span>
    </div>
  );
}

function CurrencyOption({
  code,
  selected,
  custom,
  onPick,
}: {
  code: string;
  selected: boolean;
  custom: boolean;
  onPick: () => void;
}) {
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      onClick={(e) => { e.stopPropagation(); onPick(); }}
      className={`flex items-center gap-2 w-full px-2 py-1.5 text-2xs text-left
                  hover:bg-surface-secondary transition-colors
                  ${selected ? (custom ? 'bg-semantic-warning/10' : 'bg-oe-blue-subtle/30') : ''}`}
    >
      <span className={`inline-flex items-center justify-center w-7 text-2xs font-mono ${custom ? 'text-semantic-warning font-semibold' : 'text-content-secondary'}`}>
        {CURRENCY_SYMBOL[code] ?? '·'}
      </span>
      <span className={`font-mono uppercase tracking-wide ${custom ? 'text-semantic-warning font-semibold' : 'text-content-primary'}`}>
        {code}
      </span>
      {selected && <Check size={12} strokeWidth={2.5} className="ml-auto text-oe-blue" />}
    </button>
  );
}

export function EditableResourceRow({ data, ctx, slots, leftPad }: { data: Record<string, unknown>; ctx: FullGridContext; slots: ColumnSlot[]; leftPad: number }) {
  const { t } = useTranslation();
  const resourceType = (data._resourceType as string) || 'other';
  const qty = (data._resourceQty as number) ?? 0;
  const rate = (data._resourceRate as number) ?? 0;
  // Issue #555: under the whole-position basis the row shows and edits the
  // quantity for the whole position; the stored per-unit norm stays in qty.
  const basis = (data._resourceBasis as ResourceQuantityBasis | undefined) ?? 'per_unit';
  const positionQty = Number(data._positionQuantity) || 0;
  const positionUnit = (data._positionUnit as string | undefined) || ctx.t('boq.position_unit_fallback', { defaultValue: 'unit' });
  const shownQty = basis === 'per_position' ? Number(data._resourceQtyForPosition) || 0 : qty;
  // ``total`` stays computed from the metric-canonical qty * rate so it is
  // invariant across measurement systems (Issue #285). Only the qty / rate
  // INPUTS below are shown converted; the displayed pair still multiplies
  // to this same total because the rate is re-expressed reciprocally.
  const total = shownQty * rate;
  // Issue #285: resources carry their own unit (``_resourceUnit``). Show qty
  // converted into the user's system and the rate reciprocally so the row
  // reconciles; the inline editors reverse the edit back to metric before
  // committing (see handleQtyChange / handleRateChange). Identity for
  // metric / unmapped units, so these are safe to compute unconditionally.
  const resourceUnitForDisplay = (data._resourceUnit as string | undefined) ?? '';
  const displayQty = ctx.displayQuantity
    ? ctx.displayQuantity.convert(shownQty, resourceUnitForDisplay).value
    : shownQty;
  const displayRate = ctx.displayQuantity
    ? ctx.displayQuantity.convertRate(rate, resourceUnitForDisplay)
    : rate;
  const baseCurrency = ctx.currencyCode ?? 'EUR';
  const resourceCurrency = (data._resourceCurrency as string | undefined) || baseCurrency;
  const isForeign = resourceCurrency !== baseCurrency;

  /* ── Variant re-pick state (v2.6.26+) ────────────────────────────────
   *  available_variants is cached on the resource at apply-time. When
   *  present (>= 2 variants) we surface a "▾ N options" pill in the
   *  unit_rate cell that opens the existing CWICR VariantPicker. The
   *  4px left-edge bar marks provenance: blue for an explicit pick,
   *  amber for an auto-default-from-mean, none when the resource has
   *  no variant link. */
  const availableVariants = (data._resourceAvailableVariants as CostVariant[] | undefined);
  const availableVariantStats = (data._resourceAvailableVariantStats as VariantStats | undefined);
  const resourceVariant = data._resourceVariant as
    | { label: string; price: number; index: number }
    | undefined;
  const resourceVariantDefault = data._resourceVariantDefault as 'mean' | 'median' | undefined;
  const resourceVariantSnapshot = data._resourceVariantSnapshot as
    | { label?: string; rate?: number; currency?: string; captured_at?: string; source?: string }
    | undefined;
  const hasVariants =
    Array.isArray(availableVariants) &&
    availableVariants.length >= 2 &&
    availableVariantStats != null;
  const canRepick = hasVariants && typeof ctx.onRepickResourceVariant === 'function';

  // Provenance bar colour:
  //   blue   → explicit user pick (resource.variant set)
  //   amber  → auto-default (variant_default set)
  //   violet → variant resource w/ no pick yet (visual flag for the row)
  //   none   → plain row, no variant link
  let variantBarTone: 'blue' | 'amber' | 'violet' | null = null;
  if (resourceVariant) variantBarTone = 'blue';
  else if (resourceVariantDefault) variantBarTone = 'amber';
  else if (hasVariants) variantBarTone = 'violet';

  const [variantPickerOpen, setVariantPickerOpen] = useState(false);
  const variantPillRef = useRef<HTMLButtonElement>(null);
  const closeVariantPicker = useCallback(() => setVariantPickerOpen(false), []);

  /* ── Auto-open hook ────────────────────────────────────────────────
   *  When the user clicks the position-description "V" icon, the parent
   *  grid stashes a one-shot signal naming this exact (positionId, resIdx)
   *  pair. We pop our picker open in response, then ask the parent to
   *  clear the signal so a re-render with stale state doesn't re-open
   *  the picker after the user has dismissed it.
   *
   *  Skipped when the row carries no variants — defensive, the parent
   *  shouldn't fire the signal for non-variant rows in the first place.
   */
  const openVariantSignal = ctx.openVariantPickerFor;
  const clearOpenVariant = ctx.onClearOpenVariantPicker;
  useEffect(() => {
    if (!openVariantSignal || !hasVariants) return;
    const myPosId = data._parentPositionId as string;
    const myResIdx = data._resourceIndex as number;
    if (
      openVariantSignal.positionId === myPosId &&
      openVariantSignal.resourceIdx === myResIdx
    ) {
      setVariantPickerOpen(true);
      clearOpenVariant?.();
    }
  }, [openVariantSignal, clearOpenVariant, hasVariants, data]);

  const handleRepick = useCallback(
    (chosen: CostVariant) => {
      setVariantPickerOpen(false);
      const posIdLocal = data._parentPositionId as string;
      const resIdxLocal = data._resourceIndex as number;
      ctx.onRepickResourceVariant?.(posIdLocal, resIdxLocal, chosen.label);
    },
    [ctx, data],
  );

  const handleRepickUseDefault = useCallback(
    (strategy: 'mean' | 'median') => {
      // The re-pick endpoint expects an explicit variant label; map the
      // mean/median strategy to the closest variant in the cache. Mirrors
      // the position-level pill's "Use average" CTA without forcing a
      // separate backend code path.
      if (!availableVariants || availableVariants.length === 0 || !availableVariantStats) {
        setVariantPickerOpen(false);
        return;
      }
      const target = strategy === 'mean' ? availableVariantStats.mean : availableVariantStats.median;
      let bestIdx = 0;
      let bestDelta = Number.POSITIVE_INFINITY;
      for (let i = 0; i < availableVariants.length; i++) {
        const v = availableVariants[i];
        if (!v) continue;
        const d = Math.abs(v.price - target);
        if (d < bestDelta) {
          bestDelta = d;
          bestIdx = i;
        }
      }
      const chosen = availableVariants[bestIdx];
      if (chosen) {
        const posIdLocal = data._parentPositionId as string;
        const resIdxLocal = data._resourceIndex as number;
        ctx.onRepickResourceVariant?.(posIdLocal, resIdxLocal, chosen.label);
      }
      setVariantPickerOpen(false);
    },
    [availableVariants, availableVariantStats, ctx, data],
  );

  // Pill tooltip — surface variant code + price + delta-vs-mean chip.
  const variantPillTooltip = (() => {
    if (!hasVariants) return '';
    const meanRate = Number(availableVariantStats!.mean);
    const minRate = Number(availableVariantStats!.min);
    const maxRate = Number(availableVariantStats!.max);
    const range = `${fmtFixed(minRate, 2)} – ${fmtFixed(maxRate, 2)} ${resourceCurrency}`;
    if (resourceVariant) {
      const delta =
        meanRate > 0
          ? Math.round(((Number(resourceVariant.price) - meanRate) / meanRate) * 100)
          : null;
      const deltaStr =
        delta == null ? '' : ` (${delta > 0 ? '+' : ''}${delta}% vs avg)`;
      return ctx.t('boq.resource_variant_pill_tooltip_picked', {
        defaultValue:
          'Variant: {{label}} @ {{price}} {{currency}}{{delta}}. Click to switch.',
        label: resourceVariant.label,
        price: fmtFixed(Number(resourceVariant.price), 2),
        currency: resourceCurrency,
        delta: deltaStr,
      });
    }
    if (resourceVariantDefault) {
      return ctx.t('boq.resource_variant_pill_tooltip_default', {
        defaultValue:
          'Auto-applied with {{strategy}} rate. {{count}} options ({{range}}). Click to refine.',
        strategy: resourceVariantDefault === 'mean' ? 'average' : 'median',
        count: availableVariantStats!.count,
        range,
      });
    }
    return ctx.t('boq.resource_variant_pill_tooltip_unset', {
      defaultValue:
        '{{count}} priced variants available ({{range}}). Click to pick one.',
      count: availableVariantStats!.count,
      range,
    });
  })();

  const variantBarTooltip = (() => {
    if (variantBarTone === null) return '';
    const captured = resourceVariantSnapshot?.captured_at;
    if (variantBarTone === 'blue' && resourceVariant) {
      return ctx.t('boq.resource_variant_bar_tooltip_picked', {
        defaultValue: 'Explicit variant: {{label}}{{captured}}',
        label: resourceVariant.label,
        captured: captured ? ` · captured ${captured.split('T')[0]}` : '',
      });
    }
    if (variantBarTone === 'amber' && resourceVariantDefault) {
      return ctx.t('boq.resource_variant_bar_tooltip_default', {
        defaultValue:
          'Auto-default ({{strategy}}){{captured}} - click pill to refine.',
        strategy: resourceVariantDefault,
        captured: captured ? ` · captured ${captured.split('T')[0]}` : '',
      });
    }
    return '';
  })();
  const fxRates = ctx.fxRates ?? [];
  const fxEntry = isForeign ? fxRates.find((r) => r.currency === resourceCurrency) : undefined;
  // Project-scoped FX rates (set by the BOQ owner) take priority. When
  // missing, fall back to the global localStorage-persisted store so an
  // estimator can pick e.g. JPY without the BOQ owner having pre-loaded
  // a rate. Inline editing of the rate writes to the global store.
  const ratesVsUsd = useFxRatesStore((s) => s.ratesVsUsd);
  const setGlobalRate = useFxRatesStore((s) => s.setRate);
  const globalRate = isForeign ? getFxRate(resourceCurrency, baseCurrency, ratesVsUsd) : undefined;
  const fxRate: number | undefined = fxEntry?.rate ?? globalRate;
  const fxSource: 'project' | 'global' | 'none' = fxEntry?.rate
    ? 'project'
    : (globalRate != null ? 'global' : 'none');
  const hasFxRate = !isForeign || (typeof fxRate === 'number' && fxRate > 0);
  const totalInBase = isForeign && hasFxRate ? total * (fxRate ?? 1) : total;

  // When the user edits the global rate inline, we store "1 unit of <foreign> = X <USD>".
  // Math: rate(foreign→base) = rateVsUsd(foreign) / rateVsUsd(base)
  //   ⇒ rateVsUsd(foreign) = rate(foreign→base) * rateVsUsd(base)
  const handleFxRateChange = useCallback(
    (newRateForeignToBase: number) => {
      if (!Number.isFinite(newRateForeignToBase) || newRateForeignToBase <= 0) return;
      // Device-local mirror — keeps the row's fallback display instant and
      // survives a rejected project save (read-only viewers still see it).
      const baseVsUsd = ratesVsUsd[baseCurrency] ?? 1;
      setGlobalRate(resourceCurrency, newRateForeignToBase * baseVsUsd);
      // Issue #157 (skolodi) — persist into the PROJECT fx_rates so the
      // SECTION subtotal (which converts ONLY through project rates), the
      // backend rollup and every export pick it up. This is the link that
      // was missing: the rate used to live only in the global store, which
      // the section sum ignores, so the total looked "stuck" after a
      // currency change to a currency the project had no rate for.
      ctx.onUpsertProjectFxRate?.(resourceCurrency, newRateForeignToBase);
    },
    [resourceCurrency, baseCurrency, ratesVsUsd, setGlobalRate, ctx],
  );

  const formattedTotal = fmtWithCurrency(total, ctx.locale ?? getNumberLocale(), resourceCurrency);
  const formattedTotalInBase = isForeign && hasFxRate
    ? fmtWithCurrency(totalInBase, ctx.locale ?? getNumberLocale(), baseCurrency)
    : null;

  const posId = data._parentPositionId as string;
  const resIdx = data._resourceIndex as number;
  const storedName = (data._resourceName as string) || '';
  // For variant resources, the display name MUST surface the abstract
  // base (``price_abstract_resource_common_start``). Legacy applies
  // stored only the variable_part / "description (label)" form, so we
  // recompose at display time when the cached stats carry common_start
  // and the stored name doesn't already start with it. Plain rows pass
  // straight through.
  const variantCommonStart =
    (availableVariantStats as { common_start?: string } | undefined)?.common_start?.trim() ?? '';
  const variantLabelForName = resourceVariant?.label?.trim() ?? '';
  // Resolve the matching variant in the cached available_variants array
  // so we can prefer its ``full_label`` (backend-composed
  // common_start + variable_part, truncated to 400 chars). The picked
  // ``resourceVariant`` only carries label/price/index — the full_label
  // lives on the original catalog variant. Match by index first, fall
  // back to label.
  const matchingFullVariant: CostVariant | undefined = (() => {
    if (!Array.isArray(availableVariants) || !resourceVariant) return undefined;
    const byIdx = availableVariants.find(
      (v) => typeof v.index === 'number' && v.index === resourceVariant.index,
    );
    if (byIdx) return byIdx;
    return availableVariants.find(
      (v) => (v.label || '').trim() === variantLabelForName,
    );
  })();
  const variantFullLabel = (matchingFullVariant?.full_label || '').trim();
  // Variant resource name resolution priority:
  //   1. ``v.full_label`` from the matching cached variant (backend
  //      composes ``common_start + variable_part``, truncated to 400 chars).
  //   2. ``${common_start} ${variant.label}`` composed at render time.
  //   3. ``variant.label`` alone.
  //   4. ``common_start`` alone (no pick yet, just the base).
  const labelStartsWithCommon =
    variantLabelForName.length > 0 &&
    variantCommonStart.length > 0 &&
    variantLabelForName.toLowerCase().startsWith(variantCommonStart.toLowerCase());
  let composedVariantName = '';
  if (variantFullLabel) {
    composedVariantName = variantFullLabel;
  } else if (variantCommonStart && variantLabelForName && !labelStartsWithCommon) {
    composedVariantName = `${variantCommonStart} ${variantLabelForName}`.trim();
  } else if (variantLabelForName) {
    composedVariantName = variantLabelForName;
  } else if (variantCommonStart) {
    composedVariantName = variantCommonStart;
  }
  // Final name resolution. Three cases:
  //   1. No stored name yet (fresh in-flight pick) → use composed.
  //   2. Stored name + composed name + composed extends stored with the
  //      common_start prefix → use composed. This self-heals legacy rows
  //      whose stamp lost the prefix (e.g. stored="C25/30 delivered",
  //      composed="Beton, Sortenliste C C25/30 delivered") so the
  //      estimator always sees the abstract base alongside the variable
  //      part — what the user expects for variant resources.
  //   3. Otherwise use stored (preserves user-renamed rows unchanged).
  // The earlier ``backend/scripts/backfill_variant_prefix.py`` migration
  // covers most legacy rows server-side; this client-side guard catches
  // the remaining ones without round-tripping.
  const storedTrim = storedName.trim();
  const composedTrim = composedVariantName.trim();
  const composedExtendsStored =
    storedTrim.length > 0 &&
    composedTrim.length > storedTrim.length &&
    variantCommonStart.length > 0 &&
    composedTrim.toLowerCase().endsWith(storedTrim.toLowerCase()) &&
    composedTrim.toLowerCase().startsWith(variantCommonStart.toLowerCase());
  const originalName = composedExtendsStored
    ? composedVariantName
    : (storedName || composedVariantName);
  const resourceCode = (data._resourceCode as string | undefined) || '';

  // Issue #285: the inline qty / rate inputs render DISPLAY values (qty
  // converted, rate reciprocal). Convert the typed value back to the
  // metric-canonical number before storing so we never persist an imperial
  // figure into a metric field. Identity for metric / unmapped units.
  const handleQtyChange = useCallback(
    (v: number) => {
      const metric = ctx.displayQuantity
        ? ctx.displayQuantity.toMetric(v, resourceUnitForDisplay)
        : v;
      const fields = resourceQuantityEdit(basis, metric, positionQty);
      if (ctx.onUpdateResourceFields) ctx.onUpdateResourceFields(posId, resIdx, fields);
      else ctx.onUpdateResource?.(posId, resIdx, 'quantity', fields.quantity ?? metric);
    },
    [ctx, posId, resIdx, resourceUnitForDisplay, basis, positionQty],
  );
  const handleRateChange = useCallback(
    (v: number) => {
      const metric = ctx.displayQuantity
        ? ctx.displayQuantity.toMetricRate(v, resourceUnitForDisplay)
        : v;
      ctx.onUpdateResource?.(posId, resIdx, 'unit_rate', metric);
    },
    [ctx, posId, resIdx, resourceUnitForDisplay],
  );

  // When the user edits the resource name, treat it as a customisation:
  // the linked catalogue code no longer represents this row, so clear it.
  // The "Save to my catalog" button (BookmarkPlus) then lets the user
  // persist the customised resource as a brand-new entry in their own
  // catalogue without overwriting the public CWICR row.
  const handleNameChange = useCallback(
    (v: string) => {
      const next = v.trim();
      // Compare against BOTH the stored name and the composed display
      // name — committing the prefilled "common_start · label" without
      // changes shouldn't trigger a rename.
      if (next === storedName.trim() || next === originalName.trim()) return;
      // Renaming a catalogued resource clears its code (the row is now a
      // user customisation). Both fields must land in ONE mutation —
      // sending two `onUpdateResource` calls would race on the React Query
      // cache: the second read sees the pre-name-change resources array
      // and overwrites the name we just sent. Symptom reported by user:
      // "the name resets to the old value, only the second click sticks."
      if (ctx.onUpdateResourceFields) {
        ctx.onUpdateResourceFields(
          posId,
          resIdx,
          resourceCode ? { name: v, code: '' } : { name: v },
        );
      } else {
        // Backward-compat path for grid contexts that haven't wired the
        // batched update yet — preserves the old (racy) behaviour rather
        // than crashing.
        ctx.onUpdateResource?.(posId, resIdx, 'name', v);
        if (resourceCode) ctx.onUpdateResource?.(posId, resIdx, 'code', '');
      }
    },
    [ctx, posId, resIdx, storedName, originalName, resourceCode],
  );

  const handleTypeChange = useCallback(
    (v: string) => ctx.onUpdateResource?.(posId, resIdx, 'type', v),
    [ctx, posId, resIdx],
  );

  const handleCurrencyChange = useCallback(
    (v: string) => {
      // Empty string is the explicit "use project base" sentinel — record
      // an empty string so the backend can clear the override.
      const value = v === baseCurrency ? '' : v;
      ctx.onUpdateResource?.(posId, resIdx, 'currency', value);
    },
    [ctx, posId, resIdx, baseCurrency],
  );

  // Currency dropdown — three groups, deduped:
  //   1. Project base + every fx_rates entry the BOQ owner already configured.
  //   2. The resource's current currency if it's outside both above
  //      (so the picker can faithfully render whatever was already saved).
  //   3. COMMON_CURRENCIES — global fallback so an international estimator
  //      can pick e.g. JPY for an imported component even when the project
  //      hasn't pre-loaded an FX rate. The "no FX" warning badge on the
  //      total cell flags missing-rate cases.
  const { projectGroup, otherGroup } = useMemo(() => {
    const seen = new Set<string>();
    const project: string[] = [];
    const other: string[] = [];
    if (baseCurrency) {
      project.push(baseCurrency);
      seen.add(baseCurrency);
    }
    for (const fx of fxRates) {
      if (fx.currency && !seen.has(fx.currency)) {
        project.push(fx.currency);
        seen.add(fx.currency);
      }
    }
    if (resourceCurrency && !seen.has(resourceCurrency)) {
      project.push(resourceCurrency);
      seen.add(resourceCurrency);
    }
    for (const code of COMMON_CURRENCIES) {
      if (!seen.has(code)) {
        other.push(code);
        seen.add(code);
      }
    }
    return { projectGroup: project, otherGroup: other };
  }, [baseCurrency, fxRates, resourceCurrency]);

  const totalTitle = (() => {
    if (!isForeign) {
      return basis === 'per_position'
        ? ctx.t('boq.resource_total_for_position', {
            defaultValue: '{{amount}} for the whole position ({{quantity}} {{unit}})',
            amount: formattedTotal,
            quantity: positionQty.toLocaleString(ctx.locale ?? getNumberLocale()),
            unit: positionUnit,
          })
        : ctx.t('boq.resource_total_per_unit', {
            defaultValue: '{{amount}} per 1 {{unit}} of the position',
            amount: formattedTotal,
            unit: positionUnit,
          });
    }
    if (hasFxRate && formattedTotalInBase) {
      return ctx.t('boq.resource_total_in_base', {
        defaultValue: '{{foreign}} ≈ {{base}} (1 {{code}} = {{rate}} {{baseCode}})',
        foreign: formattedTotal,
        base: formattedTotalInBase,
        code: resourceCurrency,
        rate: String(fxRate ?? ''),
        baseCode: baseCurrency,
      });
    }
    return ctx.t('boq.resource_no_fx_rate', {
      defaultValue: 'No FX rate configured for {{code}} - total shown in {{code}}',
      code: resourceCurrency,
    });
  })();

  /* ── Per-slot renderers ──────────────────────────────────────────
   *  Each function returns the resource-row content for one AG Grid
   *  column. The outer ``return`` below maps over ``slots`` and either
   *  invokes one of these (for known column IDs) or renders an empty
   *  placeholder of the right width (for everything else, including the
   *  custom regional-preset columns whose values are read directly from
   *  the parent position metadata via ``ctx.positions``). The slot
   *  geometry therefore matches the live grid columns 1:1 — adding,
   *  removing, hiding, or resizing any column repositions the resource
   *  row in lock-step with the position rows. */
  const renderOrdinalSlot = (width: number) => (
    <span
      key="ordinal"
      className="shrink-0 inline-flex items-center justify-end self-center pr-2 text-2xs font-mono whitespace-nowrap overflow-hidden"
      style={{ width: `${width}px` }}
      title={resourceCode
        ? ctx.t('boq.resource_catalog_code', { defaultValue: 'Catalogue code: {{code}}', code: resourceCode })
        : ctx.t('boq.resource_customised', { defaultValue: 'Customised resource - no catalogue code' })}
    >
      {resourceCode ? (
        <span className="font-normal tracking-tight text-content-tertiary/70 overflow-hidden text-ellipsis">
          {resourceCode}
        </span>
      ) : (
        <span className="text-content-quaternary/50">—</span>
      )}
    </span>
  );

  const renderBimLinkSlot = (width: number) => (
    <span
      key="_bim_link"
      className="shrink-0 inline-flex items-center justify-end self-center ps-2 pe-3"
      style={{ width: `${width}px` }}
    >
      <ResourceTypePicker
        value={resourceType}
        onChange={handleTypeChange}
        t={ctx.t}
        isVariant={hasVariants}
      />
    </span>
  );

  const renderDescriptionSlot = (width: number) => (
    <span
      key="description"
      className="shrink-0 truncate min-w-0 self-center text-left text-content-secondary font-medium inline-flex items-center gap-1 pl-1"
      style={{ width: `${width}px` }}
    >
      {hasVariants && (
        <span
          aria-hidden="true"
          title={ctx.t('boq.resource_is_variant_badge', {
            defaultValue: 'Variant resource - multiple price options available',
          })}
          className="shrink-0 relative inline-flex h-[18px] w-[18px] items-center justify-center
                     rounded-full overflow-hidden
                     bg-gradient-to-br from-violet-500 via-purple-500 to-fuchsia-600
                     text-white text-[9px] font-extrabold leading-none tracking-wider
                     ring-1 ring-white/30
                     shadow-[0_1px_3px_rgba(139,92,246,0.5),0_0_0_1px_rgba(139,92,246,0.2)]"
          data-testid={`resource-variant-badge-${data._resourceIndex}`}
        >
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 h-1/2 rounded-t-full
                       bg-gradient-to-b from-white/35 to-transparent"
          />
          <span className="relative z-10 drop-shadow-[0_1px_1px_rgba(0,0,0,0.25)]">V</span>
        </span>
      )}
      <InlineTextInput value={originalName} onCommit={handleNameChange} className="flex-1 min-w-0 text-xs text-left" />
    </span>
  );

  const renderUnitSlot = (width: number) => (
    <span
      key="unit"
      className="shrink-0 text-center text-content-tertiary self-center px-2"
      style={{ width: `${width}px` }}
    >
      <InlineUnitInput
        value={data._resourceUnit as string}
        displayValue={ctx.displayQuantity ? ctx.displayQuantity.unitFor(resourceUnitForDisplay) : undefined}
        onCommit={(v: string) => ctx.onUpdateResource?.(posId, resIdx, 'unit', v)}
        className="w-full text-xs text-center"
      />
    </span>
  );

  /* v3.0.4: pin the formatted number absolutely to the slot's right
   *  edge (right-2 = 8px = same as position cells' !pr-2). Auxiliary
   *  controls (combobox, variant pill) flow LEFT of the number,
   *  cannot push it off the column edge no matter how wide they get.
   *  Earlier flex-1 layouts let the input's flex sizing diverge from
   *  the position cell's text-right baseline, so columns visually
   *  shifted whenever a currency code or pill appeared. */
  const renderQuantitySlot = (width: number) => (
    <span
      key="quantity"
      className="shrink-0 self-stretch relative block"
      style={{ width: `${width}px` }}
    >
      <span className="absolute inset-y-0 left-2 right-2 flex items-center justify-end text-right tabular-nums text-content-secondary text-xs">
        <InlineNumberInput
          value={displayQty}
          onCommit={handleQtyChange}
          fmt={ctx.fmt}
          className="text-right tabular-nums text-xs !px-0"
        />
      </span>
    </span>
  );

  const renderUnitRateSlot = (width: number) => (
    <span
      key="unit_rate"
      className="shrink-0 self-stretch relative block"
      style={{ width: `${width}px` }}
    >
      <span className="absolute inset-y-0 left-2 right-2 flex items-center gap-1">
        {/* LEFT chrome: combobox + optional pill, packed at the start
            of the available space — they grow only as much as they need. */}
        <ResourceCurrencyCombobox
          value={resourceCurrency}
          onCommit={handleCurrencyChange}
          projectGroup={projectGroup}
          otherGroup={otherGroup}
          fxRate={fxRate}
          fxSource={fxSource}
          baseCode={baseCurrency}
          onCommitFxRate={handleFxRateChange}
          isForeign={isForeign}
          t={ctx.t}
        />
        {canRepick && (
          <button
            ref={variantPillRef}
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setVariantPickerOpen((open) => !open);
            }}
            onMouseDown={(e) => e.stopPropagation()}
            className={`shrink-0 inline-flex items-center gap-0.5 h-4 px-1 rounded text-2xs font-semibold
                        transition-colors cursor-pointer ${
                          resourceVariant
                            ? 'bg-oe-blue/15 text-oe-blue hover:bg-oe-blue/25'
                            : resourceVariantDefault
                            ? 'bg-semantic-warning-bg text-semantic-warning hover:bg-semantic-warning-bg'
                            : 'bg-surface-tertiary/60 text-content-secondary hover:bg-surface-tertiary'
                        }`}
            title={variantPillTooltip}
            aria-label={variantPillTooltip}
            aria-haspopup="dialog"
            aria-expanded={variantPickerOpen}
            data-testid={`resource-variant-pill-${data._resourceIndex}`}
          >
            {ctx.t('boq.resource_variant_pill', {
              defaultValue: '▾ {{count}}',
              count: availableVariantStats!.count,
            })}
          </button>
        )}
        {/* RIGHT: number pushed to the slot's right edge via ml-auto.
            Always sits at slot.right - 8px, independent of how wide
            the combobox / pill on the left render. */}
        <InlineNumberInput
          value={displayRate}
          onCommit={handleRateChange}
          fmt={ctx.fmt}
          className="ml-auto text-right tabular-nums text-content-secondary text-xs !px-0"
        />
      </span>
      {variantPickerOpen && hasVariants && (
        <VariantPicker
          variants={availableVariants!}
          stats={availableVariantStats!}
          defaultStrategy="mean"
          defaultIndex={resourceVariant?.index}
          anchorEl={variantPillRef.current}
          unitLabel={(data._resourceUnit as string) || ''}
          currency={resourceCurrency}
          onApply={handleRepick}
          onUseDefault={handleRepickUseDefault}
          onClose={closeVariantPicker}
        />
      )}
    </span>
  );

  const renderTotalSlot = (width: number) => (
    <span
      key="total"
      className="shrink-0 text-right tabular-nums font-medium text-content-primary flex items-center justify-end gap-1 self-center pr-2 pl-2"
      style={{ width: `${width}px` }}
      title={totalTitle}
    >
      {isForeign && !hasFxRate && (
        ctx.onOpenFxRateSettings ? (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              ctx.onOpenFxRateSettings?.();
            }}
            className="inline-flex items-center justify-center h-3 px-1 rounded
                       text-[8px] font-bold uppercase cursor-pointer
                       bg-semantic-warning-bg text-semantic-warning
                       hover:bg-semantic-warning-bg hover:text-semantic-warning
                       dark:hover:bg-amber-800/60 dark:hover:text-amber-100
                       focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-semantic-warning
                       transition-colors"
            title={ctx.t('boq.resource_no_fx_rate_click', {
              defaultValue: 'No FX rate configured for {{code}} - click to set one in Project Settings',
              code: resourceCurrency,
            })}
            aria-label={ctx.t('boq.resource_no_fx_rate_click', {
              defaultValue: 'No FX rate configured for {{code}} - click to set one in Project Settings',
              code: resourceCurrency,
            })}
          >
            <AlertTriangle size={10} strokeWidth={2} className="me-0.5 inline-block" /> {ctx.t('boq.resource_no_fx_short', { defaultValue: 'set FX' })}
          </button>
        ) : (
          <span
            className="inline-flex items-center justify-center h-3 px-1 rounded
                       text-[8px] font-bold uppercase
                       bg-semantic-warning-bg text-semantic-warning"
            title={ctx.t('boq.resource_no_fx_rate', {
              defaultValue: 'No FX rate configured for {{code}} - total shown in {{code}}',
              code: resourceCurrency,
            })}
          >
            <AlertTriangle size={10} strokeWidth={2} className="me-0.5 inline-block" /> no FX
          </span>
        )
      )}
      <span>{formattedTotal}</span>
    </span>
  );

  const renderActionsSlot = (width: number) => (
    <span
      key="_actions"
      className="shrink-0 flex items-center justify-center gap-0.5 self-center"
      style={{ width: `${width}px` }}
    >
      <button
        onClick={(e) => {
          e.stopPropagation();
          ctx.onSaveResourceToCatalog?.(posId, resIdx);
        }}
        className="shrink-0 h-4 w-4 flex items-center justify-center rounded
                   text-content-tertiary hover:text-oe-blue-text hover:bg-oe-blue-subtle
                   opacity-0 group-hover/res:opacity-100 transition-all"
        title={ctx.t('boq.save_to_catalog', { defaultValue: 'Save to My Catalog' })}
        aria-label={ctx.t('boq.save_to_catalog', { defaultValue: 'Save to My Catalog' })}
      >
        <BookmarkPlus size={12} />
      </button>
      <button aria-label={t('common.remove', { defaultValue: 'Remove' })}
        onClick={(e) => {
          e.stopPropagation();
          ctx.onRemoveResource?.(posId, resIdx);
        }}
        className="shrink-0 h-4 w-4 flex items-center justify-center rounded
                   text-content-tertiary hover:text-semantic-error hover:bg-semantic-error-bg
                   opacity-0 group-hover/res:opacity-100 transition-all"
      >
        <X size={10} />
      </button>
    </span>
  );

  const renderCustomColumnSlot = (slot: ColumnSlot) => {
    // Custom column (``custom_<name>``) — surface the per-resource value
    // if present, falling back to the parent position's value (mirrors
    // the column-defs valueGetter logic in columnDefs.ts so the value
    // is consistent regardless of which row type renders the cell).
    // Read-only for v2.9.29; per-resource editing on custom cols is a
    // follow-up.
    const fieldName = slot.colId.slice('custom_'.length);
    const parent = ctx.positions?.find((p) => p.id === posId);
    let display = '';
    if (parent) {
      const meta = parent.metadata as Record<string, unknown> | undefined;
      const resources = meta?.resources as Array<Record<string, unknown>> | undefined;
      const resMeta = resources?.[resIdx]?.metadata as Record<string, unknown> | undefined;
      const resCf = resMeta?.custom_fields as Record<string, unknown> | undefined;
      const resVal = resCf?.[fieldName];
      if (resVal !== undefined && resVal !== null && resVal !== '') {
        display = String(resVal);
      } else {
        const cf = meta?.custom_fields as Record<string, unknown> | undefined;
        const parentVal = cf?.[fieldName];
        if (parentVal !== undefined && parentVal !== null && parentVal !== '') {
          display = String(parentVal);
        }
      }
    }
    return (
      <span
        key={slot.colId}
        className="shrink-0 self-center text-xs text-content-tertiary truncate px-2 italic"
        style={{ width: `${slot.width}px` }}
        title={display}
      >
        {display}
      </span>
    );
  };

  return (
    <div
      // Uniform "sub-row under a position" treatment for ALL resources
      // (variant + plain). The very subtle background tint + inner top
      // shadow reads as "indented sub-item" without the heavy violet
      // wash older variants used. Variant rows still distinguish via the
      // existing left-edge provenance bar + V-pill in the rate cell, so
      // we don't need a separate background to call them out.
      className="relative flex items-stretch w-full h-full select-none group/res text-xs border-b border-border-light/50 transition-colors
                 bg-surface-secondary/35 dark:bg-surface-secondary/25
                 shadow-[inset_0_2px_3px_-1px_rgba(0,0,0,0.05)] dark:shadow-[inset_0_2px_3px_-1px_rgba(0,0,0,0.30)]
                 hover:bg-surface-secondary/55 dark:hover:bg-surface-secondary/40"
      style={{ paddingLeft: `${leftPad}px`, paddingRight: '4px' }}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
        ctx.onShowContextMenu?.(e, 'resource', data);
      }}
      data-resource-variant={hasVariants ? '1' : undefined}
    >
      {/* Provenance left-edge bar — 4px wide, full row height. Marks variant
          source so a quick scan reveals which resources were explicitly
          picked vs auto-defaulted vs unset-but-variant. Hidden when the
          resource has no variant link at all (legacy plain rows). */}
      {variantBarTone && (
        <span
          aria-hidden="true"
          title={variantBarTooltip}
          data-testid={`resource-variant-bar-${data._resourceIndex}-${variantBarTone}`}
          className={`absolute left-0 top-0 bottom-0 w-1 ${
            variantBarTone === 'blue'
              ? 'bg-oe-blue/70'
              : variantBarTone === 'amber'
              ? 'bg-semantic-warning'
              : 'bg-gradient-to-b from-violet-500 to-purple-600'
          }`}
        />
      )}

      {/* Column-driven slot rendering — one slot per displayed AG Grid
          column (excluding the three pre-ordinal columns whose width is
          absorbed into ``leftPad``). Known column IDs map to the rich
          slot factories above; anything else (custom regional-preset
          columns, future grid additions) renders a width-matched
          placeholder so column geometry stays in sync with position
          rows. Custom columns also surface their per-resource
          ``custom_fields`` value as read-only italic text. */}
      {slots.map((slot) => {
        if (LEFT_PAD_COL_IDS.has(slot.colId)) return null;
        switch (slot.colId) {
          case 'ordinal':
            return renderOrdinalSlot(slot.width);
          case '_bim_link':
            return renderBimLinkSlot(slot.width);
          case 'description':
            return renderDescriptionSlot(slot.width);
          case 'unit':
            return renderUnitSlot(slot.width);
          case 'quantity':
            return renderQuantitySlot(slot.width);
          case 'unit_rate':
            return renderUnitRateSlot(slot.width);
          case 'total':
            return renderTotalSlot(slot.width);
          case '_actions':
            return renderActionsSlot(slot.width);
          default:
            if (slot.colId.startsWith('custom_')) {
              return renderCustomColumnSlot(slot);
            }
            // Unknown / hidden-but-displayed column → empty placeholder
            // of correct width so downstream slots stay aligned.
            return (
              <span
                key={slot.colId}
                className="shrink-0 self-center"
                style={{ width: `${slot.width}px` }}
                aria-hidden="true"
              />
            );
        }
      })}
    </div>
  );
}

/* ── Variant Header Row ─────────────────────────────────────────────
 *  Synthetic row prepended above a position's component-resources when
 *  the position carries position-level CWICR variants
 *  (``metadata.cost_item_variants``). Renders with the EXACT same column
 *  geometry as ``EditableResourceRow`` so the abstract variant lines up
 *  cleanly with the regular components beneath it: same code / type /
 *  name / unit / qty / rate / total slots. The row is read-only and the
 *  only mutation surface is the "▾ N options" pill in the unit-rate
 *  cell — clicking it reopens the position-level VariantPicker, which on
 *  apply patches ``position.unit_rate`` and ``metadata.variant``.
 *
 *  Quantity = position quantity (the abstract resource inherits the
 *  position's volume — e.g. 1 t of steel — so qty × rate gives the
 *  same total as the position's unit_rate). Only the rate flips with
 *  variant choice. */
function VariantHeaderResourceRow({
  data,
  ctx,
  slots,
  leftPad,
}: {
  data: Record<string, unknown>;
  ctx: FullGridContext;
  slots: ColumnSlot[];
  leftPad: number;
}) {
  const positionId = data._parentPositionId as string;
  const headerName = (data._variantHeaderName as string) || '';
  const chosenLabel = data._variantHeaderChosenLabel as string | null;
  const chosenPrice = data._variantHeaderChosenPrice as number | null;
  const optCount = (data._variantHeaderCount as number) || 0;
  const currency = (data._variantHeaderCurrency as string) || 'EUR';
  const qty = (data._variantHeaderQty as number) || 0;
  const unitLabel = (data._variantHeaderUnit as string) || '';
  const triggerRef = useRef<HTMLButtonElement>(null);

  const openPicker = useCallback(() => {
    ctx.onOpenPositionVariantPicker?.(positionId, triggerRef.current);
  }, [ctx, positionId]);

  const rate = chosenPrice ?? 0;
  // ``total`` stays metric (qty * rate) so it is invariant across systems
  // (Issue #285). The displayed qty / rate pair still reconciles to it
  // because the rate is shown reciprocally.
  const total = qty * rate;
  // Issue #285: show qty converted + rate reciprocal against the variant
  // resource's unit; commits convert back to metric. Identity for metric /
  // unmapped units.
  const displayQty = ctx.displayQuantity
    ? ctx.displayQuantity.convert(qty, unitLabel).value
    : qty;
  const displayRate = ctx.displayQuantity
    ? ctx.displayQuantity.convertRate(rate, unitLabel)
    : rate;
  const displayUnitLabel = ctx.displayQuantity
    ? ctx.displayQuantity.unitFor(unitLabel)
    : unitLabel;
  const fmtNum = (n: number) => ctx.fmt.format(n);
  // Display name = ``price_abstract_resource_common_start`` as the base
  // + the chosen ``price_abstract_resource_variable_parts`` token (the
  // picked variant). When nothing's picked yet we show just the base.
  // Defensive: if the chosen label was stamped as the full label
  // (e.g. legacy mis-stamped imports), don't double up the prefix.
  // The position description never bleeds into this name.
  const trimmedBase = headerName.trim();
  const trimmedChosen = (chosenLabel ?? '').trim();
  const labelStartsWithBase =
    trimmedChosen.length > 0 &&
    trimmedBase.length > 0 &&
    trimmedChosen.toLowerCase().startsWith(trimmedBase.toLowerCase());
  let computedName: string;
  if (trimmedBase && trimmedChosen && !labelStartsWithBase) {
    computedName = `${trimmedBase} ${trimmedChosen}`;
  } else if (trimmedChosen) {
    computedName = trimmedChosen;
  } else {
    computedName = trimmedBase;
  }

  // Local edit state — the user can rename the variant resource inline.
  // On commit we POST the new name to the user's catalog (the same code
  // path the BookmarkPlus button on regular resources uses) so the row
  // "becomes" a regular saved article. The row keeps its variant
  // decorations so subsequent variant swaps still flip the rate.
  const [editedName, setEditedName] = useState(computedName);
  // Reset when the chosen variant changes upstream.
  useEffect(() => setEditedName(computedName), [computedName]);
  const isCustomName = editedName.trim() !== computedName.trim() && editedName.trim().length > 0;

  // qty / rate edit handlers. The variant row is a SYNTHETIC view of the
  // parent position, so commits flow into ``onUpdateVariantHeader`` which
  // patches ``position.quantity`` / ``position.unit_rate`` upstream.
  // Issue #285: the qty / rate inputs render DISPLAY values, so convert the
  // typed value back to metric storage before patching the position.
  // Identity for metric / unmapped units.
  const handleQtyCommit = useCallback(
    (v: number) => {
      const metric = ctx.displayQuantity ? ctx.displayQuantity.toMetric(v, unitLabel) : v;
      ctx.onUpdateVariantHeader?.(positionId, { quantity: metric });
    },
    [ctx, positionId, unitLabel],
  );
  const handleRateCommit = useCallback(
    (v: number) => {
      const metric = ctx.displayQuantity ? ctx.displayQuantity.toMetricRate(v, unitLabel) : v;
      ctx.onUpdateVariantHeader?.(positionId, { unit_rate: metric });
    },
    [ctx, positionId, unitLabel],
  );

  // When qty is unset / 0 we hide qty / rate / total entirely, per spec:
  // when there is no quantity, show nothing at all. The picker
  // and the editable name still render so the user can pick a variant or
  // promote the row before entering a quantity.
  const showNumbers = qty > 0;

  /* ── Per-slot renderers — same column-driven approach as
   *  ``EditableResourceRow``. The variant header inherits the position's
   *  geometry exactly, so custom regional-preset columns get empty
   *  width-matched placeholders (no per-resource value to surface — a
   *  variant header is an abstract synthetic row, not a stored
   *  resource). */
  const renderOrdinalSlot = (width: number) => (
    <span
      key="ordinal"
      className="shrink-0 inline-flex items-center justify-end self-center pr-2 text-2xs font-mono whitespace-nowrap overflow-hidden"
      style={{ width: `${width}px` }}
      title={ctx.t('boq.variant_header_code_tooltip', {
        defaultValue: 'Abstract variant resource - inherits the position quantity',
      })}
    >
      <span className="px-1 py-0.5 rounded bg-violet-200/60 dark:bg-violet-800/40 text-violet-800 dark:text-violet-200 font-semibold tracking-wider">
        VAR
      </span>
    </span>
  );

  const renderBimLinkSlot = (width: number) => (
    <span
      key="_bim_link"
      className="shrink-0 inline-flex items-center justify-end self-center ps-2 pe-3"
      style={{ width: `${width}px` }}
    >
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          openPicker();
        }}
        onMouseDown={(e) => e.stopPropagation()}
        className="inline-flex items-center px-1.5 py-0.5 rounded
                   bg-gradient-to-br from-violet-500 to-fuchsia-600 text-white
                   text-[9px] font-bold uppercase tracking-wider
                   ring-1 ring-white/30 shadow-[0_1px_3px_rgba(139,92,246,0.4)]
                   hover:from-violet-400 hover:to-fuchsia-500
                   hover:shadow-[0_2px_6px_rgba(217,70,239,0.5)]
                   hover:scale-105 active:scale-95
                   transition-all duration-150 cursor-pointer"
        title={ctx.t('boq.variant_header_type_tooltip', {
          defaultValue: 'Click to pick a price variant from the catalog',
        })}
        data-testid={`variant-header-chip-${positionId}`}
      >
        {ctx.t('boq.variant_header_type_label', { defaultValue: 'Variant' })}
      </button>
    </span>
  );

  const renderDescriptionSlot = (width: number) => (
    <span
      key="description"
      className="shrink-0 truncate min-w-0 self-center text-left text-content-primary font-medium pl-1 pr-1 inline-flex items-center gap-1"
      style={{ width: `${width}px` }}
      data-variant-header-interactive="1"
    >
      <InlineTextInput
        value={editedName}
        onCommit={(v) => setEditedName(v)}
        className="flex-1 min-w-0 text-xs text-left"
      />
    </span>
  );

  const renderUnitSlot = (width: number) => (
    <span
      key="unit"
      className="shrink-0 text-center text-content-secondary font-mono uppercase self-center px-2 text-2xs"
      style={{ width: `${width}px` }}
    >
      {displayUnitLabel || '—'}
    </span>
  );

  const renderQuantitySlot = (width: number) => (
    <span
      key="quantity"
      className="shrink-0 text-right tabular-nums text-content-secondary self-center pr-2 pl-2"
      style={{ width: `${width}px` }}
      data-variant-header-interactive="1"
      title={ctx.t('boq.variant_header_qty_edit_tooltip', {
        defaultValue: 'Double-click to edit quantity (synced with the position).',
      })}
    >
      {showNumbers ? (
        <InlineNumberInput
          value={displayQty}
          onCommit={handleQtyCommit}
          fmt={ctx.fmt}
          className="w-full text-xs !px-0"
        />
      ) : (
        ''
      )}
    </span>
  );

  const renderUnitRateSlot = (width: number) => (
    <span
      key="unit_rate"
      className="shrink-0 inline-flex items-center justify-end self-center gap-1 pr-2 pl-2"
      style={{ width: `${width}px` }}
      data-variant-header-interactive="1"
    >
      <button
        ref={triggerRef}
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          openPicker();
        }}
        onMouseDown={(e) => e.stopPropagation()}
        className="shrink-0 inline-flex items-center gap-0.5 h-4 px-1 rounded text-[9px] font-semibold
                   bg-gradient-to-br from-violet-500 to-fuchsia-600 text-white
                   ring-1 ring-white/30 shadow-[0_1px_3px_rgba(139,92,246,0.4)]
                   hover:from-violet-400 hover:to-fuchsia-500 hover:shadow-[0_2px_6px_rgba(217,70,239,0.5)]
                   hover:scale-105 active:scale-95
                   transition-all duration-150 cursor-pointer"
        title={ctx.t('boq.variant_header_pill_tooltip', {
          defaultValue: 'Choose / switch a price variant for this abstract resource',
        })}
        data-testid={`variant-header-pill-${positionId}`}
      >
        {'▾ '} {optCount}
      </button>
      {showNumbers && (
        <>
          <span className="shrink-0 inline-flex items-center justify-center w-7 text-2xs font-mono text-content-secondary">
            {currency}
          </span>
          <span className="flex-1 min-w-0 text-right tabular-nums text-content-primary text-xs font-semibold">
            <InlineNumberInput
              value={displayRate}
              onCommit={handleRateCommit}
              fmt={ctx.fmt}
              className="w-full text-xs !px-0"
            />
          </span>
        </>
      )}
    </span>
  );

  const renderTotalSlot = (width: number) => (
    <span
      key="total"
      className="shrink-0 text-right tabular-nums font-semibold text-content-primary self-center pr-2 pl-2"
      style={{ width: `${width}px` }}
    >
      {showNumbers ? fmtNum(total) : ''}
    </span>
  );

  const renderActionsSlot = (width: number) => (
    <span
      key="_actions"
      className="shrink-0 flex items-center justify-center gap-0.5 self-center"
      style={{ width: `${width}px` }}
    >
      {isCustomName && ctx.onSaveVariantHeaderToCatalog && (
        <button
          type="button"
          data-variant-header-interactive="1"
          onClick={(e) => {
            e.stopPropagation();
            ctx.onSaveVariantHeaderToCatalog?.(positionId, editedName);
          }}
          onMouseDown={(e) => e.stopPropagation()}
          className="shrink-0 h-4 w-4 flex items-center justify-center rounded
                     text-content-tertiary hover:text-oe-blue-text hover:bg-oe-blue-subtle
                     transition-all"
          title={ctx.t('boq.rs_save_variant_to_catalog', {
            defaultValue: 'Save as a regular article in your catalog',
          })}
          aria-label={ctx.t('boq.rs_save_variant_to_catalog', {
            defaultValue: 'Save as a regular article in your catalog',
          })}
        >
          <BookmarkPlus size={12} />
        </button>
      )}
    </span>
  );

  return (
    <div
      // Same uniform sub-row background as EditableResourceRow so variant
      // headers and regular resources read as one nested block under the
      // parent position. The variant identity comes from the violet
      // provenance bar + VAR chip + "▾ N options" pill, not the bg.
      className="relative flex items-stretch w-full h-full select-none group/vh text-xs
                 bg-surface-secondary/35 dark:bg-surface-secondary/25
                 border-b border-border-light/50
                 shadow-[inset_0_2px_3px_-1px_rgba(0,0,0,0.05)] dark:shadow-[inset_0_2px_3px_-1px_rgba(0,0,0,0.30)]
                 transition-colors"
      style={{ paddingLeft: `${leftPad}px`, paddingRight: '4px' }}
      data-testid={`variant-header-row-${positionId}`}
    >
      {/* Provenance bar — same width as the resource provenance bar so the
          variant row visually slots into the resource list, just with a
          violet→fuchsia gradient announcing "this is the variant pick". */}
      <span
        aria-hidden="true"
        className="absolute left-0 top-0 bottom-0 w-1 bg-gradient-to-b from-violet-500 to-fuchsia-600"
      />

      {/* Column-driven slot rendering — mirrors EditableResourceRow so
          the variant header lines up with the position row regardless of
          which custom regional-preset columns the user has added. */}
      {slots.map((slot) => {
        if (LEFT_PAD_COL_IDS.has(slot.colId)) return null;
        switch (slot.colId) {
          case 'ordinal':
            return renderOrdinalSlot(slot.width);
          case '_bim_link':
            return renderBimLinkSlot(slot.width);
          case 'description':
            return renderDescriptionSlot(slot.width);
          case 'unit':
            return renderUnitSlot(slot.width);
          case 'quantity':
            return renderQuantitySlot(slot.width);
          case 'unit_rate':
            return renderUnitRateSlot(slot.width);
          case 'total':
            return renderTotalSlot(slot.width);
          case '_actions':
            return renderActionsSlot(slot.width);
          default:
            // Variant headers don't carry per-resource metadata (they're
            // a synthetic projection of the parent position), so custom
            // columns render an empty placeholder of the right width.
            // Visual continuity with position rows is preserved without
            // duplicating the parent-position custom-field value here.
            return (
              <span
                key={slot.colId}
                className="shrink-0 self-center"
                style={{ width: `${slot.width}px` }}
                aria-hidden="true"
              />
            );
        }
      })}
    </div>
  );
}

/* ── Resource Full-Width Renderer ──────────────────────────────────── */

/** ``inert`` as React 18 passes it through: a string, not a boolean. */
const INERT = { inert: '' } as Record<string, string>;

export function ResourceFullWidthRenderer(params: ICellRendererParams) {
  const { data, context, api } = params;
  const ctx = context as FullGridContext | undefined;

  // Read the live AG Grid column list (id + actual width) and recompute
  // ``leftPad`` from it. The hook subscribes to columnResized /
  // columnVisible / columnMoved / displayedColumnsChanged so the resource
  // row stays aligned with the position rows under any column gesture.
  // ``leftPad`` is the visible left-indent in front of the resource's
  // catalogue-code chip; it absorbs the width of the three pre-ordinal
  // columns (_drag + _checkbox + _expand) plus a 56px nudge that pushes
  // the resource panel visually subordinate to its parent position.
  const slots = useDisplayedColumnSlots(api ?? null);
  const leftPad = computeLeftPad(slots);

  if (!ctx) return null;

  // Inline AI copilot panel — the host renders the component (via context) so
  // this file stays decoupled from it. Fills the fixed-height full-width row.
  if (data?._isCopilot) {
    const pid = data._copilotPositionId as string;
    return <div className="h-full w-full">{ctx.renderInlineCopilot?.(pid) ?? null}</div>;
  }

  // Section row — delegate to SectionFullWidthRenderer
  if (data?._isSection) {
    return <SectionFullWidthRenderer {...params} />;
  }

  // Resource sub-row
  if (data?._isResource) {
    const row = <EditableResourceRow data={data} ctx={ctx} slots={slots} leftPad={leftPad} />;
    return ctx.readOnly ? <div className="h-full w-full" {...INERT}>{row}</div> : row;
  }

  // Synthetic "abstract variant" header — surfaces the position-level
  // CWICR variant catalog as a visible row inside the resource panel.
  // V badge prominent + click anywhere reopens the position-level picker.
  if (data?._isVariantHeader) {
    const row = <VariantHeaderResourceRow data={data} ctx={ctx} slots={slots} leftPad={leftPad} />;
    return ctx.readOnly ? <div className="h-full w-full" {...INERT}>{row}</div> : row;
  }

  // "Add resource" row — column-driven layout so the action buttons sit
  // in the description slot, the position resource-total surfaces in the
  // total slot, and any custom regional-preset columns get empty
  // width-matched placeholders that preserve grid alignment.
  if (data?._isAddResource) {
    // Adding a resource is a write, and a locked bill takes none.
    if (ctx.readOnly) return <div className="h-full w-full" aria-hidden="true" />;
    const footerPosId = data._parentPositionId as string;
    const basis = (data._resourceBasis as ResourceQuantityBasis | undefined) ?? 'per_unit';
    const positionQty = Number(data._positionQuantity) || 0;
    const positionUnit = (data._positionUnit as string | undefined) || ctx.t('boq.position_unit_fallback', { defaultValue: 'unit' });
    const positionQtyText = positionQty.toLocaleString(ctx.locale ?? getNumberLocale());

    // One money figure in a footer slot. Issue #88: follow the display
    // currency like the rest of the BOQ; the stored values are base.
    const renderMoneySlot = (key: string, width: number, baseValue: unknown, title: string) => {
      if (typeof baseValue !== 'number' || baseValue <= 0) {
        return <span key={key} className="shrink-0 self-center" style={{ width: `${width}px` }} aria-hidden="true" />;
      }
      const dc = ctx.displayCurrency;
      const shown = dc && dc.rate > 0 ? baseValue / dc.rate : baseValue;
      const code = dc && dc.rate > 0 ? dc.code : (ctx.currencyCode ?? 'EUR');
      return (
        <span
          key={key}
          className="shrink-0 self-center text-right tabular-nums text-2xs font-medium text-content-tertiary pr-2 pl-2"
          style={{ width: `${width}px` }}
          title={title}
        >
          {fmtWithCurrency(shown, ctx.locale ?? getNumberLocale(), code)}
        </span>
      );
    };
    // Issue #555: the footer used to show the per-unit sum alone, in the
    // Total column, where it read as the position's resource total. Now the
    // per-unit sum sits under Unit Rate and the whole-position sum under Total.
    const renderUnitRateSlot = (width: number) =>
      renderMoneySlot(
        'unit_rate',
        width,
        data._positionResourceUnitRate,
        ctx.t('boq.resources_unit_rate_hint', {
          defaultValue: 'Resources per 1 {{unit}}: this is the unit rate of the position',
          unit: positionUnit,
        }),
      );
    const renderTotalSlot = (width: number) =>
      renderMoneySlot(
        'total',
        width,
        data._positionResourceTotal,
        ctx.t('boq.resources_total_for_position_hint', {
          defaultValue: 'Resources for the whole position ({{quantity}} {{unit}}): this is the position total',
          quantity: positionQtyText,
          unit: positionUnit,
        }),
      );

    // How the resource quantities above were entered, and the switch.
    const renderBasisSlot = (width: number) => {
      const next: ResourceQuantityBasis = basis === 'per_unit' ? 'per_position' : 'per_unit';
      const blocked = next === 'per_position' && !(positionQty > 0);
      const label = basis === 'per_unit'
        ? ctx.t('boq.resource_basis_per_unit', { defaultValue: 'Qty per 1 {{unit}}', unit: positionUnit })
        : ctx.t('boq.resource_basis_per_position', {
            defaultValue: 'Qty for {{quantity}} {{unit}}',
            quantity: positionQtyText,
            unit: positionUnit,
          });
      const hint = blocked
        ? ctx.t('boq.resource_basis_needs_quantity', {
            defaultValue: 'Enter the position quantity first: resources for the whole position are divided by it.',
          })
        : basis === 'per_unit'
          ? ctx.t('boq.resource_basis_per_unit_hint', {
              defaultValue:
                'Resource quantities are per 1 {{unit}} of this position: unit rate = sum of resources, total = quantity x unit rate. Click to enter them for the whole position instead.',
              unit: positionUnit,
            })
          : ctx.t('boq.resource_basis_per_position_hint', {
              defaultValue:
                'Resource quantities are for the whole position ({{quantity}} {{unit}}): unit rate = resources total / quantity. Click to enter them per 1 {{unit}} instead.',
              quantity: positionQtyText,
              unit: positionUnit,
            });
      return (
        <span
          key="quantity"
          className="shrink-0 self-center flex justify-end pr-1 min-w-0"
          style={{ width: `${width}px` }}
        >
          <button
            type="button"
            disabled={blocked || !ctx.onSetResourceBasis}
            onClick={(e) => {
              e.stopPropagation();
              ctx.onSetResourceBasis?.(footerPosId, next);
            }}
            title={hint}
            aria-label={hint}
            data-testid={`resource-basis-toggle-${footerPosId}`}
            data-basis={basis}
            className="inline-flex items-center gap-1 h-5 px-1.5 rounded text-[10px] font-medium min-w-0
                       text-content-tertiary hover:text-oe-blue-text hover:bg-oe-blue-subtle transition-all
                       disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-transparent"
          >
            <ArrowLeftRight size={10} className="shrink-0" />
            <span className="truncate">{label}</span>
          </button>
        </span>
      );
    };

    const renderDescriptionSlot = (width: number) => (
      <span
        key="description"
        className="shrink-0 self-center inline-flex items-center gap-2 pl-1"
        style={{ width: `${width}px` }}
      >
        <button
          onClick={(e) => {
            e.stopPropagation();
            ctx.onAddManualResource?.(data._parentPositionId);
          }}
          className="flex items-center gap-1.5 h-5 px-2 rounded text-[10px] font-medium
                     text-content-tertiary hover:text-oe-blue-text hover:bg-oe-blue-subtle transition-all"
        >
          <Plus size={10} />
          {ctx.t('boq.add_resource_manual', { defaultValue: 'Add Resource' })}
        </button>
        <button
          onClick={(e) => {
            e.stopPropagation();
            ctx.onOpenCostDbForPosition?.(data._parentPositionId);
          }}
          className="flex items-center gap-1.5 h-5 px-2 rounded text-[10px] font-medium
                     text-content-tertiary hover:text-semantic-success hover:bg-semantic-success-bg transition-all"
        >
          <Plus size={10} />
          {ctx.t('boq.add_from_database', { defaultValue: 'From Database' })}
        </button>
        <button
          onClick={(e) => {
            e.stopPropagation();
            ctx.onOpenCatalogForPosition?.(data._parentPositionId);
          }}
          className="flex items-center gap-1.5 h-5 px-2 rounded text-[10px] font-medium
                     text-content-tertiary hover:text-teal-600 hover:bg-teal-50 dark:hover:bg-teal-900/20 transition-all"
        >
          <Boxes size={10} />
          {ctx.t('boq.add_from_catalog_short', { defaultValue: 'From Catalog' })}
        </button>
      </span>
    );

    return (
      <div
        className="flex items-center w-full h-full select-none
                    bg-surface-secondary/20 border-b border-border-light/30"
        style={{ paddingLeft: `${leftPad}px`, paddingRight: '4px' }}
        onContextMenu={(e) => {
          e.preventDefault();
          e.stopPropagation();
          ctx.onShowContextMenu?.(e, 'addResource', data);
        }}
      >
        {slots.map((slot) => {
          if (LEFT_PAD_COL_IDS.has(slot.colId)) return null;
          if (slot.colId === 'description') return renderDescriptionSlot(slot.width);
          if (slot.colId === 'quantity') return renderBasisSlot(slot.width);
          if (slot.colId === 'unit_rate') return renderUnitRateSlot(slot.width);
          if (slot.colId === 'total') return renderTotalSlot(slot.width);
          // All other columns (ordinal, _bim_link, unit, _bim_qty,
          // quantity, unit_rate, classification, _actions, custom_*)
          // render an empty placeholder so the description and total
          // slots line up with the position-row columns above.
          return (
            <span
              key={slot.colId}
              className="shrink-0 self-center"
              style={{ width: `${slot.width}px` }}
              aria-hidden="true"
            />
          );
        })}
      </div>
    );
  }

  // Fallback: delegate to section renderer
  return <SectionFullWidthRenderer {...params} />;
}

/* ── Quantity Cell — clean number, BIM-sourced shown with subtle bg ─ */

export function QuantityCellRenderer(params: ICellRendererParams) {
  const { data, value, context } = params;
  const { t } = useTranslation();
  if (!data || data._isSection || data._isFooter) {
    // Footer rows (Direct Cost / Net Total / VAT / Gross Total) must not
    // display a numeric Qty — totals don't have a meaningful quantity (Bug 15).
    if (data?._isFooter) return <span />;
    return <span className="text-right text-xs tabular-nums">{value != null ? value : ''}</span>;
  }

  const ctx = context as FullGridContext | undefined;
  // Three fixed decimals, whole counts without; see quantityFractionDigits.
  let formatted = '';
  if (value != null) {
    const rawNum = typeof value === 'number' ? value : parseFloat(String(value));
    // Issue #285: DISPLAY the quantity in the user's measurement system.
    // Storage is metric-canonical; only the rendered number is converted
    // (identity for metric / unmapped units). The matching reciprocal
    // rate is rendered by ``UnitRateCellRenderer`` so the line reconciles.
    const unit = (data.unit as string | undefined) ?? '';
    const num = !isNaN(rawNum) && ctx?.displayQuantity
      ? ctx.displayQuantity.convert(rawNum, unit).value
      : rawNum;
    if (!isNaN(num)) {
      const { min: minFrac, max: maxFrac } = quantityFractionDigits(num, unit);
      // Shared instance: this runs for every visible quantity cell on every
      // refresh, and building a formatter costs far more than using one.
      const f = reuseNumberFormat(`cell.quantity|${ctx?.locale ?? getNumberLocale()}|${minFrac}|${maxFrac}`, () => new Intl.NumberFormat(ctx?.locale ?? getNumberLocale(), {
        minimumFractionDigits: minFrac,
        maximumFractionDigits: maxFrac,
      }));
      formatted = f.format(num);
    }
  }

  const meta = (data.metadata ?? {}) as Record<string, unknown>;
  const hasPdfSource = !!meta.pdf_measurement_source;
  const hasDwgSource = !!meta.dwg_annotation_source;
  // Quantity taken from linked model elements: provenance from the last link sync.
  const linkRec = hasPdfSource || hasDwgSource ? null : readBimLinkRecord(meta);
  const linkState = bimLinkState(linkRec);
  const hasBimSource = !!meta.bim_qty_source || linkState !== null;
  const formulaSource = typeof meta.formula === 'string' ? meta.formula : null;

  let colorClass = '';
  let titleText: string | undefined;
  if (hasPdfSource) {
    colorClass = 'font-semibold text-semantic-error';
    titleText = String(meta.pdf_measurement_source);
  } else if (hasDwgSource) {
    colorClass = 'font-semibold text-semantic-warning';
    titleText = String(meta.dwg_annotation_source);
  } else if (hasBimSource) {
    colorClass = linkState === 'manual_kept' || linkState === 'no_quantity'
      ? 'font-semibold text-semantic-warning'
      : 'font-semibold text-semantic-success';
    titleText = [meta.bim_qty_source ? String(meta.bim_qty_source) : '', linkRec ? bimLinkTooltip(linkRec, t) : '']
      .filter(Boolean)
      .join('\n');
  } else if (formulaSource) {
    // Issue #90: cells with a stored formula get a violet accent + the
    // formula string in the title so a user knows the qty is computed.
    colorClass = 'font-semibold text-violet-700 dark:text-violet-300';
    titleText = `Formula: ${formulaSource}`;
  }

  // When a formula is the source of the value, give the cell a clear,
  // unmissable visual treatment: a violet ƒx pill on the left, the resolved
  // number on the right, and the original formula string surfaced in the
  // browser tooltip. Click → re-enter edit mode and the FormulaCellEditor
  // pre-fills with the source formula (not the resolved number).
  if (formulaSource && !hasBimSource && !hasPdfSource && !hasDwgSource) {
    return (
      <span
        className="relative flex items-center justify-end gap-1 w-full h-full text-xs tabular-nums leading-[32px]"
        title={`ƒx ${formulaSource}  =  ${formatted}\n\nClick to edit the formula.`}
      >
        <span
          aria-hidden="true"
          className="inline-flex items-center px-1 h-[16px] rounded text-2xs font-semibold leading-none tracking-tight bg-violet-100 text-violet-700 dark:bg-violet-900/40 dark:text-violet-300 border border-violet-300/60 dark:border-violet-700/50"
        >
          ƒx
        </span>
        <span className="font-semibold text-violet-700 dark:text-violet-300">{formatted}</span>
      </span>
    );
  }

  // Source badge: BIM → Cuboid, PDF → Ruler, DWG → PencilRuler. Same icons used
  // by the link-buttons next to the description column so provenance is
  // visually consistent across the grid.
  if (hasBimSource || hasPdfSource || hasDwgSource) {
    const Icon = hasBimSource ? Cuboid : hasPdfSource ? Ruler : PencilRuler;
    return (
      <span
        className={`flex items-center justify-end gap-1 w-full h-full text-xs tabular-nums leading-[32px] ${colorClass}`}
        title={titleText}
      >
        {linkState === 'manual_kept' && !ctx?.readOnly && data.id && (
          <RestoreModelQuantityButton
            positionId={String(data.id)}
            boqId={(data.boq_id as string | undefined) ?? null}
            manualQuantity={formatted}
            modelQuantity={linkRec?.model_quantity}
            unit={(data.unit as string | undefined) ?? ''}
          />
        )}
        <Icon className="w-3 h-3 opacity-80" aria-hidden="true" />
        <span>{formatted}</span>
      </span>
    );
  }

  return (
    <span
      className={`block text-right text-xs tabular-nums w-full h-full leading-[32px] ${colorClass}`}
      title={titleText}
    >
      {formatted}
    </span>
  );
}

/* ── Unit Rate Cell + inline CWICR Variant Picker ──────────────────── */

/**
 * `UnitRateCellRenderer` — shows the position's `unit_rate` and, when the
 * position carries CWICR abstract-resource variants, surfaces a small
 * "▾ N options" pill that opens the inline `VariantPicker` for live
 * variant switching.
 *
 * Persistence: the picker resolves to a `CostVariant`, the renderer wraps
 * the parent's `onUpdatePosition` callback to PATCH `metadata.variant`
 * + `unit_rate`.  The backend re-stamps `variant_snapshot` (frozen rate
 * + currency + UTC timestamp) so the choice survives a cost-DB re-import.
 *
 * Visibility rules:
 *   • Positions without `metadata.cost_item_variants` (or with <2) fall
 *     through to the default tabular-nums numeric cell — no extra UI.
 *   • Resource-driven positions (where `metadata.resources` derives the
 *     rate) suppress the pill — picking a variant on a position whose
 *     rate is computed from resources would silently get overwritten on
 *     the next resource edit.
 *
 * Why a renderer (not a popup off the column header):
 *   • AG Grid mounts/unmounts row renderers on virtualisation, so the
 *     picker state must live OUTSIDE the renderer.  We portal the picker
 *     to `document.body` from inside the renderer hook — same pattern as
 *     `BIMQuantityPicker` / `PdfDwgSourcePopover`.
 */
export function UnitRateCellRenderer(params: ICellRendererParams) {
  const { data, value, context } = params;
  const ctx = context as FullGridContext | undefined;
  const t = ctx?.t ?? ((key: string, opts?: Record<string, string | number>) =>
    (opts?.defaultValue as string) ?? key);

  // Footer / section / resource sub-row / add-resource row → default cell.
  if (!data || data._isSection || data._isFooter || data._isResource || data._isAddResource) {
    return <span className="text-right text-xs tabular-nums">{value ?? ''}</span>;
  }

  const meta = (data.metadata ?? {}) as Record<string, unknown>;
  const variants = meta.cost_item_variants as CostVariant[] | undefined;
  const stats = meta.cost_item_variant_stats as VariantStats | undefined;
  const variant = (meta as { variant?: { label: string; price: number; index: number } }).variant;
  const variantDefault = meta.variant_default as 'mean' | 'median' | undefined;
  const baseCurrency = ctx?.currencyCode || 'USD';
  const currency = (meta.currency as string | undefined) || baseCurrency;
  // A position whose own `metadata.currency` differs from the project base
  // currency must SHOW that currency on the line — otherwise a USD position
  // in a EUR смета reads as a bare number identical to its EUR neighbours.
  // `currencyFormatter` used to do this on the unit_rate column before the
  // renderer replaced it (see the breadcrumb in columnDefs.ts); restore it
  // here as a compact badge so multi-currency BOQs are legible again.
  const isForeignCurrency =
    !!currency &&
    !!baseCurrency &&
    currency.trim().toUpperCase() !== baseCurrency.trim().toUpperCase();
  const unit = data.unit as string | undefined;
  const resources = meta.resources;
  // Resource-DRIVEN means the rate is computed from a contributing resource
  // (non-zero quantity). A line with only blank / zero-quantity resource rows
  // keeps a manually typed rate, so it is NOT resource-driven here — matches
  // the editable predicate + backend derive decision (no variant pill
  // suppression, no greyed rate for such a line).
  const isResourceDriven = hasContributingResources(resources);

  const numericVal = typeof value === 'number' ? value : parseFloat(String(value ?? 0));
  // Issue #285: when the paired quantity is shown converted (e.g. m -> ft)
  // the per-unit rate MUST be re-expressed reciprocally (50/m -> 15.24/ft)
  // so displayed_qty * displayed_rate still equals the (invariant) stored
  // total. ``convertRate`` is identity for metric / unmapped units. Storage
  // stays metric; the value-parser in columnDefs reverses an edit.
  const displayRate = !isNaN(numericVal) && ctx?.displayQuantity
    ? ctx.displayQuantity.convertRate(numericVal, unit ?? '')
    : numericVal;
  const formatted = (() => {
    try {
      // Same source as the total column beside it. Reading the snapshot here
      // instead would agree with it today and drift the moment the grid changes
      // how it supplies the locale, which is the shape of the defect this cell
      // was part of: the rate asked the UI language while the total asked the
      // project, and one table printed two. Shared instance, see money.ts.
      return reuseNumberFormat(`cell.fixed2|${ctx?.locale ?? getNumberLocale()}`, () => new Intl.NumberFormat(ctx?.locale ?? getNumberLocale(), {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })).format(isNaN(displayRate) ? 0 : displayRate);
    } catch {
      return String(value ?? '');
    }
  })();

  const hasVariants = Array.isArray(variants) && variants.length >= 2 && stats != null;

  // Picker state — owned per renderer instance.  AG Grid re-mounts the
  // renderer when the row scrolls out / back, so an open picker on a
  // virtualised row will close cleanly when the row leaves the viewport.
  const [pickerOpen, setPickerOpen] = useState(false);
  const anchorRef = useRef<HTMLButtonElement>(null);

  const closePicker = useCallback(() => setPickerOpen(false), []);

  const handlePick = useCallback(
    (chosen: CostVariant) => {
      setPickerOpen(false);
      if (!ctx?.onUpdatePosition || !data?.id) return;
      const newMeta = { ...meta };
      // Drop the auto-default marker — user made an explicit pick.
      if ('variant_default' in newMeta) delete newMeta.variant_default;
      newMeta.variant = {
        label: chosen.label,
        price: chosen.price,
        index: chosen.index,
      };
      ctx.onUpdatePosition(
        data.id as string,
        {
          unit_rate: chosen.price,
          metadata: newMeta,
        },
        {
          unit_rate: numericVal,
          metadata: meta,
        },
      );
    },
    [ctx, data, meta, numericVal],
  );

  const handleUseDefault = useCallback(
    (strategy: 'mean' | 'median') => {
      setPickerOpen(false);
      if (!ctx?.onUpdatePosition || !data?.id || !stats) return;
      const newRate =
        strategy === 'mean' && stats.mean > 0
          ? stats.mean
          : stats.median > 0
            ? stats.median
            : numericVal;
      const newMeta = { ...meta };
      if ('variant' in newMeta) delete newMeta.variant;
      newMeta.variant_default = strategy;
      ctx.onUpdatePosition(
        data.id as string,
        {
          unit_rate: newRate,
          metadata: newMeta,
        },
        {
          unit_rate: numericVal,
          metadata: meta,
        },
      );
    },
    [ctx, data, meta, numericVal, stats],
  );

  // An imported deduction line has no price on purpose: the bill's deductions
  // markup line takes its amount off. Show its own signed rate with a badge so
  // the zero does not read as a missing price.
  if (meta.deduction === true) {
    const money = (raw: unknown) => {
      const n = parseFloat(String(raw ?? ''));
      if (isNaN(n)) return '';
      return reuseNumberFormat(`cell.fixed2|${ctx?.locale ?? getNumberLocale()}`, () => new Intl.NumberFormat(ctx?.locale ?? getNumberLocale(), {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })).format(n);
    };
    return (
      <span
        className="flex items-center justify-end gap-1 w-full h-full text-xs tabular-nums leading-[32px] text-content-tertiary"
        title={t('boq.deduction_rate_tooltip', {
          defaultValue:
            'A deduction of {{amount}}. The line adds nothing itself: its amount is taken off by the deductions line among the bill markups.',
          amount: money(meta.deduction_amount),
        })}
        data-testid={`boq-deduction-rate-${data.id}`}
      >
        <span
          className="shrink-0 inline-flex items-center h-4 px-1 rounded text-[9px] font-semibold
                     bg-semantic-error-bg text-semantic-error"
        >
          {t('boq.deduction_badge', { defaultValue: 'Deduction' })}
        </span>
        <span>{money(meta.deduction_unit_rate)}</span>
      </span>
    );
  }

  // No variant cache → render the formatted number, prefixed with a
  // compact currency badge when the position is priced in a non-base
  // currency. Cell is still editable (click → AG Grid mounts the number
  // editor; the badge is non-interactive and does not block the click).
  if (!hasVariants) {
    const colorClass = isResourceDriven ? 'text-content-tertiary' : '';
    if (isForeignCurrency) {
      return (
        <span
          className={`flex items-center justify-end gap-1 w-full h-full text-xs tabular-nums leading-[32px] ${colorClass}`}
          title={t('boq.position_currency_tooltip', {
            defaultValue:
              'This position is priced in {{code}} ({{symbol}}), not the project currency {{base}}. Totals are converted to {{base}} using the project FX rate.',
            code: currency,
            symbol: CURRENCY_SYMBOL[currency] ?? currency,
            base: baseCurrency,
          })}
        >
          <span
            className="shrink-0 inline-flex items-center gap-0.5 h-4 px-1 rounded text-[9px] font-bold
                       bg-semantic-warning-bg text-semantic-warning
                       font-mono uppercase tracking-wide"
            data-testid={`boq-position-currency-${data.id}`}
          >
            {CURRENCY_SYMBOL[currency] ?? ''}{currency}
          </span>
          <span>{formatted}</span>
        </span>
      );
    }
    return (
      <span className={`block text-right text-xs tabular-nums w-full h-full leading-[32px] ${colorClass}`}>
        {formatted}
      </span>
    );
  }

  // Variant cache present — render number + pill.  When resource-driven,
  // suppress the pill (rate is computed from resources, not a variant).
  const optsCount = stats!.count;
  const minMax = `${fmtFixed(stats!.min, 2)} – ${fmtFixed(stats!.max, 2)} ${currency}`;
  const tooltip = variant
    ? t('boq.unit_rate_variant_pill_tooltip_picked', {
        defaultValue:
          'Currently: {{label}}. Click to switch to a different variant.',
        label: variant.label,
      })
    : variantDefault
      ? t('boq.unit_rate_variant_pill_tooltip_default', {
          defaultValue:
            'Auto-applied with {{strategy}} rate ({{count}} options, {{range}}). Click to refine.',
          strategy:
            variantDefault === 'mean'
              ? t('costs.variant_mean_word', { defaultValue: 'average' })
              : t('costs.variant_median_word', { defaultValue: 'median' }),
          count: optsCount,
          range: minMax,
        })
      : t('boq.unit_rate_variant_pill_tooltip_unset', {
          defaultValue:
            '{{count}} priced variants available ({{range}}). Click to pick one.',
          count: optsCount,
          range: minMax,
        });

  return (
    <span className="flex items-center justify-end gap-1.5 w-full h-full text-xs tabular-nums leading-[32px]">
      {/* Pill renders LEFT of the number so the formatted value sits flush
          with the cell's right edge (= cell.right - 8px from !pr-2). This
          matches the resource sub-row layout (combobox/pill on the left,
          number on the right) \u2014 both grids now line up on the same
          vertical baseline per column. */}
      {!isResourceDriven && (
        <button
          ref={anchorRef}
          type="button"
          // A locked bill keeps the pill as a label: picking a variant rewrites the rate.
          disabled={Boolean(ctx?.readOnly)}
          onClick={(e) => {
            e.stopPropagation();
            if (ctx?.readOnly) return;
            setPickerOpen((open) => !open);
          }}
          onMouseDown={(e) => e.stopPropagation()}
          className={`shrink-0 inline-flex items-center gap-0.5 h-5 px-1.5 rounded text-2xs font-semibold
                      transition-colors cursor-pointer disabled:cursor-default ${
                        variant
                          ? 'bg-oe-blue/15 text-oe-blue hover:bg-oe-blue/25'
                          : 'bg-semantic-warning-bg text-semantic-warning hover:bg-semantic-warning-bg'
                      }`}
          title={tooltip}
          aria-label={tooltip}
          aria-haspopup="dialog"
          aria-expanded={pickerOpen}
          data-testid={`boq-variant-pill-${data.id}`}
        >
          {t('boq.unit_rate_variant_pill', {
            defaultValue: '\u25BE {{count}} options',
            count: optsCount,
          })}
        </button>
      )}
      {isForeignCurrency && (
        <span
          className="shrink-0 inline-flex items-center gap-0.5 h-4 px-1 rounded text-[9px] font-bold
                     bg-semantic-warning-bg text-semantic-warning
                     font-mono uppercase tracking-wide"
          title={t('boq.position_currency_tooltip', {
            defaultValue:
              'This position is priced in {{code}} ({{symbol}}), not the project currency {{base}}. Totals are converted to {{base}} using the project FX rate.',
            code: currency,
            symbol: CURRENCY_SYMBOL[currency] ?? currency,
            base: baseCurrency,
          })}
          data-testid={`boq-position-currency-${data.id}`}
        >
          {CURRENCY_SYMBOL[currency] ?? ''}{currency}
        </span>
      )}
      <span className={isResourceDriven ? 'text-content-tertiary' : ''}>{formatted}</span>
      {pickerOpen && hasVariants && !ctx?.readOnly && (
        <VariantPicker
          variants={variants!}
          stats={stats!}
          defaultStrategy="mean"
          defaultIndex={variant?.index}
          anchorEl={anchorRef.current}
          unitLabel={unit || ''}
          currency={currency}
          onApply={handlePick}
          onUseDefault={handleUseDefault}
          onClose={closePicker}
        />
      )}
    </span>
  );
}

/* ── Unit Cell — shows unit + BIM param name if sourced from model ── */

export function UnitCellRenderer(params: ICellRendererParams) {
  const { data, value, context } = params;
  const { i18n } = useTranslation();
  // Bug 9: render the raw unit code (e.g. "m2") with NO casing transform — must match
  // the agSelectCellEditor dropdown which lists lowercase values.
  if (!data || data._isSection || data._isFooter) {
    return <span className="text-center text-xs font-mono">{value ?? ''}</span>;
  }

  const ctx = context as FullGridContext | undefined;
  // Issue #285: DISPLAY the unit in the user's measurement system
  // (m2 -> sq ft) while STORAGE stays canonical metric - the unit cell
  // editor / valueSetter keep writing the metric token, never 'ft'.
  // ``unitFor`` is identity for metric and for any unit with no imperial
  // mapping (pcs, %, hr ...), so a plain code passes straight through.
  // On top of the system seam, apply the locale trade spelling (de:
  // "lsum" -> "psch") — display-only, storage keeps the canonical token.
  const rawUnit = value == null ? '' : String(value);
  const systemUnit = ctx?.displayQuantity ? ctx.displayQuantity.unitFor(rawUnit) : rawUnit;
  const displayUnit = localizedUnitCode(systemUnit, i18n.language);

  const meta = (data.metadata ?? {}) as Record<string, unknown>;
  const bimSource = meta.bim_qty_source as string | undefined;
  const pdfSource = meta.pdf_measurement_source as string | undefined;
  const dwgSource = meta.dwg_annotation_source as string | undefined;

  // No source indicator needed
  if (!bimSource && !pdfSource && !dwgSource) {
    return <span className="text-center text-xs font-mono w-full block">{displayUnit}</span>;
  }

  if (pdfSource) {
    // Extract short label: "Takeoff: Area on Page 3" -> "Page 3"
    const parts = pdfSource.split(' on ');
    const shortLabel = (parts[parts.length - 1] ?? pdfSource).trim();
    return (
      <div className="flex flex-col items-center justify-center h-full w-full gap-0">
        <span className="text-xs font-mono leading-tight">{displayUnit}</span>
        <span
          className="text-[7px] leading-none font-medium text-semantic-error truncate max-w-full"
          title={pdfSource}
        >
          {shortLabel}
        </span>
      </div>
    );
  }

  if (dwgSource) {
    // Extract short label: "DWG: Area annotation" -> "annotation" (last token).
    const parts = dwgSource.split(/[:/]/);
    const shortLabel = (parts[parts.length - 1] ?? dwgSource).trim();
    return (
      <div className="flex flex-col items-center justify-center h-full w-full gap-0">
        <span className="text-xs font-mono leading-tight">{displayUnit}</span>
        <span
          className="text-[7px] leading-none font-medium text-semantic-warning truncate max-w-full"
          title={dwgSource}
        >
          {shortLabel}
        </span>
      </div>
    );
  }

  // BIM source (existing behavior)
  // Extract short param name: "BIM: Wall / Area" -> "Area"
  const parts = (bimSource ?? '').split('/');
  const paramName = (parts[parts.length - 1] ?? bimSource ?? '').trim();

  return (
    <div className="flex flex-col items-center justify-center h-full w-full gap-0">
      <span className="text-xs font-mono leading-tight">{displayUnit}</span>
      <span
        className="text-[7px] leading-none font-medium text-semantic-success truncate max-w-full"
        title={bimSource}
      >
        {paramName}
      </span>
    </div>
  );
}

/**
 * BIM Quantity Picker cell renderer — placed in a narrow column before Qty.
 * Shows a ruler icon when the position is linked to BIM elements.
 * Clicking opens a portal popover with available BIM quantities.
 */
export function BimQtyPickerCellRenderer(params: ICellRendererParams) {
  const { data, context } = params;
  const ctx = context as FullGridContext | undefined;
  const t = ctx?.t ?? ((key: string, opts?: Record<string, string>) => (opts?.defaultValue as string) ?? key);

  if (!data || data._isFooter || data._isResource || data._isAddResource || data._isSection) {
    return null;
  }

  const cadElementIds: string[] = Array.isArray(data.cad_element_ids)
    ? data.cad_element_ids.filter((x: unknown): x is string => typeof x === 'string' && (x as string).length > 0)
    : [];
  // Issue #347: prefer the row's own owning model over the project-level one so
  // a multi-model project picks quantities from the right model per row.
  const bimModelId = resolveRowModelId(data.cad_model_id as string | null | undefined, ctx?.bimModelId);
  const hasBimLink = cadElementIds.length > 0 && !!bimModelId;

  const [showPicker, setShowPicker] = useState(false);
  const btnRef = useRef<HTMLButtonElement>(null);
  const [anchorRect, setAnchorRect] = useState<DOMRect | null>(null);
  // Issue #592: the formula panel over the elements of the section above.
  const [inheritAnchor, setInheritAnchor] = useState<DOMRect | null>(null);

  const handleOpen = useCallback(() => {
    if (btnRef.current) {
      setAnchorRect(btnRef.current.getBoundingClientRect());
    }
    setShowPicker(true);
  }, []);

  // A locked bill takes no writes: no picker and no linking.
  if (ctx?.readOnly) return null;

  const ancestor = ctx?.positions ? findBimAncestor(ctx.positions, data.id as string) : null;
  const ancestorModelId = ancestor
    ? resolveRowModelId(ancestor.cad_model_id as string | null | undefined, ctx?.bimModelId)
    : null;
  const ownLinks = ctx?.quantityLinksByPosition?.get(data.id as string) ?? [];
  const inheritLink = ownLinks.find((l) => l.element_source === 'inherit') ?? null;
  const lineWarning = ctx?.quantityLinkWarnings?.lines.get(data.id as string) ?? null;
  const sectionForPanel =
    ancestor && ancestorModelId
      ? {
          id: ancestor.id,
          ordinal: ancestor.ordinal,
          description: ancestor.description,
          cad_element_ids: elementIdsOf(ancestor),
          cad_model_id: ancestorModelId,
        }
      : null;
  const inheritPopover = sectionForPanel && inheritAnchor && (
    <InheritQuantityPopover
      anchorRect={inheritAnchor}
      positionId={data.id}
      boqId={ctx?.boqId}
      section={sectionForPanel}
      currentQuantity={typeof data.quantity === 'number' ? data.quantity : 0}
      existing={inheritLink}
      replaceOwn={!inheritLink && (hasBimLink || cadElementIds.length > 0 || ownLinks.length > 0)}
      onClose={() => setInheritAnchor(null)}
    />
  );

  // Under a BIM-linked section, a line without elements of its own takes its
  // quantity from the section: one click opens the formula panel over them.
  if (sectionForPanel && (inheritLink || (!hasBimLink && cadElementIds.length === 0))) {
    const label = inheritLink
      ? t('boq.ouvrage_edit_inherit', {
          defaultValue: 'Quantity from the elements of {{section}}: edit the formula',
          section: sectionForPanel.ordinal || sectionForPanel.description || '',
        })
      : t('boq.ouvrage_take_from_section_of', {
          defaultValue: 'Take the quantity from the elements of {{section}}',
          section: sectionForPanel.ordinal || sectionForPanel.description || '',
        });
    const title = lineWarning ? `${label}. ${warningText(t, lineWarning)}` : label;
    return (
      <div className="relative flex items-center justify-center h-full w-full">
        <button
          type="button"
          onClick={(e) => setInheritAnchor(e.currentTarget.getBoundingClientRect())}
          data-testid="boq-take-from-section"
          className={`h-6 w-6 flex items-center justify-center rounded transition-colors cursor-pointer ${
            inheritLink
              ? 'text-semantic-success hover:bg-semantic-success-bg'
              : 'text-content-quaternary opacity-60 hover:opacity-100 hover:text-oe-blue hover:bg-oe-blue/10'
          }`}
          title={title}
          aria-label={title}
        >
          <Boxes size={14} />
        </button>
        {lineWarning && (
          <span className="pointer-events-none absolute right-0 top-0">
            <WarningTriangle title={warningText(t, lineWarning)} testId="boq-line-quantity-warning" />
          </span>
        )}
        {inheritPopover}
      </div>
    );
  }

  // No links yet: offer to pick elements in the project's model for this
  // position, the way in that used to exist only from the BIM side. Faint
  // at rest because it sits on every unlinked row.
  if (!hasBimLink) {
    const onLinkFromModel = ctx?.onLinkFromModel;
    if (!onLinkFromModel || !ctx?.bimModelId || cadElementIds.length > 0) return null;
    const label = t('boq.link_from_model', { defaultValue: 'Pick elements in the 3D model' });
    return (
      <div className="flex items-center justify-center h-full w-full">
        <button
          type="button"
          onClick={() => onLinkFromModel(data.id)}
          data-testid="boq-link-from-model"
          className="h-6 w-6 flex items-center justify-center rounded
                     text-content-quaternary opacity-60 hover:opacity-100 hover:text-oe-blue hover:bg-oe-blue/10
                     transition-colors cursor-pointer"
          title={label}
          aria-label={label}
        >
          <Cuboid size={14} />
        </button>
      </div>
    );
  }

  const ownUnderSectionTitle = sectionForPanel
    ? t('boq.ouvrage_own_under_section', {
        defaultValue: 'This line has model elements of its own, under a section that has elements too',
      })
    : null;
  return (
    <div className="relative flex items-center justify-center h-full w-full">
      <button
        ref={btnRef}
        onClick={handleOpen}
        className="h-6 w-6 flex items-center justify-center rounded
                   text-semantic-success hover:text-semantic-success hover:bg-semantic-success-bg
                   dark:hover:bg-emerald-950/30 transition-colors cursor-pointer"
        title={ownUnderSectionTitle
          ? `${t('boq.pick_qty_from_bim', { defaultValue: 'Pick quantity from BIM' })}. ${ownUnderSectionTitle}`
          : t('boq.pick_qty_from_bim', { defaultValue: 'Pick quantity from BIM' })}
        aria-label={t('boq.pick_qty_from_bim', { defaultValue: 'Pick quantity from BIM' })}
      >
        <Ruler size={14} />
      </button>
      {ownUnderSectionTitle && (
        <span
          className="pointer-events-none absolute right-0.5 top-1 h-1.5 w-1.5 rounded-full bg-oe-blue"
          data-testid="boq-own-under-section-dot"
        />
      )}
      {lineWarning && (
        <span className="pointer-events-none absolute right-0 bottom-0">
          <WarningTriangle title={warningText(t, lineWarning)} testId="boq-line-quantity-warning" />
        </span>
      )}
      {inheritPopover}
      {showPicker && bimModelId && anchorRect && (
        <BIMQuantityPicker
          positionId={data.id}
          cadElementIds={cadElementIds}
          bimModelId={bimModelId}
          currentQuantity={data.quantity ?? 0}
          currentUnit={data.unit ?? ''}
          anchorRect={anchorRect}
          displayQuantity={ctx?.displayQuantity}
          onSelectQuantity={(val, source) => {
            ctx?.onUpdatePosition?.(
              data.id,
              { quantity: val, metadata: { ...((data.metadata ?? {}) as Record<string, unknown>), bim_qty_source: source } },
              { quantity: data.quantity },
            );
            setShowPicker(false);
          }}
          onClose={() => setShowPicker(false)}
          extraAction={sectionForPanel ? {
            label: t('boq.ouvrage_take_elements_of', {
              defaultValue: 'Take the elements of {{section}} instead',
              section: sectionForPanel.ordinal || sectionForPanel.description || '',
            }),
            onClick: () => {
              setShowPicker(false);
              setInheritAnchor(anchorRect);
            },
          } : undefined}
        />
      )}
    </div>
  );
}
