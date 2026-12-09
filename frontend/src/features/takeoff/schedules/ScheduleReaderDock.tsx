// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Docked panel of the schedule reader, mounted beside the drawing. It is not modal: the sheet stays usable so a
 * click on a cell, a tag count or a proposal can highlight the evidence on the drawing right next to it.
 */

import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { AlertTriangle, Loader2, Maximize2, Minimize2, PanelRightClose, RefreshCw, Table2, X } from 'lucide-react';
import { Button, EmptyState, Skeleton, TabBar } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { scheduleApi, type ApplyBody, type OverrideBody } from './api';
import { ProposalsTab } from './ProposalsTab';
import { SchedulesTab } from './SchedulesTab';
import { SheetsTab } from './SheetsTab';
import type { Cite, ScheduleAnalysis } from './types';

type Tab = 'sheets' | 'schedules' | 'proposals';

export interface ScheduleReaderDockProps {
  documentId: string;
  projectId: string | null;
  currentPage: number;
  /** Jump the viewer to a 1-based page. */
  onGoToPage: (page: number) => void;
  /** Highlight evidence on the sheet (and move there). An empty list clears the highlight. */
  onCite: (cites: Cite[]) => void;
  /** Whether the person may change the reading and add to bills. Reading is always allowed. */
  canEdit?: boolean;
}

const key = (id: string) => ['takeoff-schedules', id] as const;

export function ScheduleReaderDock({ documentId, projectId, currentPage, onGoToPage, onCite, canEdit = true }: ScheduleReaderDockProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [wide, setWide] = useState(false);
  const [tab, setTab] = useState<Tab>('sheets');
  const [schedId, setSchedId] = useState<string | null>(null);

  const query = useQuery({ queryKey: key(documentId), queryFn: () => scheduleApi.get(documentId), enabled: open, staleTime: 30_000 });
  const analysis: ScheduleAnalysis | null = query.data && query.data.status === 'ready' ? query.data : null;
  const put = (data: ScheduleAnalysis) => qc.setQueryData(key(documentId), data);
  const fail = (e: unknown) =>
    toast({
      type: 'error',
      title: t('takeoff_schedules.failed', { defaultValue: 'The drawing could not be read' }),
      message: e instanceof Error ? e.message : undefined,
    });

  const analyze = useMutation({ mutationFn: () => scheduleApi.analyze(documentId), onSuccess: put, onError: fail });
  const override = useMutation({ mutationFn: (b: OverrideBody) => scheduleApi.override(documentId, b), onSuccess: put, onError: fail });
  const apply = useMutation({
    mutationFn: (b: ApplyBody) => scheduleApi.apply(documentId, b),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: key(documentId) });
      void qc.invalidateQueries({ queryKey: ['boq'] });
      toast({
        type: r.skipped.length ? 'warning' : 'success',
        title: t('takeoff_schedules.added', { defaultValue: 'Added to the bill: {{n}}', n: r.created.length }),
        message: r.skipped.length
          ? t('takeoff_schedules.skipped', { defaultValue: 'Skipped: {{n}}', n: r.skipped.length })
          : undefined,
      });
    },
    onError: fail,
  });

  // Leaving the panel must not leave a stale highlight on the sheet.
  useEffect(() => { if (!open) onCite([]); }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const goTo = useCallback((p: number) => onGoToPage(p), [onGoToPage]);

  const running = analyze.isPending;
  const counts = analysis
    ? { sheets: analysis.sheets.length, schedules: analysis.schedules.length, proposals: analysis.proposals.filter((p) => p.type !== 'note').length }
    : null;

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="flex h-10 w-full shrink-0 items-center gap-2 border-t border-border-light bg-surface-primary px-3 text-xs font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-oe-blue md:h-auto md:w-9 md:flex-col md:justify-start md:border-s md:border-t-0 md:px-0 md:pt-3"
        aria-label={t('takeoff_schedules.open', { defaultValue: 'Open schedules and sheets' })}
        title={t('takeoff_schedules.open', { defaultValue: 'Open schedules and sheets' })}
        data-testid="schedule-dock-open"
      >
        <Table2 size={18} aria-hidden="true" />
        <span className="md:sr-only">{t('takeoff_schedules.title', { defaultValue: 'Schedules and sheets' })}</span>
      </button>
    );
  }

  return (
    <aside
      className={clsx('flex h-[55%] w-full shrink-0 min-h-0 flex-col border-t border-border-light bg-surface-primary md:h-auto md:border-s md:border-t-0 ', wide ? 'md:w-[min(960px,72vw)]' : 'md:w-[400px]')}
      aria-label={t('takeoff_schedules.title', { defaultValue: 'Schedules and sheets' })}
      data-testid="schedule-dock"
    >
      <header className="flex shrink-0 items-center gap-2 border-b border-border-light px-3 py-2">
        <Table2 size={16} className="text-content-secondary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-sm font-semibold text-content-primary">
            {t('takeoff_schedules.title', { defaultValue: 'Schedules and sheets' })}
          </h2>
          {counts && (
            <p className="truncate text-2xs text-content-tertiary" data-testid="schedule-summary">
              {t('takeoff_schedules.summary', {
                defaultValue: 'Sheets {{sheets}} · tables {{schedules}} · proposals {{proposals}}',
                ...counts,
              })}
            </p>
          )}
        </div>
        {analysis && (
          <Button
            variant="ghost"
            size="sm"
            loading={running}
            disabled={running || override.isPending}
            onClick={() => analyze.mutate()}
            icon={<RefreshCw size={14} />}
            aria-label={t('takeoff_schedules.reread', { defaultValue: 'Read again' })}
            title={t('takeoff_schedules.reread', { defaultValue: 'Read again' })}
          />
        )}
        <Button
          variant="ghost"
          size="sm"
          className="hidden md:inline-flex"
          onClick={() => setWide((w) => !w)}
          icon={wide ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
          aria-pressed={wide}
          aria-label={wide ? t('takeoff_schedules.narrow', { defaultValue: 'Narrow panel' }) : t('takeoff_schedules.widen', { defaultValue: 'Widen panel' })}
          title={wide ? t('takeoff_schedules.narrow', { defaultValue: 'Narrow panel' }) : t('takeoff_schedules.widen', { defaultValue: 'Widen panel' })}
          data-testid="schedule-dock-wide"
        />
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setOpen(false)}
          icon={<X size={14} />}
          aria-label={t('common.close', { defaultValue: 'Close' })}
        />
      </header>

      {query.isLoading ? (
        <div className="space-y-3 p-4" aria-busy="true" role="status" aria-label={t('takeoff_schedules.loading', { defaultValue: 'Loading' })}>
          <Skeleton className="h-8 w-full" />
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : query.isError ? (
        <div className="p-4" role="alert">
          <p className="flex items-center gap-2 text-sm text-semantic-error">
            <AlertTriangle size={16} aria-hidden="true" />
            {t('takeoff_schedules.load_failed', { defaultValue: 'The reading could not be loaded.' })}
          </p>
          <Button className="mt-3" variant="secondary" size="sm" onClick={() => void query.refetch()}>
            {t('common.retry', { defaultValue: 'Try again' })}
          </Button>
        </div>
      ) : running && !analysis ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center" role="status" aria-live="polite" data-testid="schedule-running">
          <Loader2 size={22} className="animate-spin text-oe-blue motion-reduce:animate-none" aria-hidden="true" />
          <p className="text-sm text-content-primary">{t('takeoff_schedules.reading', { defaultValue: 'Reading the drawing set' })}</p>
          <p className="max-w-64 text-xs text-content-tertiary">
            {t('takeoff_schedules.reading_hint', { defaultValue: 'Large sets take a minute. You can keep measuring.' })}
          </p>
        </div>
      ) : !analysis ? (
        <EmptyState
          icon={<PanelRightClose size={28} />}
          title={t('takeoff_schedules.empty_title', { defaultValue: 'Read the schedules in this set' })}
          description={t('takeoff_schedules.empty_desc', {
            defaultValue: 'Finds door, window, finish and room schedules, counts their tags on the plans and proposes bill positions. Nothing is added until you confirm.',
          })}
          action={<Button onClick={() => analyze.mutate()} data-testid="schedule-analyze">{t('takeoff_schedules.analyze', { defaultValue: 'Read drawing set' })}</Button>}
        />
      ) : (
        <>
          <div className="shrink-0 px-3 pt-2">
            <TabBar
              ariaLabel={t('takeoff_schedules.title', { defaultValue: 'Schedules and sheets' })}
              activeId={tab}
              onChange={setTab}
              size="sm"
              fullWidth
              tabs={[
                { id: 'sheets', label: t('takeoff_schedules.tab_sheets', { defaultValue: 'Sheets' }), badge: counts?.sheets },
                { id: 'schedules', label: t('takeoff_schedules.tab_tables', { defaultValue: 'Tables' }), badge: counts?.schedules },
                { id: 'proposals', label: t('takeoff_schedules.tab_proposals', { defaultValue: 'Proposals' }), badge: counts?.proposals },
              ]}
            />
          </div>
          <div className={clsx('flex min-h-0 flex-1 flex-col', (running || override.isPending) && 'opacity-80')}>
            {tab === 'sheets' && <SheetsTab analysis={analysis} currentPage={currentPage} onGoToPage={goTo} onCite={onCite} />}
            {tab === 'schedules' && (
              <SchedulesTab
                analysis={analysis}
                busy={running || override.isPending}
                canEdit={canEdit}
                focusId={schedId}
                onFocusChange={setSchedId}
                onGoToPage={goTo}
                onCite={onCite}
                onOverride={(b) => override.mutate(b)}
              />
            )}
            {tab === 'proposals' && (
              <ProposalsTab
                analysis={analysis}
                projectId={projectId}
                canApply={canEdit}
                applying={apply.isPending}
                onCite={onCite}
                onApply={(b) => apply.mutate(b)}
              />
            )}
          </div>
        </>
      )}
    </aside>
  );
}
