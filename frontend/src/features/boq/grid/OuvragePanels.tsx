// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Issue #592: a section linked to model elements, and the lines under it that
 * take their quantity from those elements. The section header shows a chip
 * with its element count that opens {@link SectionElementsPopover}; a line
 * opens {@link InheritQuantityPopover}, the formula panel in inherit mode.
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Boxes, Loader2, Plus, Trash2, X } from 'lucide-react';
import { deleteLink, fetchBIMElementProperties, fetchBIMElementsByIds, listLinks } from '@/features/bim/api';
import { fmtList } from '@/shared/lib/formatters';
import type { QuantityLink } from '../api';
import { LinkedFormulaPanel, invalidateAfterQuantityWrite } from './LinkedFormulaPanel';
import type { FormulaElementInput } from './formula/linkedFormula';
import type { LinkWarning } from './formula/ouvrage';
import { placePopover } from './popoverPlacement';

/** Elements of a position with their sidecar rows merged in, as the formula panel reads them. */
export function useFormulaElements(modelId: string | null | undefined, elementIds: string[]) {
  const { data, isLoading } = useQuery({
    queryKey: ['bim-link-preview', modelId, ...elementIds],
    queryFn: () => fetchBIMElementsByIds(modelId!, elementIds),
    enabled: !!modelId && elementIds.length > 0,
    staleTime: 5 * 60_000,
  });
  const elements = useMemo(() => data?.items ?? [], [data]);
  const rows = useQueries({
    queries: elements.map((el) => ({
      queryKey: ['bim-parquet-row', modelId, el.mesh_ref || el.id],
      queryFn: () => fetchBIMElementProperties(modelId!, el.mesh_ref || el.stable_id || el.id),
      enabled: !!modelId && !!el.mesh_ref,
      staleTime: 5 * 60_000,
    })),
  });
  const formulaElements: FormulaElementInput[] = useMemo(
    () =>
      elements.map((el, i) => ({
        id: el.id,
        label: el.name || el.element_type || el.id,
        quantities: el.quantities as Record<string, unknown> | undefined,
        // The row wins over the sidecar, as on the backend.
        properties: { ...(rows[i]?.data ?? {}), ...(el.properties ?? {}) } as Record<string, unknown>,
      })),
    [elements, rows],
  );
  return {
    elements,
    formulaElements,
    stableIds: elements.map((el) => el.stable_id || el.id),
    loading: isLoading || rows.some((q) => q.isLoading),
  };
}

/** A fixed popover under an anchor, closed by Escape or a click outside. */
function AnchoredPopover({
  anchorRect,
  onClose,
  width,
  children,
  testId,
}: {
  anchorRect: DOMRect;
  onClose: () => void;
  width: number;
  children: ReactNode;
  testId: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onDown);
    };
  }, [onClose]);
  const [height, setHeight] = useState(420);
  const [viewport, setViewport] = useState(() => ({ width: window.innerWidth, height: window.innerHeight }));
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      setHeight(el.scrollHeight);
      setViewport({ width: window.innerWidth, height: window.innerHeight });
    };
    measure();
    window.addEventListener('resize', measure);
    // The panel grows once the elements load.
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    ro?.observe(el);
    return () => {
      window.removeEventListener('resize', measure);
      ro?.disconnect();
    };
  }, []);
  const effectiveWidth = Math.min(width, viewport.width - 16);
  const { top, left, maxHeight } = placePopover(anchorRect, height, viewport, effectiveWidth);
  return createPortal(
    <div
      ref={ref}
      style={{ position: 'fixed', top, left, width: effectiveWidth, maxHeight }}
      className="z-popover overflow-y-auto rounded-lg border border-border-light bg-surface-elevated shadow-xl"
      data-testid={testId}
      onClick={(e) => e.stopPropagation()}
    >
      {children}
    </div>,
    document.body,
  );
}

/** Text of a line warning, for the triangle's tooltip. */
export function warningText(
  // Loose on purpose: grid renderers pass a fallback `t` typed per call site.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  t: (key: string, opts?: Record<string, any>) => string,
  warning: LinkWarning,
): string {
  if (warning.kind === 'lost') {
    return t('boq.ouvrage_warn_lost', {
      defaultValue: 'No section above this line is linked to model elements any more',
    });
  }
  return t('boq.ouvrage_warn_missing', {
    defaultValue: '{{n}} of {{total}} element(s) left out of the quantity, missing: {{vars}}',
    n: warning.leftOut,
    total: warning.total,
    vars: warning.variables.length > 0 ? fmtList(warning.variables) : '-',
  });
}

export function WarningTriangle({ title, testId }: { title: string; testId: string }) {
  return (
    <span className="inline-flex text-semantic-warning" title={title} aria-label={title} role="img" data-testid={testId}>
      <AlertTriangle size={12} />
    </span>
  );
}

interface InheritPopoverProps {
  anchorRect: DOMRect;
  positionId: string;
  boqId?: string;
  section: { id: string; ordinal?: string; description?: string; cad_element_ids: string[]; cad_model_id: string };
  currentQuantity: number;
  /** The line's existing inherit link, edited in place. */
  existing?: QuantityLink | null;
  /** The line has elements or links of its own; they are replaced. */
  replaceOwn?: boolean;
  onClose: () => void;
}

/** The formula panel in inherit mode, over the section's elements. */
export function InheritQuantityPopover({
  anchorRect,
  positionId,
  boqId,
  section,
  currentQuantity,
  existing,
  replaceOwn,
  onClose,
}: InheritPopoverProps) {
  const { t } = useTranslation();
  const { formulaElements, loading } = useFormulaElements(section.cad_model_id, section.cad_element_ids);
  const sectionLabel = `${section.ordinal ?? ''} ${section.description ?? ''}`.trim();
  return (
    <AnchoredPopover anchorRect={anchorRect} onClose={onClose} width={440} testId="inherit-quantity-popover">
      <div className="flex items-center justify-between border-b border-border-light px-3 py-2">
        <span className="text-xs font-semibold text-content-primary">
          {t('boq.ouvrage_take_from_section', { defaultValue: 'Take the quantity from the section' })}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-0.5 text-content-tertiary hover:text-content-primary"
          aria-label={t('common.close', { defaultValue: 'Close' })}
        >
          <X size={14} />
        </button>
      </div>
      {loading && formulaElements.length === 0 ? (
        <div className="flex items-center gap-2 p-3 text-2xs text-content-tertiary">
          <Loader2 size={12} className="animate-spin" />
          {t('boq.ouvrage_loading_elements', { defaultValue: 'Loading the section elements' })}
        </div>
      ) : (
        <LinkedFormulaPanel
          elements={formulaElements}
          modelId={section.cad_model_id}
          elementStableIds={[]}
          boqId={boqId}
          positionId={positionId}
          currentQuantity={currentQuantity}
          onSetQuantity={() => undefined}
          onLinked={onClose}
          inherit={{
            sectionLabel,
            replaceOwn,
            linkId: existing?.id,
            initialFormula: existing?.formula ?? '',
            initialAggregation: (existing?.aggregation as 'sum' | undefined) ?? 'sum',
            initialOverrides: existing?.variable_overrides ?? {},
          }}
        />
      )}
    </AnchoredPopover>
  );
}

interface SectionElementsProps {
  anchorRect: DOMRect;
  boqId?: string;
  sectionId: string;
  modelId: string;
  elementIds: string[];
  readOnly?: boolean;
  /** Open the model to pick more elements for the section. */
  onAddFromModel?: () => void;
  onClose: () => void;
}

/** The elements a section carries: list, remove one or all (confirmed), add more from the model. */
export function SectionElementsPopover({
  anchorRect,
  boqId,
  sectionId,
  modelId,
  elementIds,
  readOnly,
  onAddFromModel,
  onClose,
}: SectionElementsProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { elements, loading } = useFormulaElements(modelId, elementIds);
  const [confirming, setConfirming] = useState<string | 'all' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async (target: string | 'all') => {
    setBusy(true);
    setError(null);
    try {
      const links = (await listLinks(sectionId)).items;
      const doomed = target === 'all' ? links : links.filter((l) => l.bim_element_id === target);
      for (const link of doomed) await deleteLink(link.id);
      setConfirming(null);
      if (boqId) await invalidateAfterQuantityWrite(qc, boqId);
      if (target === 'all') onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const confirmRow = (target: string | 'all', text: string) => (
    <div className="flex items-center gap-2 rounded border border-semantic-warning/30 bg-semantic-warning-bg px-2 py-1 text-2xs">
      <span className="flex-1">{text}</span>
      <button
        type="button"
        disabled={busy}
        onClick={() => remove(target)}
        className="inline-flex items-center gap-1 rounded bg-semantic-error px-2 py-0.5 text-white"
        data-testid="section-elements-confirm-remove"
      >
        {busy && <Loader2 size={10} className="animate-spin" />}
        {t('boq.ouvrage_remove_confirm', { defaultValue: 'Remove' })}
      </button>
      <button type="button" onClick={() => setConfirming(null)} className="px-1">
        {t('boq.formula_cancel', { defaultValue: 'Cancel' })}
      </button>
    </div>
  );

  return (
    <AnchoredPopover anchorRect={anchorRect} onClose={onClose} width={340} testId="section-elements-popover">
      <div className="flex items-center justify-between border-b border-border-light px-3 py-2">
        <span className="text-xs font-semibold text-content-primary">
          {t('boq.ouvrage_section_elements', {
            defaultValue: 'Model elements of this section ({{n}})',
            n: elementIds.length,
          })}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-0.5 text-content-tertiary hover:text-content-primary"
          aria-label={t('common.close', { defaultValue: 'Close' })}
        >
          <X size={14} />
        </button>
      </div>
      <div className="flex flex-col gap-2 p-3 text-2xs">
        <p className="text-content-tertiary">
          {t('boq.ouvrage_section_hint', {
            defaultValue: 'Lines under this section can take their quantity from these elements, each with its own formula.',
          })}
        </p>
        {loading && elements.length === 0 ? (
          <div className="flex items-center gap-2 text-content-tertiary">
            <Loader2 size={12} className="animate-spin" />
            {t('boq.ouvrage_loading_elements', { defaultValue: 'Loading the section elements' })}
          </div>
        ) : (
          <ul className="flex max-h-56 flex-col gap-0.5 overflow-y-auto" data-testid="section-elements-list">
            {elements.map((el) => (
              <li key={el.id} className="flex flex-col gap-1">
                <div className="flex items-center gap-2">
                  <span className="flex-1 truncate" title={el.stable_id || el.id}>
                    {el.name || el.element_type || el.id}
                  </span>
                  <span className="shrink-0 text-content-tertiary">{el.element_type}</span>
                  {!readOnly && (
                    <button
                      type="button"
                      onClick={() => setConfirming(el.id)}
                      className="shrink-0 rounded p-0.5 text-content-tertiary hover:bg-semantic-error-bg hover:text-semantic-error"
                      title={t('boq.ouvrage_remove_element', { defaultValue: 'Remove from the section' })}
                      aria-label={t('boq.ouvrage_remove_element', { defaultValue: 'Remove from the section' })}
                    >
                      <Trash2 size={11} />
                    </button>
                  )}
                </div>
                {confirming === el.id &&
                  confirmRow(
                    el.id,
                    t('boq.ouvrage_remove_one_question', {
                      defaultValue: 'Remove {{name}}? Lines under the section lose its quantity on the next apply.',
                      name: el.name || el.element_type || el.id,
                    }),
                  )}
              </li>
            ))}
          </ul>
        )}
        {confirming === 'all' &&
          confirmRow(
            'all',
            t('boq.ouvrage_remove_all_question', {
              defaultValue: 'Remove all {{n}} elements from the section? Lines that take their quantity from it will warn.',
              n: elementIds.length,
            }),
          )}
        {error && <div className="text-semantic-error">{error}</div>}
        {!readOnly && (
          <div className="flex gap-2">
            {onAddFromModel && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onAddFromModel();
                }}
                className="inline-flex flex-1 items-center justify-center gap-1 rounded border border-oe-blue/60 px-2 py-1 text-oe-blue hover:bg-oe-blue-subtle"
                data-testid="section-elements-add"
              >
                <Plus size={11} />
                {t('boq.ouvrage_add_from_model', { defaultValue: 'Add from the model' })}
              </button>
            )}
            <button
              type="button"
              onClick={() => setConfirming('all')}
              className="inline-flex items-center justify-center gap-1 rounded px-2 py-1 text-content-tertiary hover:text-semantic-error"
              data-testid="section-elements-remove-all"
            >
              <Trash2 size={11} />
              {t('boq.ouvrage_remove_all', { defaultValue: 'Remove all' })}
            </button>
          </div>
        )}
      </div>
    </AnchoredPopover>
  );
}

/** The section header chip: element count, warning triangle when a line under it left elements out. */
export function SectionBimChip({
  count,
  warnings,
  onOpen,
}: {
  count: number;
  warnings: number;
  onOpen: (rect: DOMRect) => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLButtonElement>(null);
  const title =
    warnings > 0
      ? t('boq.ouvrage_section_chip_warn', {
          defaultValue: '{{n}} model element(s); {{w}} line(s) below left elements out of their quantity',
          n: count,
          w: warnings,
        })
      : t('boq.ouvrage_section_chip', {
          defaultValue: '{{n}} model element(s): lines below can take their quantity from them',
          n: count,
        });
  return (
    <button
      ref={ref}
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        if (ref.current) onOpen(ref.current.getBoundingClientRect());
      }}
      className="shrink-0 inline-flex items-center gap-1 h-5 px-1.5 rounded text-2xs font-semibold normal-case tracking-normal
                 bg-semantic-success-bg text-semantic-success hover:ring-1 hover:ring-semantic-success transition-colors"
      title={title}
      aria-label={title}
      data-testid="section-bim-chip"
    >
      <Boxes size={11} />
      <span className="tabular-nums">{count}</span>
      {warnings > 0 && <AlertTriangle size={11} className="text-semantic-warning" />}
    </button>
  );
}
