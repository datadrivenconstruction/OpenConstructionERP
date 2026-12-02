// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Locations and progress by zone.
 *
 * One project location tree (site > building > level > zone / room / grid area) shared by NCRs,
 * punch items, RFIs, inspections, as-builts, photos and progress. Progress is recorded per zone and
 * shown on the plan, in the model and as a planned-vs-actual table.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtFixed } from '@/shared/lib/formatters';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Gauge, MapPin, TrendingDown } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';

import {
  Breadcrumb,
  Card,
  DismissibleInfo,
  EmptyState,
  ErrorState,
  Input,
  KpiBand,
  PageHeader,
  Skeleton,
  TabBar,
} from '@/shared/ui';
import { fetchProjectList } from '@/shared/lib/projectList';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { getZoneSummary, upsertZonePlan, type ZoneSummaryRow } from './api';
import { statusLabel } from './legends';
import { useProjectLocations } from './LocationPicker';
import { LocationSetup } from './LocationSetup';
import { ZoneModelView } from './ZoneModelView';
import { ZonePlanView } from './ZonePlanView';
import { ZONE_STATUS_HEX, monthLabel } from './zoneMath';

type Tab = 'plan' | 'model' | 'table' | 'setup';
const TABS: Tab[] = ['plan', 'model', 'table', 'setup'];

function PlanCell({ row, projectId, period }: { row: ZoneSummaryRow; projectId: string; period: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [value, setValue] = useState(row.planned_pct != null ? String(row.planned_pct) : '');
  const commit = async () => {
    const pct = Number(value);
    if (value.trim() === '' || !Number.isFinite(pct) || pct < 0 || pct > 100 || pct === row.planned_pct) return;
    try {
      await upsertZonePlan({ project_id: projectId, location_id: row.location_id, period_label: period, planned_pct: pct });
      await queryClient.invalidateQueries({ queryKey: ['progress', 'zones', projectId] });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.plan_failed', { defaultValue: 'Could not save the plan' }),
        message: err instanceof Error ? err.message : '',
      });
    }
  };
  return (
    <Input
      type="number"
      min={0}
      max={100}
      step="1"
      className="h-7 w-20 text-right"
      aria-label={t('locations.col_planned', { defaultValue: 'Planned %' })}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => void commit()}
    />
  );
}

export function LocationsPage() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const activeProjectName = useProjectContextStore((s) => s.activeProjectName);
  const { data: projects = [] } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<{ id: string }[]>(),
    staleTime: 5 * 60_000,
  });
  const projectId = activeProjectId || projects[0]?.id || '';
  const tab = (TABS.includes(params.get('tab') as Tab) ? params.get('tab') : 'plan') as Tab;
  const [period, setPeriod] = useState(monthLabel);

  const locations = useProjectLocations(projectId);
  const summary = useQuery({
    queryKey: ['progress', 'zones', projectId, 'summary', period],
    queryFn: () => getZoneSummary(projectId, period.trim() || null),
    enabled: !!projectId,
    retry: false,
  });
  const rows = summary.data?.zones ?? [];
  const pathBy = useMemo(() => new Map((locations.data ?? []).map((l) => [l.id, l.path])), [locations.data]);

  const leaves = rows.filter((r) => r.is_leaf);
  const measured = leaves.filter((r) => r.actual_pct != null);
  const avg = measured.length ? measured.reduce((a, r) => a + (r.actual_pct ?? 0), 0) / measured.length : null;

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          ...(activeProjectId && activeProjectName
            ? [{ label: activeProjectName, to: `/projects/${activeProjectId}` }]
            : []),
          { label: t('progress.title', { defaultValue: 'Progress' }), to: '/progress' },
          { label: t('nav.progress_zones', { defaultValue: 'Progress by zone' }) },
        ]}
      />
      <PageHeader
        srTitle={t('nav.progress_zones', { defaultValue: 'Progress by zone' })}
        subtitle={t('locations.subtitle', {
          defaultValue:
            'One location tree for the whole project. Record progress per zone on the plan or in the model, and compare it with the plan.',
        })}
      />
      <DismissibleInfo
        storageKey="locations"
        title={t('locations.intro_title', { defaultValue: 'Where is the work, and how far has it got?' })}
      >
        {t('locations.intro_body', {
          defaultValue:
            'Set up the tree once, or import levels from the model storeys and zones from a takt plan. Lasso zones on the plan or select elements in the model to record progress with photos; the BOQ positions roll up from their zones.',
        })}
      </DismissibleInfo>

      {!projectId ? (
        <EmptyState title={t('locations.no_project', { defaultValue: 'Choose a project first' })} />
      ) : (
        <>
          <KpiBand
            columns={4}
            items={[
              {
                key: 'zones',
                label: t('locations.kpi_zones', { defaultValue: 'Zones' }),
                value: leaves.length,
                icon: MapPin,
              },
              {
                key: 'avg',
                label: t('locations.kpi_avg', { defaultValue: 'Average progress' }),
                value: avg != null ? `${fmtFixed(avg, 1)}%` : '—',
                icon: Gauge,
                tone: 'blue',
              },
              {
                key: 'behind',
                label: t('locations.kpi_behind', { defaultValue: 'Behind plan' }),
                value: leaves.filter((r) => r.behind_plan).length,
                icon: TrendingDown,
                tone: 'warning',
              },
              {
                key: 'issues',
                label: t('locations.kpi_issues', { defaultValue: 'Zones with open issues' }),
                value: leaves.filter((r) => r.open_issues > 0).length,
                icon: AlertTriangle,
                tone: 'danger',
              },
            ]}
          />

          <div className="flex flex-wrap items-center gap-3">
            <TabBar
              ariaLabel={t('locations.tabs', { defaultValue: 'Views' })}
              activeId={tab}
              onChange={(next) => setParams((p) => ({ ...Object.fromEntries(p), tab: next }), { replace: true })}
              tabs={[
                { id: 'plan', label: t('locations.tab_plan', { defaultValue: 'Plan' }) },
                { id: 'model', label: t('locations.tab_model', { defaultValue: '3D' }) },
                { id: 'table', label: t('locations.tab_table', { defaultValue: 'Table' }) },
                { id: 'setup', label: t('locations.tab_setup', { defaultValue: 'Locations' }) },
              ]}
            />
            {tab !== 'setup' && tab !== 'model' && (
              <label className="ml-auto flex items-center gap-2 text-xs text-content-secondary">
                {t('locations.period', { defaultValue: 'Plan period' })}
                <Input className="h-8 w-28" maxLength={20} value={period} onChange={(e) => setPeriod(e.target.value)} />
              </label>
            )}
          </div>

          {locations.isLoading || summary.isLoading ? (
            <Skeleton className="h-[420px] w-full" />
          ) : locations.isError || summary.isError ? (
            <ErrorState
              title={t('locations.load_failed', { defaultValue: 'Could not load locations' })}
              onRetry={() => {
                void locations.refetch();
                void summary.refetch();
              }}
            />
          ) : tab === 'plan' ? (
            <ZonePlanView projectId={projectId} locations={locations.data ?? []} rows={rows} />
          ) : tab === 'model' ? (
            <ZoneModelView projectId={projectId} />
          ) : tab === 'setup' ? (
            <LocationSetup projectId={projectId} locations={locations.data ?? []} />
          ) : rows.length === 0 ? (
            <EmptyState title={t('locations.empty', { defaultValue: 'No locations yet' })} />
          ) : (
            <Card className="overflow-x-auto p-0">
              <table className="w-full text-xs">
                <thead className="bg-surface-secondary/60 text-content-tertiary">
                  <tr>
                    <th className="px-3 py-2 text-left">{t('locations.col_location', { defaultValue: 'Location' })}</th>
                    <th className="px-3 py-2 text-left">{t('locations.col_status', { defaultValue: 'Status' })}</th>
                    <th className="px-3 py-2 text-right">{t('locations.col_actual', { defaultValue: 'Actual %' })}</th>
                    <th className="px-3 py-2 text-right">{t('locations.col_planned', { defaultValue: 'Planned %' })}</th>
                    <th className="px-3 py-2 text-right">{t('locations.col_readings', { defaultValue: 'Readings' })}</th>
                    <th className="px-3 py-2 text-right">
                      {t('locations.col_no_evidence', { defaultValue: 'Without evidence' })}
                    </th>
                    <th className="px-3 py-2 text-right">{t('locations.col_issues', { defaultValue: 'Open issues' })}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-light">
                  {rows.map((r) => (
                    <tr key={r.location_id} className={r.behind_plan ? 'bg-oe-red/[0.05]' : undefined}>
                      <td className="px-3 py-1.5" style={{ paddingInlineStart: `${12 + r.depth * 14}px` }}>
                        <span className="font-mono text-content-secondary">{r.code}</span>{' '}
                        <span className="text-content-primary">{r.name}</span>
                        <span className="sr-only">{pathBy.get(r.location_id)}</span>
                      </td>
                      <td className="px-3 py-1.5">
                        <span className="inline-flex items-center gap-1.5">
                          <span
                            className="inline-block h-2 w-2 rounded-full"
                            style={{ background: ZONE_STATUS_HEX[r.status] }}
                          />
                          {statusLabel(t, r.status)}
                        </span>
                      </td>
                      <td className="px-3 py-1.5 text-right tabular-nums">
                        {r.actual_pct != null ? fmtFixed(r.actual_pct, 1) : '—'}
                      </td>
                      <td className="px-3 py-1.5 text-right">
                        {r.is_leaf ? (
                          <PlanCell
                            key={`${r.location_id}-${period}-${r.planned_pct}`}
                            row={r}
                            projectId={projectId}
                            period={period.trim()}
                          />
                        ) : (
                          <span className="tabular-nums">{r.planned_pct ?? '—'}</span>
                        )}
                      </td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{r.readings}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{r.readings_without_evidence}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{r.open_issues}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
