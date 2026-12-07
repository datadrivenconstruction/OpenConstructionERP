// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * AddToBOQModal - link a BIM element (or a filtered subset) to a BOQ
 * position.  Two tabs:
 *
 *   1. "Link to existing position" - searchable list of BOQ positions
 *      from the active project.  Click a row to link the whole selection
 *      via `createLinksBulk` (one request).
 *   2. "Create new position" - a small form pre-filled from the selected
 *      element's quantities, classification and type.  Submitting
 *      creates a new position AND a link in one shot.
 *
 * Also supports "bulk mode" - when `elements.length > 1` the modal shows
 * the aggregated totals (sum of area_m2 / volume_m3 / length_m / count)
 * and on submit creates a single BOQ position + a link per element.
 */

import { useMemo, useState, useEffect, useRef, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient, useMutation } from '@tanstack/react-query';
import { X, Search, Plus, CheckCircle2, Loader2, Link2, Sparkles, AlertTriangle, Sigma, Maximize2, Minimize2 } from 'lucide-react';
import { apiGet, apiPost } from '@/shared/lib/api';
import { boqApi, type BOQ, type BOQWithPositions, type Position } from '@/features/boq/api';
import { createLinksBulk, fetchBIMElementsByIds, resolveElementUUID } from './api';
import type { BIMElementData } from '@/shared/ui/BIMViewer';
import { useToastStore } from '@/stores/useToastStore';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import {
  suggestQuantityFromBIM,
  formatSuggestionBadge,
  normalizeUnit,
  type QuantitySuggestion,
} from '@/features/boq/suggestQuantityFromBIM';
import { fmtFixed, fmtList } from '@/shared/lib/formatters';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { useDismiss } from '@/shared/hooks/useDismiss';
import { useIsRTL } from '@/shared/hooks/useIsRTL';
import { buildBoqOutline, filterBoqOutline, hasPickable } from './boqPickerOutline';
import {
  clampDialogSize,
  isMaximized,
  maximizedDialogSize,
  readDialogSize,
  resizeByDrag,
  resizeByKey,
  writeDialogSize,
  type DialogSize,
} from './dialogSize';

/** Backend response shape for POST /api/v1/costs/suggest-for-element/. */
interface CostSuggestion {
  cost_item_id: string;
  code: string;
  description: string;
  unit: string;
  unit_rate: number | string;
  classification: Record<string, string>;
  score: number;
  match_reasons: string[];
}

interface AddToBOQModalProps {
  projectId: string;
  /** Active BIM model - required so stubs (`_unmatched_N` ids) can be
   *  resolved to real BIMElement UUIDs via the ensure-element endpoint
   *  before the link is created. */
  modelId: string;
  /** Either a single element (click flow) or many (bulk filter flow). */
  elements: BIMElementData[];
  onClose: () => void;
  /** Called after a successful link (or bulk link) so the parent can
   *  refetch the element list and pick up the new boq_links. */
  onLinked?: () => void;
  /** BOQ to open on instead of the project's first one. Set when the user
   *  came from a BOQ position via "Link from model". */
  initialBoqId?: string | null;
  /** Position the user came from. The dialog opens on "Link to existing"
   *  (also for a bulk selection) and offers this position first. */
  targetPositionId?: string | null;
}

type Tab = 'existing' | 'new';

/** Pick the most appropriate quantity/unit pair for a set of elements.
 *  Thin wrapper over `suggestQuantityFromBIM` - used for the *initial*
 *  default before the user picks a unit.  Once the unit changes the
 *  modal re-runs the suggester directly. */
function pickInitialQuantity(elements: BIMElementData[]): {
  quantity: number;
  unit: string;
  suggestion: QuantitySuggestion;
} {
  // Empty unit → suggester falls back to volume → area → length → count
  // and picks an inferredUnit that we use as the form's initial unit.
  const s = suggestQuantityFromBIM(elements, '');
  return { quantity: s.value, unit: s.inferredUnit || 'pcs', suggestion: s };
}

/** Quantity kinds the user can pick for the new position, in the order shown. */
export const QUANTITY_KINDS = [
  { unit: 'pcs', key: 'bim.qty_kind_count', label: 'Count' },
  { unit: 'm', key: 'bim.qty_kind_length', label: 'Length' },
  { unit: 'm2', key: 'bim.qty_kind_area', label: 'Area' },
  { unit: 'm3', key: 'bim.qty_kind_volume', label: 'Volume' },
] as const;

/** The kinds the elements actually carry. Count is always available. */
export function availableQuantityKinds(elements: BIMElementData[]): (typeof QUANTITY_KINDS)[number][] {
  return QUANTITY_KINDS.filter(
    (k) => k.unit === 'pcs' || suggestQuantityFromBIM(elements, k.unit).contributingElements > 0,
  );
}

/** By-ids reads at most this many rows per call. */
const BY_IDS_CHUNK = 100;
/** Above this the quantities are not fetched; the list stays on count. */
const MAX_QUANTITY_FETCH = 3000;

/** The viewer's skeleton rows carry no quantities. Read the full rows in
 *  chunks so length / area / volume can be offered. */
async function fetchFullRows(modelId: string, elements: BIMElementData[]): Promise<BIMElementData[]> {
  const ids = elements.map((e) => e.id);
  const chunks: string[][] = [];
  for (let i = 0; i < ids.length; i += BY_IDS_CHUNK) chunks.push(ids.slice(i, i + BY_IDS_CHUNK));
  const rows: BIMElementData[] = [];
  for (let i = 0; i < chunks.length; i += 4) {
    const batch = await Promise.all(chunks.slice(i, i + 4).map((c) => fetchBIMElementsByIds(modelId, c)));
    for (const res of batch) rows.push(...((res.items ?? []) as BIMElementData[]));
  }
  const byId = new Map(rows.map((r) => [r.id, r]));
  return elements.map((e) => byId.get(e.id) ?? e);
}

/** Resolve stub ids to element UUIDs, then link them all in one request. */
async function linkElements(modelId: string, positionId: string, elements: BIMElementData[]): Promise<number> {
  const ids: string[] = [];
  for (const el of elements) ids.push(await resolveElementUUID(modelId, el));
  const res = await createLinksBulk(positionId, Array.from(new Set(ids)));
  return res.created + res.skipped;
}

/** Build a default description from the element set. */
function buildDefaultDescription(elements: BIMElementData[]): string {
  if (elements.length === 1) {
    const el = elements[0]!;
    return el.name || el.element_type || 'BIM element';
  }
  // Bulk: group by element_type
  const types = new Set<string>();
  for (const el of elements) {
    if (el.element_type) types.add(el.element_type);
  }
  const typeLabel = fmtList(Array.from(types).slice(0, 3)) || 'BIM elements';
  return `${typeLabel} (${elements.length.toLocaleString(getNumberLocale())} elements from BIM model)`;
}

/** Extract a merged classification from all elements (first non-empty wins). */
function mergeClassification(elements: BIMElementData[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const el of elements) {
    if (!el.classification) continue;
    for (const [key, value] of Object.entries(el.classification)) {
      if (!out[key] && value) out[key] = value;
    }
  }
  return out;
}

export default function AddToBOQModal({
  projectId,
  modelId,
  elements,
  onClose,
  onLinked,
  initialBoqId = null,
  targetPositionId = null,
}: AddToBOQModalProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  // Display-only metric->imperial conversion for the existing-position picker
  // list (#270). This converts ONLY what the list renders; the value written
  // to the BOQ on link/create stays canonical metric (the link path passes no
  // quantity; the create path uses the canonical `quantity` state untouched).
  const displayQty = useDisplayQuantity();

  const [tab, setTab] = useState<Tab>(targetPositionId || elements.length <= 1 ? 'existing' : 'new');
  const [search, setSearch] = useState('');
  // User's explicit BOQ pick.  `null` = "use the default" (first BOQ in the
  // list once it loads).  We derive the effective id via useMemo below so
  // the positions query never fires with a stale/dangling id.
  const [userSelectedBOQId, setUserSelectedBOQId] = useState<string | null>(null);
  // Ref to auto-focus the "Target BOQ" select on modal open - it's the
  // first decision the user has to make before picking link-vs-create.
  const targetBoqRef = useRef<HTMLSelectElement>(null);

  // Full rows (with quantities) for the selection; the viewer hands over
  // skeleton rows, which would leave only "count" on offer.
  const needsFullRows =
    !!modelId &&
    elements.length > 0 &&
    elements.length <= MAX_QUANTITY_FETCH &&
    elements.every((e) => !e.quantities || Object.keys(e.quantities).length === 0);
  const fullRowsQuery = useQuery({
    queryKey: ['bim-link-full-rows', modelId, elements.map((e) => e.id).join(',')],
    queryFn: () => fetchFullRows(modelId, elements),
    enabled: needsFullRows,
    staleTime: 5 * 60 * 1000,
  });
  const qtyElements = fullRowsQuery.data ?? elements;
  const quantityKinds = useMemo(() => availableQuantityKinds(qtyElements), [qtyElements]);
  const [userPickedUnit, setUserPickedUnit] = useState(false);

  // ── New position form state ─────────────────────────────────────────
  const defaultQty = useMemo(() => pickInitialQuantity(qtyElements), [qtyElements]);
  const [description, setDescription] = useState(() => buildDefaultDescription(elements));
  const [unit, setUnit] = useState(defaultQty.unit);
  const [quantity, setQuantity] = useState(fmtFixed(defaultQty.quantity, 3));
  const [unitRate, setUnitRate] = useState('0');
  const [ordinal, setOrdinal] = useState('');
  // Tracks whether the user has manually edited the quantity field; if so
  // we DON'T overwrite it when the unit changes - they typed it for a reason.
  const [userEditedQty, setUserEditedQty] = useState(false);

  // Re-run the suggester whenever the unit changes so the badge + auto-fill
  // stay in sync with the BOQ position the user is targetting.  The
  // suggestion drives:
  //   1. the value pre-filled into the Quantity input (unless the user
  //      has manually edited it - `userEditedQty` blocks the overwrite),
  //   2. the badge under the Quantity input,
  //   3. the low-confidence warning icon.
  const quantitySuggestion = useMemo<QuantitySuggestion>(
    () => suggestQuantityFromBIM(qtyElements, unit),
    [qtyElements, unit],
  );

  // Once the full rows arrive, move to the best quantity they carry unless
  // the user already chose a unit.
  useEffect(() => {
    if (!fullRowsQuery.data || userPickedUnit) return;
    setUnit(pickInitialQuantity(fullRowsQuery.data).unit);
  }, [fullRowsQuery.data, userPickedUnit]);

  // Auto-update the Quantity input when (elements / unit) change AND the
  // user hasn't typed in it yet.  Use the raw suggestion value, formatted
  // to 3 decimals like the original behaviour.
  useEffect(() => {
    if (userEditedQty) return;
    setQuantity(quantitySuggestion.value.toFixed(3));
  }, [quantitySuggestion, userEditedQty]);

  // Re-seed when the elements list changes (opening the modal from a new
  // element).  This also clears any transient UI state that would
  // otherwise "leak" across reopens if the parent kept the component
  // mounted between sessions - tab, search box, ordinal override, and
  // unit-rate field all reset to the defaults for the new element(s).
  useEffect(() => {
    const d = pickInitialQuantity(elements);
    setDescription(buildDefaultDescription(elements));
    setUnit(d.unit);
    setQuantity(d.quantity.toFixed(3));
    setTab(targetPositionId || elements.length <= 1 ? 'existing' : 'new');
    setSearch('');
    setOrdinal('');
    setUnitRate('0');
    setUserSelectedBOQId(null);
    setUserEditedQty(false);
    setUserPickedUnit(false);
    // targetPositionId only steers the first tab; it is fixed for the
    // lifetime of one "Link from model" visit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [elements]);

  // Focus the Target BOQ select as soon as the modal mounts - it's Step 1
  // of the flow ("which BOQ are we linking into?") and should be the first
  // thing users interact with.
  useEffect(() => {
    const id = requestAnimationFrame(() => targetBoqRef.current?.focus());
    return () => cancelAnimationFrame(id);
  }, []);

  // ── Cost auto-suggestions (CWICR / cost database) ───────────────────
  //
  // Calls POST /api/v1/costs/suggest-for-element/ with the *first* element's
  // attributes (the bulk case shares enough similarity that ranking the
  // first item is a sound approximation).  Results are rendered as chips
  // above the unit-rate field; clicking a chip fills description / unit /
  // unit_rate so the estimator skips manual lookup.
  const firstEl = elements[0];
  const suggestionsQuery = useQuery<CostSuggestion[]>({
    queryKey: [
      'cost-suggestions-for-element',
      firstEl?.id,
      firstEl?.element_type,
      firstEl?.name,
    ],
    enabled: !!firstEl && tab === 'new',
    staleTime: 5 * 60 * 1000,
    queryFn: () =>
      apiPost<CostSuggestion[]>('/v1/costs/suggest-for-element/', {
        element_type: firstEl?.element_type ?? null,
        name: firstEl?.name ?? null,
        discipline: firstEl?.discipline ?? null,
        properties: firstEl?.properties ?? null,
        quantities: firstEl?.quantities ?? null,
        classification: firstEl?.classification ?? null,
        limit: 5,
      }),
  });
  const suggestions: CostSuggestion[] = suggestionsQuery.data ?? [];

  /** Apply a clicked suggestion to the form fields.  We keep the user's
   *  current quantity (it's geometric, not from CWICR) and only overwrite
   *  description, unit and unit_rate. */
  const applySuggestion = (s: CostSuggestion) => {
    setDescription(s.description);
    setUnit(s.unit);
    const num =
      typeof s.unit_rate === 'number'
        ? s.unit_rate
        : Number.parseFloat(String(s.unit_rate));
    if (Number.isFinite(num)) setUnitRate(String(num));
  };

  // ── Fetch BOQs for this project ────────────────────────────────────
  const boqsQuery = useQuery({
    queryKey: ['boqs-for-link', projectId],
    queryFn: () => boqApi.list(projectId),
  });
  const boqs = boqsQuery.data ?? [];

  // Effective BOQ id:
  //   - if the user picked one AND it still exists in the current list, use it
  //   - otherwise fall back to the first BOQ in the list (if any)
  // Deriving via useMemo avoids the old race where `selectedBOQId` was
  // initialised lazily via a useEffect AFTER first render - the positions
  // query could fire with a stale/null id during that window.
  const selectedBOQId = useMemo<string | null>(() => {
    if (userSelectedBOQId && boqs.some((b) => b.id === userSelectedBOQId)) {
      return userSelectedBOQId;
    }
    if (initialBoqId && boqs.some((b) => b.id === initialBoqId)) {
      return initialBoqId;
    }
    return boqs[0]?.id ?? null;
  }, [boqs, userSelectedBOQId, initialBoqId]);

  // ── Fetch positions for the selected BOQ (for the existing tab) ─────
  // Guard is doubled: only fire once the BOQ list has actually loaded AND
  // we have a concrete id, to avoid an enabled=true → queryFn(null) window.
  const positionsQuery = useQuery<BOQWithPositions>({
    queryKey: ['boq-positions-for-link', selectedBOQId],
    queryFn: () => boqApi.get(selectedBOQId!),
    enabled: !!selectedBOQId && !boqsQuery.isLoading,
  });
  const positions: Position[] = positionsQuery.data?.positions ?? [];
  const targetPosition = targetPositionId
    ? positions.find((p) => p.id === targetPositionId) ?? null
    : null;

  // The bill in reading order: chapters are context-only headers, only
  // cost-bearing positions are linkable (see boqPickerOutline).
  const outline = useMemo(() => {
    const rows = filterBoqOutline(buildBoqOutline(positions), search);
    return hasPickable(rows) ? rows : [];
  }, [positions, search]);

  // ── Mutation: link to an existing position ──────────────────────────
  const linkExistingMut = useMutation({
    // One request for the whole selection; already-linked elements are
    // skipped on the server, so repeating the link is harmless.
    mutationFn: (positionId: string) => linkElements(modelId, positionId, elements),
    onSuccess: (count) => {
      addToast({
        type: 'success',
        title: t('bim.link_success_title', { defaultValue: 'Linked' }),
        message: t('bim.link_success', {
          defaultValue: 'Linked {{count}} element(s) to BOQ position',
          count,
        }),
      });
      qc.invalidateQueries({ queryKey: ['bim-elements'] });
      qc.invalidateQueries({ queryKey: ['bim-model-boq-links'] });
      onLinked?.();
      onClose();
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('common.error'),
        message: err.message || String(err),
      });
    },
  });

  // ── Mutation: create a new position + link ──────────────────────────
  const createNewMut = useMutation({
    mutationFn: async () => {
      if (!selectedBOQId) throw new Error('No BOQ selected');
      const qty = Number.parseFloat(quantity) || 0;
      const rate = Number.parseFloat(unitRate) || 0;
      // Pick an auto-ordinal: last position ordinal + 1 (simple numeric suffix)
      const computedOrdinal = ordinal.trim() || buildAutoOrdinal(positions);
      const classification = mergeClassification(qtyElements);
      const newPos = await boqApi.addPosition({
        boq_id: selectedBOQId,
        ordinal: computedOrdinal,
        description,
        unit,
        quantity: qty,
        unit_rate: rate,
        classification,
      });
      const linkCount = await linkElements(modelId, newPos.id, elements);
      return { position: newPos, linkCount };
    },
    onSuccess: ({ linkCount }) => {
      addToast({
        type: 'success',
        title: t('bim.link_created_new_title', { defaultValue: 'Position created' }),
        message: t('bim.link_created_new', {
          defaultValue: 'Created BOQ position and linked {{count}} element(s)',
          count: linkCount,
        }),
      });
      qc.invalidateQueries({ queryKey: ['bim-elements'] });
      qc.invalidateQueries({ queryKey: ['bim-model-boq-links'] });
      qc.invalidateQueries({ queryKey: ['boq-positions-for-link', selectedBOQId] });
      qc.invalidateQueries({ queryKey: ['boq'] });
      onLinked?.();
      onClose();
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('common.error'),
        message: err.message || String(err),
      });
    },
  });

  // No BOQ in the project yet: create one here instead of sending the user
  // away and losing the selection.
  const createBoqMut = useMutation({
    mutationFn: () =>
      boqApi.create({
        project_id: projectId,
        name: t('bim.new_boq_default_name', { defaultValue: 'Bid schedule' }),
      }),
    onSuccess: (boq) => {
      qc.setQueryData<BOQ[]>(['boqs-for-link', projectId], (prev) => [...(prev ?? []), boq]);
      qc.invalidateQueries({ queryKey: ['boqs-for-link', projectId] });
      qc.invalidateQueries({ queryKey: ['boqs'] });
      setUserSelectedBOQId(boq.id);
      setTab('new');
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('common.error'), message: err.message || String(err) });
    },
  });

  const busy = linkExistingMut.isPending || createNewMut.isPending || createBoqMut.isPending;

  const dismiss = useDismiss({ onClose });

  // Resizable dialog (#602). `size === null` keeps the default width.
  const isRTL = useIsRTL();
  const [size, setSize] = useState<DialogSize | null>(readDialogSize);
  const [viewport, setViewport] = useState(() => ({ width: window.innerWidth, height: window.innerHeight }));
  const dragRef = useRef<{ x: number; y: number; start: DialogSize } | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  // A drag that ends over the backdrop must not read as a click-to-close.
  const suppressBackdropClick = useRef(false);
  useEffect(() => {
    const onResize = () => setViewport({ width: window.innerWidth, height: window.innerHeight });
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const effSize = size ? clampDialogSize(size, viewport) : null;
  const maximized = isMaximized(effSize, viewport);
  const commitSize = useCallback((next: DialogSize | null) => {
    setSize(next);
    writeDialogSize(next);
  }, []);
  const currentSize = (): DialogSize => {
    if (effSize) return effSize;
    const r = dialogRef.current?.getBoundingClientRect();
    return clampDialogSize({ width: r?.width ?? 672, height: r?.height ?? 600 }, viewport);
  };
  const onGripPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    dragRef.current = { x: e.clientX, y: e.clientY, start: currentSize() };
    suppressBackdropClick.current = true;
  };
  const onGripPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    setSize(resizeByDrag(d.start, e.clientX - d.x, e.clientY - d.y, isRTL, viewport));
  };
  const onGripPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    dragRef.current = null;
    // A click on the grip without movement must not pin the auto height.
    if (e.clientX === d.x && e.clientY === d.y) {
      suppressBackdropClick.current = false;
      return;
    }
    const next = resizeByDrag(d.start, e.clientX - d.x, e.clientY - d.y, isRTL, viewport);
    commitSize(next);
    // The click that follows pointerup lands on the backdrop; let it pass first.
    setTimeout(() => {
      suppressBackdropClick.current = false;
    }, 0);
  };
  const onGripKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const next = resizeByKey(e.key, currentSize(), isRTL, viewport);
    if (!next) return;
    e.preventDefault();
    commitSize(next);
  };
  return (
    <div {...dismiss}
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      onClick={() => {
        if (suppressBackdropClick.current) return;
        onClose();
      }}
    >
      <div
        ref={dialogRef}
        data-testid="add-to-boq-dialog"
        style={effSize ? { width: effSize.width, height: effSize.height } : undefined}
        className={`relative bg-surface-primary rounded-2xl shadow-xl flex flex-col border border-border-light ${
          effSize ? 'max-w-none max-h-none' : 'w-full max-w-2xl max-h-[90vh]'
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-border-light shrink-0">
          <div className="flex items-center gap-2">
            <Link2 size={16} className="text-oe-blue" />
            <h2 className="oe-card-title">
              {t('bim.add_to_boq_title', { defaultValue: 'Add to BOQ' })}
            </h2>
            <span className="text-2xs text-content-tertiary">
              {elements.length === 1
                ? elements[0]!.name || elements[0]!.element_type
                : t('bim.add_to_boq_bulk', {
                    defaultValue: '{{count}} elements',
                    count: elements.length,
                  })}
            </span>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              data-testid="add-to-boq-maximize"
              onClick={() => commitSize(maximized ? null : maximizedDialogSize(viewport))}
              className="p-1 rounded text-content-tertiary hover:text-content-primary hover:bg-surface-secondary"
              aria-label={
                maximized
                  ? t('bim.dialog_restore_size', { defaultValue: 'Restore size' })
                  : t('bim.dialog_maximize', { defaultValue: 'Maximize' })
              }
              title={
                maximized
                  ? t('bim.dialog_restore_size', { defaultValue: 'Restore size' })
                  : t('bim.dialog_maximize', { defaultValue: 'Maximize' })
              }
            >
              {maximized ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
            </button>
            <button
              onClick={onClose}
              className="p-1 rounded text-content-tertiary hover:text-content-primary hover:bg-surface-secondary"
              aria-label={t('common.close', { defaultValue: 'Close' })}
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Step 1 - Target BOQ picker.  Placed above the tabs because the
            flow starts here: pick a BOQ first, THEN choose link-vs-create.
            Highlighted with an oe-blue ring so it reads as the primary
            active field on modal open. */}
        <div className="px-5 py-3 border-b border-border-light shrink-0 bg-oe-blue/[0.04]">
          <label className="flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wider text-oe-blue mb-1">
            <span className="inline-flex h-4 w-4 items-center justify-center rounded-full bg-oe-blue text-2xs font-semibold text-white">
              1
            </span>
            {t('bim.target_boq', { defaultValue: 'Target BOQ' })}
          </label>
          <select
            ref={targetBoqRef}
            value={selectedBOQId ?? ''}
            onChange={(e) => setUserSelectedBOQId(e.target.value || null)}
            disabled={boqs.length === 0}
            className="oe-select w-full"
          >
            {boqs.length === 0 ? (
              <option value="">
                {t('bim.no_boqs', { defaultValue: 'No BOQs in this project yet' })}
              </option>
            ) : (
              boqs.map((b: BOQ) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))
            )}
          </select>
          {boqs.length === 0 && !boqsQuery.isLoading && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <p className="text-2xs text-content-secondary">
                {t('bim.no_boqs_create_hint', {
                  defaultValue: 'This project has no bid schedule yet. Create one to link these elements.',
                })}
              </p>
              <button
                type="button"
                data-testid="add-to-boq-create-boq"
                onClick={() => createBoqMut.mutate()}
                disabled={createBoqMut.isPending}
                className="inline-flex items-center gap-1 px-2.5 py-1 text-2xs font-semibold rounded-md bg-oe-blue text-white hover:bg-oe-blue-dark disabled:opacity-50"
              >
                {createBoqMut.isPending ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />}
                {t('bim.create_boq_here', { defaultValue: 'Create bid schedule' })}
              </button>
            </div>
          )}
        </div>

        {/* Step 2 - choose link-vs-create. */}
        <div className="flex px-5 border-b border-border-light shrink-0">
          <TabButton
            active={tab === 'existing'}
            onClick={() => setTab('existing')}
            label={t('bim.tab_link_existing', { defaultValue: 'Link to existing' })}
          />
          <TabButton
            active={tab === 'new'}
            onClick={() => setTab('new')}
            label={t('bim.tab_create_new', { defaultValue: 'Create new position' })}
          />
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto">
          {tab === 'existing' ? (
            <div className="p-5">
              {/* The position the user came from ("Link from model" in the
                  BOQ editor), offered as one click above the full list. */}
              {targetPosition && (
                <button
                  type="button"
                  onClick={() => linkExistingMut.mutate(targetPosition.id)}
                  disabled={busy}
                  data-testid="add-to-boq-target-position"
                  className="mb-3 w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg text-start bg-oe-blue/5 border border-oe-blue/40 hover:bg-oe-blue/10 disabled:opacity-50 transition-colors"
                >
                  <div className="min-w-0 flex-1">
                    <div className="text-2xs font-semibold uppercase tracking-wide text-oe-blue">
                      {t('bim.link_target_position', { defaultValue: 'Link to the position you came from' })}
                    </div>
                    <div className="text-xs text-content-primary truncate">
                      <span className="font-mono font-semibold tabular-nums me-2">{targetPosition.ordinal}</span>
                      {targetPosition.description}
                    </div>
                  </div>
                  <Link2 size={14} className="text-oe-blue shrink-0" />
                </button>
              )}
              {/* Search */}
              <div className="relative mb-3">
                <Search
                  size={14}
                  className="absolute start-2.5 top-1/2 -translate-y-1/2 text-content-quaternary pointer-events-none"
                />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={t('bim.search_positions', {
                    defaultValue: 'Search positions by ordinal or description…',
                  })}
                  className="oe-input w-full ps-8 pe-3"
                />
              </div>

              {positionsQuery.isLoading ? (
                <div className="flex items-center justify-center py-8 text-content-tertiary">
                  <Loader2 size={16} className="animate-spin mr-2" />
                  {t('common.loading', { defaultValue: 'Loading…' })}
                </div>
              ) : outline.length === 0 ? (
                <div className="text-center py-8 text-2xs text-content-tertiary italic">
                  {positions.length === 0
                    ? t('bim.boq_empty', { defaultValue: 'This BOQ has no positions yet' })
                    : t('bim.no_match', { defaultValue: 'No positions match your search' })}
                </div>
              ) : (
                <ul className={`space-y-1 overflow-y-auto ${effSize ? '' : 'max-h-80'}`}>
                  {outline.map((row) => {
                    const p = row.position;
                    const indent = { paddingInlineStart: `${row.depth * 16}px` };
                    if (row.kind === 'header') {
                      // Context only: no button, no focus, no click handler.
                      return (
                        <li
                          key={p.id}
                          data-testid="add-to-boq-header"
                          style={indent}
                          className="px-2.5 pt-2 pb-0.5"
                        >
                          <div className="flex items-center gap-2 text-2xs font-semibold uppercase tracking-wide text-content-tertiary">
                            <span className="font-mono tabular-nums">{p.ordinal}</span>
                            <span className="truncate">{p.description}</span>
                          </div>
                        </li>
                      );
                    }
                    return (
                    <li key={p.id} style={indent}>
                      <button
                        type="button"
                        onClick={() => linkExistingMut.mutate(p.id)}
                        disabled={busy}
                        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded text-start hover:bg-oe-blue/5 border border-transparent hover:border-oe-blue/30 disabled:opacity-50 transition-colors"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-2xs font-mono font-semibold text-content-primary tabular-nums">
                              {p.ordinal}
                            </span>
                            <span className="text-2xs text-content-tertiary">
                              {(() => {
                                // Display-only conversion; unmapped units pass through.
                                const dq = displayQty.convert(p.quantity, p.unit ?? '');
                                return `${dq.value.toLocaleString(getNumberLocale())}${dq.unit ? ` ${dq.unit}` : ''}`;
                              })()}
                            </span>
                          </div>
                          <div className="text-xs text-content-secondary truncate">
                            {p.description}
                          </div>
                        </div>
                        <Plus size={12} className="text-oe-blue shrink-0" />
                      </button>
                    </li>
                    );
                  })}
                </ul>
              )}
            </div>
          ) : (
            <div className="p-5 space-y-3">
              <div>
                <Label>{t('bim.form_description', { defaultValue: 'Description' })}</Label>
                <textarea
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  rows={2}
                  className="oe-textarea w-full resize-none"
                />
              </div>

              <div className="grid grid-cols-3 gap-2">
                <div>
                  <Label>{t('common.ordinal')}</Label>
                  <input
                    type="text"
                    value={ordinal}
                    onChange={(e) => setOrdinal(e.target.value)}
                    placeholder={buildAutoOrdinal(positions)}
                    className="oe-input w-full"
                  />
                </div>
                <div>
                  <Label>{t('bim.form_quantity', { defaultValue: 'Quantity' })}</Label>
                  <input
                    type="text"
                    value={quantity}
                    onChange={(e) => {
                      setQuantity(e.target.value);
                      setUserEditedQty(true);
                    }}
                    className="oe-input w-full tabular-nums"
                  />
                </div>
                <div>
                  <Label>{t('bim.form_unit', { defaultValue: 'Unit' })}</Label>
                  <input
                    type="text"
                    value={unit}
                    onChange={(e) => {
                      setUnit(e.target.value);
                      setUserPickedUnit(true);
                    }}
                    className="oe-input w-full"
                  />
                </div>
              </div>

              <div>
                <Label>{t('bim.qty_kind_label', { defaultValue: 'Quantity from' })}</Label>
                <div className="flex flex-wrap gap-1" role="radiogroup" data-testid="add-to-boq-qty-kinds">
                  {quantityKinds.map((k) => {
                    const active = normalizeKindUnit(unit) === k.unit;
                    return (
                      <button
                        key={k.unit}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        onClick={() => {
                          setUnit(k.unit);
                          setUserPickedUnit(true);
                          setUserEditedQty(false);
                        }}
                        className={`px-2 py-0.5 text-2xs rounded-md border transition-colors ${
                          active
                            ? 'border-oe-blue bg-oe-blue/10 text-oe-blue font-semibold'
                            : 'border-border-light text-content-secondary hover:bg-surface-secondary'
                        }`}
                      >
                        {t(k.key, { defaultValue: k.label })}
                      </button>
                    );
                  })}
                  {fullRowsQuery.isLoading && (
                    <Loader2 size={12} className="animate-spin text-content-tertiary self-center" />
                  )}
                </div>
              </div>

              {/* BIM-quantity suggestion badge - shows the source of the
                  pre-filled Quantity value (Σ volume / area / length / count
                  / mass), the inferred unit, and the share of contributing
                  elements.  Low-confidence suggestions (computed mass from
                  density, or no field found) get an amber warning icon. */}
              <BIMQuantitySuggestionBadge
                suggestion={quantitySuggestion}
                userEdited={userEditedQty}
                onResetToSuggestion={() => {
                  setQuantity(quantitySuggestion.value.toFixed(3));
                  setUserEditedQty(false);
                }}
                t={t}
              />

              <div>
                <div className="flex items-center justify-between mb-0.5">
                  <Label>{t('bim.form_unit_rate', { defaultValue: 'Unit rate' })}</Label>
                  {suggestionsQuery.isLoading && (
                    <span className="inline-flex items-center gap-1 text-2xs text-content-tertiary">
                      <Loader2 size={9} className="animate-spin" />
                      {t('bim.suggesting_costs', {
                        defaultValue: 'Suggesting…',
                      })}
                    </span>
                  )}
                </div>
                <input
                  type="text"
                  value={unitRate}
                  onChange={(e) => setUnitRate(e.target.value)}
                  className="oe-input w-full tabular-nums"
                />

                {/* Cost suggestion chips - top-N CWICR matches for this
                    element.  Click any chip to populate description /
                    unit / unit_rate from the matching cost item. */}
                {suggestions.length > 0 && (
                  <div className="mt-2">
                    <div className="flex items-center gap-1 mb-1">
                      <Sparkles size={10} className="text-semantic-warning" />
                      <span className="oe-overline">
                        {t('bim.cost_suggestions', {
                          defaultValue: 'Suggested rates',
                        })}
                      </span>
                    </div>
                    <ul className="space-y-1">
                      {suggestions.map((s) => {
                        const rateNum =
                          typeof s.unit_rate === 'number'
                            ? s.unit_rate
                            : Number.parseFloat(String(s.unit_rate));
                        const rateLabel = Number.isFinite(rateNum)
                          ? rateNum.toLocaleString(getNumberLocale(), {
                              minimumFractionDigits: 2,
                              maximumFractionDigits: 2,
                            })
                          : String(s.unit_rate);
                        const confidencePct = Math.round(s.score * 100);
                        const confColor =
                          s.score >= 0.6
                            ? 'bg-semantic-success'
                            : s.score >= 0.35
                              ? 'bg-semantic-warning'
                              : 'bg-content-quaternary';
                        return (
                          <li key={s.cost_item_id}>
                            <button
                              type="button"
                              onClick={() => applySuggestion(s)}
                              title={
                                s.match_reasons.length > 0
                                  ? s.match_reasons.join(' • ')
                                  : undefined
                              }
                              className="w-full flex items-center justify-between gap-2 px-2 py-1.5 rounded border border-border-light bg-surface-secondary hover:bg-oe-blue/5 hover:border-oe-blue/40 text-start transition-colors"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className={`inline-block h-1.5 w-1.5 rounded-full ${confColor}`}
                                    aria-hidden
                                  />
                                  <span className="text-2xs font-mono font-semibold text-content-primary">
                                    {s.code}
                                  </span>
                                  <span className="text-2xs text-content-quaternary tabular-nums">
                                    {confidencePct}%
                                  </span>
                                </div>
                                <div className="text-2xs text-content-secondary truncate">
                                  {s.description}
                                </div>
                              </div>
                              <div className="text-right shrink-0">
                                <div className="text-xs font-semibold text-content-primary tabular-nums">
                                  {rateLabel}
                                </div>
                                <div className="text-2xs text-content-tertiary">
                                  / {s.unit}
                                </div>
                              </div>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}
              </div>

              <div className="rounded-md border border-oe-blue/20 bg-oe-blue/5 p-2 text-2xs text-content-secondary">
                <div className="flex items-start gap-1.5">
                  <CheckCircle2 size={12} className="text-oe-blue shrink-0 mt-0.5" />
                  <span>
                    {t('bim.form_note', {
                      defaultValue:
                        'Submitting will create a new BOQ position and link {{count}} BIM element(s) to it in one step.',
                      count: elements.length,
                    })}
                  </span>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-2 px-5 py-3 border-t border-border-light shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="text-xs text-content-tertiary hover:text-content-primary"
          >
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </button>
          {tab === 'new' && (
            <button
              type="button"
              onClick={() => createNewMut.mutate()}
              disabled={busy || !selectedBOQId || !description.trim()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-oe-blue text-white hover:bg-oe-blue-dark disabled:opacity-50"
            >
              {createNewMut.isPending ? (
                <Loader2 size={12} className="animate-spin" />
              ) : (
                <Plus size={12} />
              )}
              {t('bim.form_create_link', { defaultValue: 'Create position and link' })}
            </button>
          )}
        </div>
        <div
          role="separator"
          tabIndex={0}
          data-testid="add-to-boq-resize-grip"
          aria-label={t('bim.dialog_resize', { defaultValue: 'Resize dialog' })}
          title={t('bim.dialog_resize_hint', {
            defaultValue: 'Drag to resize, arrow keys to adjust, double-click to reset',
          })}
          onPointerDown={onGripPointerDown}
          onPointerMove={onGripPointerMove}
          onPointerUp={onGripPointerUp}
          onPointerCancel={onGripPointerUp}
          onKeyDown={onGripKeyDown}
          onDoubleClick={() => commitSize(null)}
          className="absolute bottom-0 end-0 h-4 w-4 cursor-nwse-resize rtl:cursor-nesw-resize touch-none rounded-ee-2xl text-content-quaternary hover:text-oe-blue focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <svg viewBox="0 0 16 16" className="h-4 w-4 rtl:-scale-x-100" aria-hidden="true">
            <path d="M14 6L6 14M14 10l-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" fill="none" />
          </svg>
        </div>
      </div>
    </div>
  );
}

/* ── Helpers ───────────────────────────────────────────────────────────── */

function normalizeKindUnit(unit: string): string {
  const n = normalizeUnit(unit);
  return n === '' ? unit : n;
}

function buildAutoOrdinal(positions: Position[]): string {
  // BIM-sourced positions use a "BIM-NNN" prefix so they can't collide
  // with MasterFormat division ordinals (03, 04, 32.07.1, …) or produce
  // zero-padded ambiguities like "033" (which reads as both "division 33"
  // and "number 33" and then collides on re-submit before the positions
  // list refetches). Scan existing BIM-NNN entries and pick next.
  let maxBim = 0;
  for (const p of positions) {
    const m = /^BIM-(\d+)$/i.exec((p.ordinal || '').trim());
    if (m) {
      const n = Number.parseInt(m[1]!, 10);
      if (n > maxBim) maxBim = n;
    }
  }
  return `BIM-${String(maxBim + 1).padStart(3, '0')}`;
}

function Label({ children }: { children: React.ReactNode }) {
  return (
    <label className="block text-2xs font-semibold uppercase tracking-wider text-content-tertiary mb-0.5">
      {children}
    </label>
  );
}

function TabButton({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`px-3 py-2 text-xs font-medium border-b-2 transition-colors ${
        active
          ? 'text-oe-blue border-oe-blue'
          : 'text-content-tertiary border-transparent hover:text-content-primary'
      }`}
    >
      {label}
    </button>
  );
}

/* ── BIM-quantity suggestion badge ─────────────────────────────────────── */

/** Renders the auto-suggested quantity provenance ("Σ volume = 17.40 m³ from
 *  3 elements").  Three visual states:
 *
 *   - high confidence    → emerald icon + emerald-tinted border
 *   - medium confidence  → blue icon + blue-tinted border (some elements
 *                          missing the field - partial sum)
 *   - low confidence     → amber AlertTriangle + amber-tinted border + tooltip
 *
 *  When the user has manually edited the Quantity input the badge fades
 *  and exposes a small "use suggestion" button to revert. */
function BIMQuantitySuggestionBadge({
  suggestion,
  userEdited,
  onResetToSuggestion,
  t,
}: {
  suggestion: QuantitySuggestion;
  userEdited: boolean;
  onResetToSuggestion: () => void;
  t: (k: string, opts?: Record<string, unknown>) => string;
}) {
  // Display-only: the badge text converts to the user's system (#270). The
  // suggestion's numeric `value` (which seeds the canonical BOQ quantity) is
  // never converted here.
  const { system } = useDisplayQuantity();
  if (suggestion.source === 'no_elements') return null;

  const isLow = suggestion.confidence === 'low';
  const isMedium = suggestion.confidence === 'medium';
  const tone = isLow
    ? 'bg-semantic-warning-bg border-semantic-warning/60 text-semantic-warning'
    : isMedium
      ? 'bg-oe-blue/5 border-oe-blue/30 text-oe-blue'
      : 'bg-semantic-success-bg border-semantic-success/60 text-semantic-success';

  const icon = isLow ? (
    <AlertTriangle size={12} className="shrink-0" />
  ) : (
    <Sigma size={12} className="shrink-0" />
  );

  const label = formatSuggestionBadge(suggestion, system);

  // Low-confidence tooltip explains *why* it's low so the estimator
  // knows what to verify before accepting.
  const lowTooltip =
    suggestion.source === 'computed_mass_from_density'
      ? t('bim.qty_low_density', {
          defaultValue:
            'Mass was computed from volume × material density - verify the density value before accepting.',
        })
      : suggestion.source === 'unit_unknown'
      ? t('bim.qty_low_unit', {
          defaultValue:
            'Unit not recognised - falling back to element count. Pick a known unit (m³ / m² / m / kg / pcs / lsum) for a better suggestion.',
        })
      : suggestion.value === 0
      ? t('bim.qty_low_missing', {
          defaultValue:
            'No matching geometric field found on these elements. Check the BIM model has the expected quantity properties.',
        })
      : t('bim.qty_low_generic', {
          defaultValue: 'Low-confidence suggestion - verify before accepting.',
        });

  return (
    <div
      className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-md border text-2xs ${tone} ${userEdited ? 'opacity-60' : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className="flex items-center gap-1.5 min-w-0 flex-1">
        <span title={isLow ? lowTooltip : undefined} className="inline-flex">
          {icon}
        </span>
        <span className="font-medium truncate" title={label}>
          {label}
        </span>
        {userEdited && (
          <span className="text-2xs italic text-content-tertiary shrink-0">
            {t('bim.qty_edited_marker', { defaultValue: '(edited)' })}
          </span>
        )}
      </div>
      {userEdited && suggestion.value > 0 && (
        <button
          type="button"
          onClick={onResetToSuggestion}
          className="text-2xs font-medium underline hover:no-underline shrink-0"
        >
          {t('bim.qty_use_suggestion', { defaultValue: 'Use suggestion' })}
        </button>
      )}
    </div>
  );
}

// unused import marker - keep ESLint happy when apiGet isn't directly used
// (it is indirectly via the boqApi module import above)
void apiGet;
