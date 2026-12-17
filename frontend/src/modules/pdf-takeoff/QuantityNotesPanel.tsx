// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Quantities written on the drawing": lists every `<number> <unit>` note the
 * server found on the sheets, next to the shape drawn near it (if any). Nothing
 * is inserted until the estimator ticks rows and confirms.
 */
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { X } from 'lucide-react';
import clsx from 'clsx';
import { apiGet, apiPost } from '../../shared/lib/api';
import { fmtFixed } from '../../shared/lib/formatters';
import { boqApi, type BOQ, type Position } from '../../features/boq/api';
import {
  nearestDrawn,
  nextNoteOrdinal,
  noteKey,
  notePositionMetadata,
  type DrawnShape,
  type QuantityNote,
  type QuantityNotesResponse,
} from '../../features/takeoff/lib/quantity-notes';

export interface QuantityNotesPanelProps {
  documentId: string | null;
  projectId: string | null;
  defaultBoqId?: string;
  currentPage: number;
  shapes: readonly DrawnShape[];
  onZoom: (note: QuantityNote) => void;
  onAddMeasurements: (notes: QuantityNote[]) => void;
  onClose: () => void;
  addToast: (t: { type: 'success' | 'error' | 'info' | 'warning'; title: string; message?: string }) => void;
}

export function QuantityNotesPanel({
  documentId,
  projectId,
  defaultBoqId,
  currentPage,
  shapes,
  onZoom,
  onAddMeasurements,
  onClose,
  addToast,
}: QuantityNotesPanelProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [onlyThisPage, setOnlyThisPage] = useState(false);
  const [boqId, setBoqId] = useState(defaultBoqId ?? '');
  const [busy, setBusy] = useState(false);

  const notesQuery = useQuery({
    queryKey: ['takeoff-quantity-notes', documentId],
    queryFn: () => apiGet<QuantityNotesResponse>(`/v1/takeoff/documents/${documentId}/quantity-notes/`),
    enabled: Boolean(documentId),
    staleTime: Infinity,
  });
  const boqsQuery = useQuery({
    queryKey: ['takeoff-quantity-notes-boqs', projectId],
    queryFn: () => boqApi.list(projectId!),
    enabled: Boolean(projectId),
  });
  useEffect(() => {
    if (!boqId && boqsQuery.data?.length) setBoqId(boqsQuery.data[0]!.id);
  }, [boqId, boqsQuery.data]);

  const notes = useMemo(() => {
    const all = (notesQuery.data?.pages ?? []).flatMap((p) => p.notes);
    return onlyThisPage ? all.filter((n) => n.page === currentPage) : all;
  }, [notesQuery.data, onlyThisPage, currentPage]);

  const chosen = notes.filter((n) => selected.has(noteKey(n)));
  const toggle = (n: QuantityNote) =>
    setSelected((prev) => {
      const next = new Set(prev);
      const k = noteKey(n);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  const allChosen = notes.length > 0 && chosen.length === notes.length;

  const addMeasurements = () => {
    onAddMeasurements(chosen);
    setSelected(new Set());
  };

  const addToBoq = async () => {
    if (!boqId || !documentId || chosen.length === 0) return;
    setBusy(true);
    try {
      const boq = await apiGet<{ positions: Position[] }>(`/v1/boq/boqs/${boqId}`);
      const ordinals = (boq.positions ?? []).map((p) => p.ordinal);
      for (const [i, n] of chosen.entries()) {
        await apiPost(`/v1/boq/boqs/${boqId}/positions/`, {
          boq_id: boqId,
          ordinal: nextNoteOrdinal(ordinals, i),
          description: n.description || n.text,
          unit: n.unit,
          quantity: n.quantity,
          unit_rate: 0,
          source: 'takeoff',
          confidence: n.confidence,
          metadata: notePositionMetadata(n, documentId),
        });
      }
      queryClient.invalidateQueries({ queryKey: ['boq', boqId] });
      queryClient.invalidateQueries({ queryKey: ['all-boqs'] });
      addToast({
        type: 'success',
        title: t('takeoff_notes.added_boq', { defaultValue: 'Added to the BOQ: {{count}}', count: chosen.length }),
      });
      setSelected(new Set());
    } catch (err) {
      addToast({
        type: 'error',
        title: t('takeoff_notes.add_failed', { defaultValue: 'Could not add the positions' }),
        message: err instanceof Error ? err.message : undefined,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="absolute top-2 right-2 z-20 w-[340px] max-h-[calc(100%-1rem)] flex flex-col rounded-lg border border-border bg-surface-primary/95 backdrop-blur-sm shadow-lg"
      data-testid="quantity-notes-panel"
    >
      <div className="flex items-center justify-between px-3 py-2 border-b border-border-light">
        <span className="text-sm font-semibold text-content-primary">
          {t('takeoff_notes.title', { defaultValue: 'Quantities written on the drawing' })}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="p-0.5 text-content-tertiary hover:text-content-primary"
          aria-label={t('common.close', { defaultValue: 'Close' })}
        >
          <X size={14} />
        </button>
      </div>
      <p className="px-3 pt-2 text-xs text-content-secondary">
        {t('takeoff_notes.hint', {
          defaultValue: 'Figures the designer printed on the sheets. Tick the ones to use; nothing is added until you confirm.',
        })}
      </p>
      <div className="flex items-center gap-3 px-3 py-1.5 text-xs text-content-secondary">
        <label className="inline-flex items-center gap-1">
          <input
            type="checkbox"
            checked={allChosen}
            onChange={() => setSelected(allChosen ? new Set() : new Set(notes.map(noteKey)))}
            disabled={notes.length === 0}
          />
          {t('takeoff_notes.select_all', { defaultValue: 'Select all' })}
        </label>
        <label className="inline-flex items-center gap-1">
          <input type="checkbox" checked={onlyThisPage} onChange={(e) => setOnlyThisPage(e.target.checked)} />
          {t('takeoff_notes.only_this_page', { defaultValue: 'This page only' })}
        </label>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto px-1">
        {!documentId && (
          <p className="px-2 py-3 text-xs text-content-tertiary">
            {t('takeoff_notes.needs_upload', { defaultValue: 'Save the drawing to a project to read its notes.' })}
          </p>
        )}
        {notesQuery.isLoading && (
          <p className="px-2 py-3 text-xs text-content-tertiary">
            {t('takeoff_notes.loading', { defaultValue: 'Reading the drawing text...' })}
          </p>
        )}
        {notesQuery.isError && (
          <p className="px-2 py-3 text-xs text-semantic-error">
            {t('takeoff_notes.load_failed', { defaultValue: 'Could not read the drawing text.' })}
          </p>
        )}
        {documentId && notesQuery.isSuccess && notes.length === 0 && (
          <p className="px-2 py-3 text-xs text-content-tertiary">
            {t('takeoff_notes.none', { defaultValue: 'No quantities with a unit were found in the drawing text.' })}
          </p>
        )}
        <ul className="divide-y divide-border-light">
          {notes.map((n) => {
            const k = noteKey(n);
            const match = nearestDrawn(n, shapes);
            return (
              <li key={k} className="flex items-start gap-2 px-2 py-1.5 hover:bg-surface-secondary/60">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={selected.has(k)}
                  onChange={() => toggle(n)}
                  aria-label={n.description || n.text}
                />
                <button
                  type="button"
                  onClick={() => onZoom(n)}
                  className="flex-1 min-w-0 text-left"
                  title={t('takeoff_notes.zoom_hint', { defaultValue: 'Show on the drawing' })}
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="truncate text-xs text-content-primary">
                      {n.description || t('takeoff_notes.no_description', { defaultValue: '(no label)' })}
                    </span>
                    <span className="shrink-0 font-mono text-xs text-content-primary">{n.text}</span>
                  </span>
                  <span className="flex items-center gap-2 text-2xs text-content-tertiary">
                    <span>{t('takeoff_notes.page', { defaultValue: 'Page {{page}}', page: n.page })}</span>
                    <span>{Math.round(n.confidence * 100)} %</span>
                    {match && (
                      <span
                        className={clsx(
                          'font-mono',
                          match.comparison.flagged ? 'text-semantic-warning' : 'text-semantic-success',
                        )}
                      >
                        {t('takeoff_notes.drawn_vs', {
                          defaultValue: 'Drawn {{value}} ({{diff}} %)',
                          value: fmtFixed(match.drawnInNoteUnit, match.drawnInNoteUnit >= 100 ? 0 : 1),
                          diff: `${match.comparison.diffPct >= 0 ? '+' : ''}${fmtFixed(match.comparison.diffPct, 1)}`,
                        })}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>

      <div className="flex flex-col gap-1.5 border-t border-border-light px-3 py-2">
        <button
          type="button"
          onClick={addMeasurements}
          disabled={chosen.length === 0}
          className="rounded-md bg-oe-blue px-2 py-1 text-xs font-medium text-white disabled:opacity-40"
        >
          {t('takeoff_notes.add_measurements', { defaultValue: 'Add as measurements ({{count}})', count: chosen.length })}
        </button>
        <div className="flex items-center gap-1.5">
          <select
            value={boqId}
            onChange={(e) => setBoqId(e.target.value)}
            className="min-w-0 flex-1 rounded-md border border-border bg-surface-primary px-1.5 py-1 text-xs"
            aria-label={t('takeoff_notes.boq', { defaultValue: 'BOQ' })}
            disabled={!projectId}
          >
            {(boqsQuery.data ?? []).map((b: BOQ) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => void addToBoq()}
            disabled={chosen.length === 0 || !boqId || !documentId || busy}
            className="shrink-0 rounded-md border border-border px-2 py-1 text-xs font-medium text-content-primary disabled:opacity-40"
          >
            {t('takeoff_notes.add_boq', { defaultValue: 'Add to BOQ' })}
          </button>
        </div>
      </div>
    </div>
  );
}
