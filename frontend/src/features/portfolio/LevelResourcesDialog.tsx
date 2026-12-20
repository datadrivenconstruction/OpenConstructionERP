// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, Undo2 } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

import { Badge, Button, ConfirmDialog, EmptyState, Skeleton, WideModal } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import {
  levelingErrorCode,
  levelingRunApi,
  type LevelingPreview,
  type LevelingProject,
  type LevelingRunRequest,
  type LevelingScenarioSummary,
} from './levelingRunApi';

type Tab = 'changes' | 'resources' | 'unresolved' | 'scenarios';

export interface LevelResourcesDialogProps {
  open: boolean;
  onClose: () => void;
  /** Window to level, YYYY-MM-DD. */
  start: string;
  end: string;
}

function span(a: string, b: string): string {
  return a === b ? a : `${a} → ${b}`;
}

export function LevelResourcesDialog({ open, onClose, start, end }: LevelResourcesDialogProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [maxDelay, setMaxDelay] = useState(90);
  const [tab, setTab] = useState<Tab>('changes');
  const [name, setName] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [resourceId, setResourceId] = useState<string | null>(null);
  const [order, setOrder] = useState<string[]>([]);

  const request: LevelingRunRequest = {
    start,
    end,
    max_delay_days: maxDelay,
    ...(order.length > 0 ? { project_priority: order } : {}),
  };
  const preview = useQuery({
    queryKey: ['portfolio', 'leveling-run', start, end, maxDelay, order],
    queryFn: () => levelingRunApi.preview(request),
    enabled: open,
    retry: false,
    placeholderData: keepPreviousData,
  });
  const scenarios = useQuery({
    queryKey: ['portfolio', 'leveling-scenarios'],
    queryFn: () => levelingRunApi.listScenarios(),
    enabled: open && tab === 'scenarios',
    retry: false,
  });

  const data = preview.data;
  useEffect(() => {
    if (data && !data.resources.some((r) => r.resource_id === resourceId)) {
      setResourceId(data.resources[0]?.resource_id ?? null);
    }
  }, [data, resourceId]);

  const errorText = (err: unknown): string => {
    const code = levelingErrorCode(err);
    if (code === 'stale')
      return t('leveling_run.err_stale', {
        defaultValue: 'The plan changed after this preview was made. Run the preview again.',
      });
    if (code === 'changed_since_apply')
      return t('leveling_run.err_changed', {
        defaultValue: 'Some moved activities were edited after apply, so undo would overwrite those edits.',
      });
    return getErrorMessage(err);
  };

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['portfolio'] });
    void qc.invalidateQueries({ queryKey: ['schedule'] });
  };

  const defaultName = () =>
    name.trim() || `${t('leveling_run.action', { defaultValue: 'Level resources' })} ${start}`;

  const save = useMutation({
    mutationFn: () => levelingRunApi.createScenario({ ...request, name: defaultName() }),
    onSuccess: () => {
      addToast({ type: 'success', title: t('leveling_run.saved', { defaultValue: 'Scenario saved' }) });
      void qc.invalidateQueries({ queryKey: ['portfolio', 'leveling-scenarios'] });
    },
    onError: (err) => addToast({ type: 'error', title: errorText(err) }),
  });

  const undo = useMutation({
    mutationFn: (id: string) => levelingRunApi.undoScenario(id),
    onSuccess: () => {
      addToast({ type: 'success', title: t('leveling_run.undone', { defaultValue: 'Previous dates restored' }) });
      refresh();
    },
    onError: (err) => addToast({ type: 'error', title: errorText(err) }),
  });

  const apply = useMutation({
    mutationFn: async (scenarioId?: string) => {
      const id = scenarioId ?? (await levelingRunApi.createScenario({ ...request, name: defaultName() })).id;
      return levelingRunApi.applyScenario(id);
    },
    onSuccess: () => {
      setConfirming(false);
      addToast({
        type: 'success',
        title: t('leveling_run.applied', { defaultValue: 'Levelled plan applied' }),
        message: t('leveling_run.undo_hint', { defaultValue: 'You can undo it under Saved scenarios.' }),
      });
      refresh();
      setTab('scenarios');
    },
    onError: (err) => {
      setConfirming(false);
      addToast({ type: 'error', title: errorText(err) });
    },
  });

  const moved = data?.summary.moved_tasks ?? 0;
  const canApply = Boolean(data?.can_apply) && moved > 0;
  const busy = apply.isPending || save.isPending || undo.isPending;

  const footer = (
    <div className="flex w-full flex-wrap items-center gap-2">
      <input
        type="text"
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder={t('leveling_run.scenario_name', { defaultValue: 'Scenario name' })}
        aria-label={t('leveling_run.scenario_name', { defaultValue: 'Scenario name' })}
        className="h-8 min-w-[200px] flex-1 rounded-lg border border-border bg-surface-primary px-2.5 text-sm"
      />
      <Button variant="secondary" size="sm" disabled={!data || busy} onClick={() => save.mutate()}>
        {t('leveling_run.save', { defaultValue: 'Save as scenario' })}
      </Button>
      <Button variant="ghost" size="sm" onClick={onClose} disabled={busy}>
        {t('leveling_run.discard', { defaultValue: 'Discard' })}
      </Button>
      <Button variant="primary" size="sm" disabled={!canApply || busy} onClick={() => setConfirming(true)}>
        {t('leveling_run.apply', { defaultValue: 'Apply' })}
      </Button>
    </div>
  );

  return (
    <WideModal
      open={open}
      onClose={onClose}
      size="full"
      busy={busy}
      title={t('leveling_run.title', { defaultValue: 'Level resources: preview' })}
      subtitle={t('leveling_run.subtitle', {
        defaultValue:
          'Nothing moves until you apply. Lower-priority work waits until its resource has room, and no activity starts before its predecessors allow.',
      })}
      footer={footer}
    >
      <div className="space-y-4">
        <label className="inline-flex items-center gap-2 text-sm text-content-secondary">
          {t('leveling_run.max_delay', { defaultValue: 'Maximum delay, days' })}
          <input
            type="number"
            min={1}
            max={365}
            value={maxDelay}
            onChange={(e) => setMaxDelay(Math.min(365, Math.max(1, Number(e.target.value) || 1)))}
            className="h-8 w-20 rounded-lg border border-border bg-surface-primary px-2 text-sm tabular-nums"
          />
        </label>

        {data && (data.projects?.length ?? 0) > 1 && (
          <ProjectOrder projects={data.projects ?? []} disabled={busy || preview.isFetching} onChange={setOrder} />
        )}

        {preview.isLoading && (
          <div className="space-y-2" aria-busy="true">
            {[1, 2, 3].map((i) => (
              <Skeleton key={i} height={32} className="w-full" rounded="lg" />
            ))}
          </div>
        )}
        {preview.isError && (
          <EmptyState
            icon={<AlertTriangle size={32} className="text-semantic-error" />}
            title={t('capacity.error_title', { defaultValue: 'Could not load capacity' })}
            description={errorText(preview.error)}
          />
        )}

        {data && <PreviewBody data={data} tab={tab} setTab={setTab} resourceId={resourceId} setResourceId={setResourceId} />}

        {tab === 'scenarios' && (
          <ScenarioList
            rows={scenarios.data ?? []}
            loading={scenarios.isLoading}
            busy={busy}
            onApply={(id) => apply.mutate(id)}
            onUndo={(id) => undo.mutate(id)}
          />
        )}
      </div>

      <ConfirmDialog
        open={confirming}
        title={t('leveling_run.confirm_title', { defaultValue: 'Apply the levelled plan?' })}
        message={t('leveling_run.confirm_body', {
          count: moved,
          defaultValue: 'Activities and bookings to move: {{count}}. You can undo this under Saved scenarios.',
        })}
        confirmLabel={t('leveling_run.apply', { defaultValue: 'Apply' })}
        variant="warning"
        loading={apply.isPending}
        onCancel={() => setConfirming(false)}
        onConfirm={() => apply.mutate(undefined)}
      />
    </WideModal>
  );
}

function PreviewBody({
  data,
  tab,
  setTab,
  resourceId,
  setResourceId,
}: {
  data: LevelingPreview;
  tab: Tab;
  setTab: (t: Tab) => void;
  resourceId: string | null;
  setResourceId: (id: string) => void;
}) {
  const { t } = useTranslation();
  const s = data.summary;
  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'changes', label: t('leveling_run.tab_changes', { defaultValue: 'Changes' }), count: s.moved_tasks },
    { id: 'resources', label: t('leveling_run.tab_resources', { defaultValue: 'Resources' }), count: s.resources },
    {
      id: 'unresolved',
      label: t('leveling_run.tab_unresolved', { defaultValue: 'Not resolved' }),
      count: s.unresolved,
    },
    { id: 'scenarios', label: t('leveling_run.tab_scenarios', { defaultValue: 'Saved scenarios' }) },
  ];
  const resource = data.resources.find((r) => r.resource_id === resourceId) ?? data.resources[0];
  const chart = useMemo(
    () => (resource?.buckets ?? []).map((b) => ({ week: b.start.slice(5), before: b.before, after: b.after })),
    [resource],
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3" data-testid="leveling-summary">
        <Chip label={t('leveling_run.moved', { defaultValue: 'Activities moved' })} value={s.moved_tasks} />
        <Chip label={t('leveling_run.total_delay', { defaultValue: 'Total delay, days' })} value={s.total_delay_days} />
        <Chip
          label={t('leveling_run.overload_before', { defaultValue: 'Overloaded days before' })}
          value={s.overload_days_before}
          tone={s.overload_days_before > 0 ? 'danger' : 'ok'}
        />
        <Chip
          label={t('leveling_run.overload_after', { defaultValue: 'Overloaded days after' })}
          value={s.overload_days_after}
          tone={s.overload_days_after > 0 ? 'danger' : 'ok'}
        />
        <Chip
          label={t('leveling_run.unresolved', { defaultValue: 'Could not be resolved' })}
          value={s.unresolved}
          tone={s.unresolved > 0 ? 'danger' : 'ok'}
        />
      </div>

      {!data.can_apply && (
        <p className="rounded-lg bg-surface-secondary px-3 py-2 text-xs text-content-secondary">
          {t('leveling_run.read_only', {
            defaultValue:
              'You can view this preview. Applying it needs permission to edit the schedules of every affected project.',
          })}
        </p>
      )}

      {data.findings.length > 0 && (
        <ul className="space-y-1 rounded-lg border border-amber-300/60 bg-amber-50/40 px-3 py-2 text-xs dark:bg-amber-500/5">
          {data.findings.map((f, i) => (
            <li key={`${f.rule_id}-${i}`} className="flex items-start gap-1.5">
              <AlertTriangle size={12} className="mt-0.5 shrink-0 text-amber-600" />
              {findingText(t, f.rule_id, f.message)}
            </li>
          ))}
        </ul>
      )}

      <div role="tablist" className="inline-flex rounded-xl border border-border bg-surface-secondary/50 p-1">
        {tabs.map((x) => (
          <button
            key={x.id}
            type="button"
            role="tab"
            aria-selected={tab === x.id}
            onClick={() => setTab(x.id)}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
              tab === x.id
                ? 'bg-surface-primary text-content-primary shadow-sm'
                : 'text-content-tertiary hover:text-content-secondary'
            }`}
          >
            {x.label}
            {x.count !== undefined && <span className="ml-1.5 tabular-nums text-content-tertiary">{x.count}</span>}
          </button>
        ))}
      </div>

      {tab === 'changes' &&
        (data.moves.length === 0 ? (
          <EmptyState
            icon={<CheckCircle2 size={32} className="text-semantic-success" />}
            title={t('leveling_run.no_changes', {
              defaultValue: 'The plan already fits the available capacity. Nothing to move.',
            })}
          />
        ) : (
          <div className="max-h-[420px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface-primary text-left text-xs text-content-tertiary">
                <tr>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_item', { defaultValue: 'Activity or booking' })}</th>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_project', { defaultValue: 'Project' })}</th>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_old', { defaultValue: 'Planned' })}</th>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_new', { defaultValue: 'Levelled' })}</th>
                  <th className="py-1.5 pr-3 text-right">{t('leveling_run.col_delay', { defaultValue: 'Delay, days' })}</th>
                  <th className="py-1.5">{t('leveling_run.col_reason', { defaultValue: 'Why' })}</th>
                </tr>
              </thead>
              <tbody>
                {data.moves.map((m) => (
                  <tr key={m.task_id} className="border-t border-border">
                    <td className="py-1.5 pr-3 font-medium text-content-primary">{m.label}</td>
                    <td className="py-1.5 pr-3 text-content-secondary">{m.project_name ?? ''}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{span(m.old_start, m.old_end)}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{span(m.new_start, m.new_end)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{m.delay_days}</td>
                    <td className="py-1.5 text-xs text-content-secondary">
                      {m.reason === 'predecessor'
                        ? t('leveling_run.reason_predecessor', { defaultValue: 'Follows a delayed predecessor' })
                        : t('leveling_run.reason_capacity', { defaultValue: 'Waits for the resource' })}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}

      {tab === 'resources' && (
        <div className="grid gap-4 lg:grid-cols-[minmax(240px,1fr)_2fr]">
          <div className="max-h-[360px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-content-tertiary">
                <tr>
                  <th className="py-1.5 pr-2">{t('leveling_run.col_resource', { defaultValue: 'Resource' })}</th>
                  <th className="py-1.5 pr-2 text-right">{t('leveling_run.chart_before', { defaultValue: 'Before' })}</th>
                  <th className="py-1.5 text-right">{t('leveling_run.chart_after', { defaultValue: 'After' })}</th>
                </tr>
              </thead>
              <tbody>
                {data.resources.map((r) => (
                  <tr
                    key={r.resource_id}
                    onClick={() => setResourceId(r.resource_id)}
                    className={`cursor-pointer border-t border-border ${
                      r.resource_id === resource?.resource_id ? 'bg-surface-secondary' : ''
                    }`}
                  >
                    <td className="py-1.5 pr-2">
                      <div className="font-medium text-content-primary">{r.name}</div>
                      {!r.capacity_known && (
                        <div className="text-2xs text-content-tertiary">
                          {t('leveling_run.capacity_unknown', { defaultValue: 'No capacity declared' })}
                        </div>
                      )}
                    </td>
                    <td className="py-1.5 pr-2 text-right tabular-nums">{r.overload_days_before}</td>
                    <td className="py-1.5 text-right tabular-nums">{r.overload_days_after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="h-72 w-full" data-testid="leveling-load-chart">
            <div className="mb-1 text-xs font-medium text-content-secondary">
              {resource?.name} · {t('leveling_run.peak', { defaultValue: 'Peak load per week, %' })}
            </div>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chart}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="week" fontSize={11} />
                <YAxis fontSize={11} width={40} />
                <Tooltip />
                <Legend />
                <Bar dataKey="before" name={t('leveling_run.chart_before', { defaultValue: 'Before' })} fill="#dc2626" />
                <Bar dataKey="after" name={t('leveling_run.chart_after', { defaultValue: 'After' })} fill="#2563eb" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}

      {tab === 'unresolved' &&
        (data.unresolved.length === 0 ? (
          <EmptyState
            icon={<CheckCircle2 size={32} className="text-semantic-success" />}
            title={t('leveling_run.all_resolved', { defaultValue: 'Every overload could be resolved.' })}
          />
        ) : (
          <div className="max-h-[420px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface-primary text-left text-xs text-content-tertiary">
                <tr>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_item', { defaultValue: 'Activity or booking' })}</th>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_resource', { defaultValue: 'Resource' })}</th>
                  <th className="py-1.5 pr-3">{t('leveling_run.col_day', { defaultValue: 'First day' })}</th>
                  <th className="py-1.5">{t('leveling_run.col_reason', { defaultValue: 'Why' })}</th>
                </tr>
              </thead>
              <tbody>
                {data.unresolved.map((u, i) => (
                  <tr key={`${u.task_id}-${i}`} className="border-t border-border">
                    <td className="py-1.5 pr-3 font-medium text-content-primary">
                      {u.label}
                      {u.project_name && <div className="text-2xs text-content-tertiary">{u.project_name}</div>}
                    </td>
                    <td className="py-1.5 pr-3">{u.resource_name ?? ''}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{u.day ?? ''}</td>
                    <td className="py-1.5 text-xs text-content-secondary">{unresolvedText(t, u.reason)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </div>
  );
}

function ProjectOrder({
  projects,
  disabled,
  onChange,
}: {
  projects: LevelingProject[];
  disabled: boolean;
  onChange: (ids: string[]) => void;
}) {
  const { t } = useTranslation();
  const ranked = projects.some((p) => p.rank !== null);
  const move = (from: number, to: number) => {
    const ids = projects.map((p) => p.id);
    const [id] = ids.splice(from, 1);
    ids.splice(to, 0, id as string);
    onChange(ids);
  };
  const arrow = 'rounded p-1 text-content-tertiary hover:bg-surface-secondary disabled:opacity-30';
  return (
    <section className="rounded-lg border border-border px-3 py-2" data-testid="leveling-project-order">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-sm font-medium text-content-primary">
          {t('leveling_run.project_order', { defaultValue: 'Which project goes first' })}
        </h3>
        <p className="flex-1 text-xs text-content-tertiary">
          {t('leveling_run.project_order_hint', {
            defaultValue:
              'When projects need the same resource, the top project keeps its dates and the ones below wait.',
          })}
        </p>
        {ranked && (
          <Button variant="ghost" size="sm" disabled={disabled} onClick={() => onChange([])}>
            {t('leveling_run.reset_order', { defaultValue: 'Make all equal' })}
          </Button>
        )}
      </div>
      <ol className="mt-1.5 space-y-0.5">
        {projects.map((p, i) => (
          <li key={p.id} className="flex items-center gap-2 text-sm">
            <span className="w-5 text-right tabular-nums text-content-tertiary">{ranked ? i + 1 : ''}</span>
            <span className="flex-1 text-content-primary">{p.name}</span>
            <button
              type="button"
              className={arrow}
              disabled={disabled || i === 0}
              onClick={() => move(i, i - 1)}
              aria-label={t('leveling_run.move_up', { name: p.name, defaultValue: 'Move {{name}} up' })}
            >
              <ArrowUp size={14} />
            </button>
            <button
              type="button"
              className={arrow}
              disabled={disabled || i === projects.length - 1}
              onClick={() => move(i, i + 1)}
              aria-label={t('leveling_run.move_down', { name: p.name, defaultValue: 'Move {{name}} down' })}
            >
              <ArrowDown size={14} />
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

function findingText(t: TFunction, ruleId: string, fallback: string): string {
  switch (ruleId) {
    case 'resources.levelling_negative_capacity':
      return t('leveling_run.rule_negative_capacity', {
        defaultValue: 'A resource declares a capacity below zero. Levelling counts it as zero.',
      });
    case 'resources.levelling_dependency_cycle':
      return t('leveling_run.rule_cycle', {
        defaultValue: 'Some activities depend on each other in a loop. They stay where they are.',
      });
    case 'resources.levelling_booking_exceeds_capacity':
      return t('leveling_run.rule_exceeds', {
        defaultValue: "A booking needs more than its resource's daily capacity, so no date can fit it.",
      });
    default:
      return fallback;
  }
}

function unresolvedText(t: TFunction, reason: string): string {
  switch (reason) {
    case 'cycle':
      return t('leveling_run.unres_cycle', { defaultValue: 'Part of a dependency loop, left in place' });
    case 'exceeds_capacity':
      return t('leveling_run.unres_exceeds', { defaultValue: "Needs more than the resource's daily capacity" });
    case 'fixed_task_overload':
      return t('leveling_run.unres_fixed', {
        defaultValue: 'Already started or outside the window, still overloaded',
      });
    default:
      return t('leveling_run.unres_no_slot', { defaultValue: 'No free slot within the maximum delay' });
  }
}

function ScenarioList({
  rows,
  loading,
  busy,
  onApply,
  onUndo,
}: {
  rows: LevelingScenarioSummary[];
  loading: boolean;
  busy: boolean;
  onApply: (id: string) => void;
  onUndo: (id: string) => void;
}) {
  const { t } = useTranslation();
  if (loading) return <Skeleton height={32} className="w-full" rounded="lg" />;
  if (rows.length === 0)
    return (
      <p className="text-sm text-content-tertiary">
        {t('leveling_run.no_scenarios', {
          defaultValue: 'No saved scenarios yet. Save a preview to compare it or apply it later.',
        })}
      </p>
    );
  const status: Record<string, string> = {
    preview: t('leveling_run.status_preview', { defaultValue: 'Not applied' }),
    applied: t('leveling_run.status_applied', { defaultValue: 'Applied' }),
    undone: t('leveling_run.status_undone', { defaultValue: 'Undone' }),
  };
  return (
    <ul className="divide-y divide-border rounded-lg border border-border" data-testid="leveling-scenarios">
      {rows.map((r) => (
        <li key={r.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
          <span className="font-medium text-content-primary">{r.name}</span>
          <Badge variant={r.status === 'applied' ? 'blue' : 'neutral'} size="sm">
            {status[r.status] ?? r.status}
          </Badge>
          <span className="text-xs text-content-tertiary tabular-nums">
            {(r.applied_at ?? r.created_at).slice(0, 16).replace('T', ' ')}
          </span>
          <span className="ml-auto flex gap-2">
            {r.status === 'preview' && (
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => onApply(r.id)}>
                {t('leveling_run.apply', { defaultValue: 'Apply' })}
              </Button>
            )}
            {r.status === 'applied' && (
              <Button size="sm" variant="secondary" icon={<Undo2 size={14} />} disabled={busy} onClick={() => onUndo(r.id)}>
                {t('leveling_run.undo', { defaultValue: 'Undo' })}
              </Button>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Chip({ label, value, tone = 'neutral' }: { label: string; value: number; tone?: 'neutral' | 'ok' | 'danger' }) {
  const toneClass =
    tone === 'danger' ? 'text-semantic-error' : tone === 'ok' ? 'text-semantic-success' : 'text-content-primary';
  return (
    <div className="rounded-xl border border-border bg-surface-primary px-4 py-2.5">
      <div className={`text-xl font-semibold tabular-nums ${toneClass}`}>{value}</div>
      <div className="text-xs text-content-tertiary">{label}</div>
    </div>
  );
}

export default LevelResourcesDialog;
