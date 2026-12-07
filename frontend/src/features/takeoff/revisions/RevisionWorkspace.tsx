import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { Columns2, GitCompare, Layers, SplitSquareHorizontal, X } from 'lucide-react';
import { ErrorState, Skeleton } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { revisionsApi, type MeasurementChange, type PairBody } from './api';
import { ChangesPanel } from './ChangesPanel';
import { DeltaLedger } from './DeltaLedger';
import { RevisionCompare, type CompareMode } from './RevisionCompare';
import { RevisionTimeline } from './RevisionTimeline';

interface Props {
  open: boolean;
  onClose: () => void;
  projectId: string;
  fromId: string;
  toId: string;
  fromLabel?: string;
  toLabel?: string;
}

type Side = 'changes' | 'ledger';

/** Full-screen revision workspace: timeline on the left, the sheets in the middle, changes and ledger on the right. */
export function RevisionWorkspace({ open, onClose, projectId, fromId: initialFrom, toId: initialTo, fromLabel, toLabel }: Props) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const qc = useQueryClient();
  const [pair, setPair] = useState({ from: initialFrom, to: initialTo });
  const [mode, setMode] = useState<CompareMode>('overlay');
  const [side, setSide] = useState<Side>('changes');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ region: number[]; nonce: number } | null>(null);
  const [showMeasurements, setShowMeasurements] = useState(true);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => setPair({ from: initialFrom, to: initialTo }), [initialFrom, initialTo]);
  useEffect(() => {
    setPage(1);
    setSelected(null);
  }, [pair.from, pair.to]);
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    root.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
      prev?.focus?.();
    };
  }, [open, onClose]);

  const body: PairBody = useMemo(() => ({ projectId, fromId: pair.from, toId: pair.to }), [projectId, pair]);
  const valid = !!pair.from && !!pair.to && pair.from !== pair.to;
  const analysis = useQuery({
    queryKey: ['takeoff-revisions', 'analyze', projectId, pair.from, pair.to],
    queryFn: () => revisionsApi.analyze(body),
    enabled: open && valid,
    staleTime: 5 * 60_000,
  });
  const carry = useMutation({
    mutationFn: () => revisionsApi.carryWithChecks(body),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ['takeoff-compare'] });
      void qc.invalidateQueries({ queryKey: ['takeoff-revisions'] });
      addToast(
        {
          type: r.carried > 0 ? 'success' : 'info',
          title: t('takeoff_revisions.carried', { defaultValue: '{{n}} measurements carried to review', n: r.carried }),
          message:
            r.remeasure_ids.length > 0
              ? t('takeoff_revisions.carried_remeasure', { defaultValue: '{{n}} were not copied: measure them again.', n: r.remeasure_ids.length })
              : undefined,
        },
        { duration: 8000 },
      );
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });

  const sheets = analysis.data?.pages ?? [];
  const sheet = sheets.find((s) => s.old === page) ?? sheets[0];
  const pageChanges: MeasurementChange[] = useMemo(
    () => (analysis.data?.changes ?? []).filter((c) => c.page_old === (sheet?.old ?? 1)),
    [analysis.data, sheet],
  );

  if (!open) return null;
  const modes: { id: CompareMode; label: string; icon: typeof Layers }[] = [
    { id: 'overlay', label: t('takeoff_revisions.mode_overlay', { defaultValue: 'Changes' }), icon: Layers },
    { id: 'slip', label: t('takeoff_revisions.mode_slip', { defaultValue: 'Slip-sheet' }), icon: SplitSquareHorizontal },
    { id: 'side', label: t('takeoff_revisions.mode_side', { defaultValue: 'Side by side' }), icon: Columns2 },
  ];
  const stateDot = (s: string) => (s === 'changed' ? 'bg-semantic-warning' : s === 'identical' ? 'bg-semantic-success' : s === 'missing' ? 'bg-semantic-error' : 'bg-content-tertiary');

  return createPortal(
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label={t('takeoff_revisions.title', { defaultValue: 'Revision workspace' })}
      tabIndex={-1}
      className="fixed inset-0 z-[60] flex flex-col bg-surface-primary outline-none"
    >
      <header className="flex h-14 shrink-0 items-center gap-2 border-b sm:gap-3 border-border-light px-4">
        <GitCompare size={18} className="text-oe-blue" aria-hidden="true" />
        <h2 className="hidden text-sm font-semibold text-content-primary sm:block">{t('takeoff_revisions.title', { defaultValue: 'Revision workspace' })}</h2>
        <div role="radiogroup" aria-label={t('takeoff_revisions.mode', { defaultValue: 'View' })} className="inline-flex rounded-lg sm:ms-4 bg-surface-secondary p-0.5">
          {modes.map((m) => (
            <button
              key={m.id}
              type="button"
              role="radio"
              aria-checked={mode === m.id}
              onClick={() => setMode(m.id)}
              className={clsx(
                'inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-oe-blue',
                mode === m.id ? 'bg-surface-elevated text-content-primary shadow-sm' : 'text-content-tertiary hover:text-content-primary',
              )}
            >
              <m.icon size={13} aria-hidden="true" />
              <span className="hidden sm:inline">{m.label}</span>
              <span className="sr-only sm:hidden">{m.label}</span>
            </button>
          ))}
        </div>
        <label className="ms-2 flex items-center gap-2 text-xs text-content-secondary">
          <input type="checkbox" checked={showMeasurements} onChange={(e) => setShowMeasurements(e.target.checked)} className="h-3.5 w-3.5 rounded accent-oe-blue" />
          <span className="hidden sm:inline">{t('takeoff_revisions.show_measurements', { defaultValue: 'Measurements' })}</span>
          <span className="sr-only sm:hidden">{t('takeoff_revisions.show_measurements', { defaultValue: 'Measurements' })}</span>
        </label>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('common.close', { defaultValue: 'Close' })}
          className="ms-auto rounded-lg p-2 text-content-tertiary outline-none hover:bg-surface-secondary hover:text-content-primary focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <X size={16} aria-hidden="true" />
        </button>
      </header>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <aside className="max-h-48 shrink-0 overflow-y-auto border-b border-border-light lg:max-h-none lg:w-72 lg:border-b-0 lg:border-e">
          <RevisionTimeline projectId={projectId} fromId={pair.from} toId={pair.to} onPick={(f, tt) => setPair({ from: f, to: tt })} />
        </aside>

        <main className="flex min-h-[320px] min-w-0 flex-1 flex-col p-3">
          {!valid ? (
            <p className="m-auto max-w-sm text-center text-sm text-content-tertiary">
              {t('takeoff_revisions.pick_two', { defaultValue: 'Pick a version in the timeline to compare it with the one before.' })}
            </p>
          ) : analysis.isLoading ? (
            <div className="flex-1 space-y-3" role="status" aria-busy="true" aria-label={t('takeoff_revisions.analyzing', { defaultValue: 'Comparing the linework' })}>
              <Skeleton className="h-9 w-64" />
              <Skeleton className="h-full min-h-[240px] w-full" />
            </div>
          ) : analysis.isError || !analysis.data ? (
            <ErrorState title={t('takeoff_revisions.analyze_error', { defaultValue: 'The revisions could not be compared' })} hint={analysis.error ? getErrorMessage(analysis.error) : undefined} onRetry={() => void analysis.refetch()} />
          ) : (
            <>
              <div className="mb-2 flex items-center gap-1 overflow-x-auto" role="tablist" aria-label={t('takeoff_revisions.sheets', { defaultValue: 'Sheets' })}>
                {sheets.map((s) => (
                  <button
                    key={s.old}
                    type="button"
                    role="tab"
                    aria-selected={s.old === (sheet?.old ?? 1)}
                    onClick={() => setPage(s.old)}
                    className={clsx(
                      'inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1 text-xs outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
                      s.old === (sheet?.old ?? 1) ? 'bg-surface-secondary font-medium text-content-primary' : 'text-content-tertiary hover:text-content-primary',
                    )}
                  >
                    <span aria-hidden="true" className={clsx('h-1.5 w-1.5 rounded-full', stateDot(s.state))} />
                    {t('takeoff_revisions.sheet_n', { defaultValue: 'Sheet {{n}}', n: s.old })}
                    {s.state === 'identical' && <span className="text-2xs text-content-tertiary">{t('takeoff_revisions.same', { defaultValue: 'same' })}</span>}
                  </button>
                ))}
              </div>
              <div className="min-h-0 flex-1">
                {sheet && (
                  <RevisionCompare
                    body={body}
                    sheet={sheet}
                    changes={pageChanges}
                    mode={mode}
                    selectedId={selected}
                    focus={focus}
                    showMeasurements={showMeasurements}
                    fromLabel={fromLabel ?? t('takeoff_revisions.before', { defaultValue: 'Before' })}
                    toLabel={toLabel ?? t('takeoff_revisions.after', { defaultValue: 'After' })}
                  />
                )}
              </div>
              <Legend />
            </>
          )}
        </main>

        <aside className="flex max-h-[45vh] min-h-0 shrink-0 flex-col border-t border-border-light lg:max-h-none lg:w-96 lg:border-s lg:border-t-0">
          <div role="tablist" className="flex shrink-0 gap-1 border-b border-border-light px-3 pt-2">
            {(['changes', 'ledger'] as Side[]).map((k) => (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={side === k}
                onClick={() => setSide(k)}
                className={clsx(
                  '-mb-px border-b-2 px-3 py-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
                  side === k ? 'border-oe-blue text-content-primary' : 'border-transparent text-content-tertiary hover:text-content-primary',
                )}
              >
                {k === 'changes' ? t('takeoff_revisions.tab_changes', { defaultValue: 'Measurements' }) : t('takeoff_revisions.tab_ledger', { defaultValue: 'Delta ledger' })}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {!valid ? null : side === 'ledger' ? (
              <DeltaLedger body={body} />
            ) : analysis.data ? (
              <ChangesPanel
                analysis={analysis.data}
                selectedId={selected}
                carrying={carry.isPending}
                onCarry={() => carry.mutate()}
                onSelect={(c, region) => {
                  setSelected(c.measurement_id);
                  setPage(c.page_old);
                  if (region) setFocus({ region, nonce: Date.now() });
                }}
              />
            ) : null}
          </div>
        </aside>
      </div>
    </div>,
    document.body,
  );
}

function Legend() {
  const { t } = useTranslation();
  const items = [
    { c: 'bg-semantic-error', l: t('takeoff_revisions.legend_removed', { defaultValue: 'Removed linework' }) },
    { c: 'bg-semantic-success', l: t('takeoff_revisions.legend_added', { defaultValue: 'Added linework' }) },
    { c: 'bg-semantic-warning', l: t('takeoff_revisions.legend_affected', { defaultValue: 'Measurement affected' }) },
    { c: 'bg-oe-blue', l: t('takeoff_revisions.legend_moved', { defaultValue: 'Measurement moved' }) },
  ];
  return (
    <ul className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 px-1 text-2xs text-content-tertiary" aria-label={t('takeoff_revisions.legend', { defaultValue: 'Legend' })}>
      {items.map((i) => (
        <li key={i.l} className="flex items-center gap-1.5">
          <span aria-hidden="true" className={clsx('h-2 w-4 rounded-sm', i.c)} />
          {i.l}
        </li>
      ))}
      <li className="ms-auto hidden md:block">{t('takeoff_revisions.keys', { defaultValue: 'Drag to pan, wheel to zoom, 0 to fit' })}</li>
    </ul>
  );
}
