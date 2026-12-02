// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Timeline of dated site walks with the plan form and the walk KPIs (photo archive "Walks" tab).

import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtNumber } from '@/shared/lib/formatters';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Footprints, Loader2, Plus, Repeat } from 'lucide-react';
import { Badge, Button, Card, EmptyState, ErrorState, Input, StatCard } from '@/shared/ui';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { getErrorMessage } from '@/shared/lib/api';
import { fetchPlanRoomDrawingList } from '@/features/plan-room/api';
import { useToastStore } from '@/stores/useToastStore';
import { groupWalksByWeek, todayIso } from '../walkModel';
import { createWalk, fetchWalkKpis, listWalks, walksKeys, type SiteWalk, type WalkStatus } from '../walksApi';

const STATUS_VARIANT: Record<WalkStatus, 'neutral' | 'blue' | 'success'> = {
  planned: 'neutral',
  in_progress: 'blue',
  completed: 'success',
};

function WalkForm({ projectId, onDone }: { projectId: string; onDone: (walk: SiteWalk) => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [title, setTitle] = useState('');
  const [date, setDate] = useState(todayIso());
  const [documentId, setDocumentId] = useState('');
  const [planLevel, setPlanLevel] = useState('');
  const [zone, setZone] = useState('');
  const drawings = useQuery({
    queryKey: ['plan-room', 'drawings', projectId],
    queryFn: () => fetchPlanRoomDrawingList(projectId),
  });
  const create = useMutation({
    mutationFn: () =>
      createWalk({
        project_id: projectId,
        title: title.trim(),
        walk_date: date,
        document_id: documentId || null,
        plan_level: planLevel.trim() || null,
        zone: zone.trim() || null,
      }),
    onSuccess: onDone,
    onError: (e) => addToast({ type: 'error', title: t('photoArchive.walks.create_failed', { defaultValue: 'Could not create the walk' }), message: getErrorMessage(e) }),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (title.trim() && date) create.mutate();
  };
  return (
    <Card className="p-4">
      <form onSubmit={submit} className="grid grid-cols-1 gap-3 md:grid-cols-5 md:items-end" data-testid="site-walk-form">
        <Input
          label={t('photoArchive.walks.title_label', { defaultValue: 'Walk name' })}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder={t('photoArchive.walks.title_placeholder', { defaultValue: 'Level 2 weekly walk' })}
          required
          maxLength={200}
        />
        <Input
          type="date"
          label={t('photoArchive.walks.date_label', { defaultValue: 'Date' })}
          value={date}
          onChange={(e) => setDate(e.target.value)}
          required
        />
        <label className="flex flex-col gap-1 text-sm text-content-secondary">
          {t('photoArchive.walks.sheet_label', { defaultValue: 'Drawing sheet' })}
          <select
            value={documentId}
            onChange={(e) => setDocumentId(e.target.value)}
            className="h-10 rounded-lg border border-border bg-surface-primary px-2 text-sm text-content-primary"
          >
            <option value="">{t('photoArchive.walks.no_sheet', { defaultValue: 'No sheet (plan level only)' })}</option>
            {(drawings.data?.items ?? []).map((d) => (
              <option key={d.id} value={d.id}>
                {[d.drawing_number, d.filename].filter(Boolean).join(' · ')}
              </option>
            ))}
          </select>
        </label>
        <Input
          label={t('photoArchive.walks.level_label', { defaultValue: 'Plan level' })}
          value={planLevel}
          onChange={(e) => setPlanLevel(e.target.value)}
          maxLength={128}
        />
        <div className="flex gap-2">
          <Input
            label={t('photoArchive.walks.zone_label', { defaultValue: 'Zone' })}
            value={zone}
            onChange={(e) => setZone(e.target.value)}
            maxLength={128}
          />
          <Button type="submit" variant="primary" className="self-end" disabled={create.isPending || !title.trim()}>
            {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <Plus className="h-4 w-4" aria-hidden />}
            {t('photoArchive.walks.plan', { defaultValue: 'Plan walk' })}
          </Button>
        </div>
      </form>
    </Card>
  );
}

export function SiteWalksPanel({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const walks = useQuery({ queryKey: walksKeys.list(projectId), queryFn: () => listWalks(projectId) });
  const kpis = useQuery({ queryKey: walksKeys.kpis(projectId), queryFn: () => fetchWalkKpis(projectId) });

  const onCreated = (walk: SiteWalk) => {
    qc.invalidateQueries({ queryKey: walksKeys.list(projectId) });
    navigate(`/photos/walks/${walk.id}`);
  };

  return (
    <div className="space-y-4" data-testid="site-walks-panel">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatCard
          label={t('photoArchive.walks.kpi_per_week', { defaultValue: 'Walks per week' })}
          value={kpis.data ? fmtNumber(kpis.data.walks_per_week, 1) : '-'}
          sub={t('photoArchive.walks.kpi_weeks', { defaultValue: 'last {{count}} weeks', count: kpis.data?.weeks ?? 8 })}
          icon={Footprints}
        />
        <StatCard
          label={t('photoArchive.walks.kpi_walks', { defaultValue: 'Walks in period' })}
          value={kpis.data?.walks_in_period ?? '-'}
        />
        <StatCard
          label={t('photoArchive.walks.kpi_captured', { defaultValue: 'Points captured' })}
          value={kpis.data?.points_captured ?? '-'}
        />
        <StatCard
          label={t('photoArchive.walks.kpi_issues', { defaultValue: 'Issues raised from walks' })}
          value={kpis.data?.issues_raised ?? '-'}
        />
      </div>

      <div className="flex justify-end">
        <Button variant={showForm ? 'ghost' : 'primary'} onClick={() => setShowForm((v) => !v)} data-testid="site-walk-new">
          <Plus className="h-4 w-4" aria-hidden />
          {t('photoArchive.walks.new', { defaultValue: 'New walk' })}
        </Button>
      </div>
      {showForm && <WalkForm projectId={projectId} onDone={onCreated} />}

      {walks.isLoading ? (
        <Loader2 className="mx-auto h-6 w-6 animate-spin text-content-tertiary" aria-hidden />
      ) : walks.isError ? (
        <ErrorState title={t('photoArchive.load_failed')} hint={getErrorMessage(walks.error)} onRetry={() => walks.refetch()} />
      ) : (walks.data ?? []).length === 0 ? (
        <EmptyState
          icon={<Footprints className="h-8 w-8" />}
          title={t('photoArchive.walks.empty_title', { defaultValue: 'No site walks yet' })}
          description={t('photoArchive.walks.empty_body', {
            defaultValue: 'Plan a route of 360 capture points on a drawing, walk it on site and repeat it every week to compare progress.',
          })}
          action={{ label: t('photoArchive.walks.new', { defaultValue: 'New walk' }), onClick: () => setShowForm(true) }}
        />
      ) : (
        <ol className="space-y-4">
          {groupWalksByWeek(walks.data ?? []).map((group) => (
            <li key={group.week} className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-content-tertiary">
                {t('photoArchive.walks.week_of', { defaultValue: 'Week of' })} <DateDisplay value={group.week} />
              </h3>
              <ul className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
                {group.walks.map((w) => (
                  <li key={w.id}>
                    <button
                      type="button"
                      onClick={() => navigate(`/photos/walks/${w.id}`)}
                      className="w-full rounded-lg border border-border-light bg-surface-primary p-3 text-left transition-colors hover:border-oe-blue"
                      data-testid="site-walk-card"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="font-medium text-content-primary">{w.title}</span>
                        <Badge variant={STATUS_VARIANT[w.status] ?? 'neutral'} size="sm">
                          {t(`photoArchive.walks.status.${w.status}`, { defaultValue: w.status })}
                        </Badge>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-content-secondary">
                        <DateDisplay value={w.walk_date} />
                        <span>
                          {t('photoArchive.walks.captured_of', {
                            defaultValue: '{{captured}} of {{total}} points',
                            captured: w.captured_count,
                            total: w.point_count,
                          })}
                        </span>
                        {w.issue_count > 0 && (
                          <span>{t('photoArchive.walks.issue_count', { defaultValue: '{{count}} issues', count: w.issue_count })}</span>
                        )}
                        {w.repeat_count > 1 && (
                          <span className="inline-flex items-center gap-1">
                            <Repeat className="h-3 w-3" aria-hidden />
                            {t('photoArchive.walks.repeats', { defaultValue: '{{count}} dates', count: w.repeat_count })}
                          </span>
                        )}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
