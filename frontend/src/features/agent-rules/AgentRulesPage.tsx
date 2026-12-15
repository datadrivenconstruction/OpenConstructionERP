// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Agent rules: build your own project agents without code.
 *
 * Flow: pick a template (or start blank) -> read and adjust the rule as a sentence -> dry-run it on
 * the last 30 days to see exactly what it would propose -> save (a new version) -> switch it on.
 * Runs are listed with what matched and why; a live run can be rolled back as a whole. Proposals
 * land in the same review queue as every other proposal: nothing changes until someone applies it.
 *
 * Layout: rule list (left, collapses to a list-first view under 1024 px) and the selected rule
 * (right) with Builder / Runs / Versions tabs. Keys: N new rule, D dry run, Ctrl/Cmd+S save.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  ArrowLeft,
  Bot,
  CalendarClock,
  Clock,
  FileWarning,
  FlaskConical,
  GitPullRequest,
  Hand,
  History,
  Play,
  Plus,
  Receipt,
  Save,
  TrendingUp,
  Zap,
} from 'lucide-react';
import { fmtDate } from '@/shared/lib/formatters';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { Badge, Button, EmptyState } from '@/shared/ui';
import { ErrorState } from '@/shared/ui/ErrorState';
import { PageHeader } from '@/shared/ui/PageHeader';
import { Skeleton } from '@/shared/ui/Skeleton';
import { TabBar } from '@/shared/ui/TabBar';
import { Toggle } from '@/shared/ui/Toggle';
import { agentRulesApi, type Catalog, type Definition, type Rule, type Run, type Template } from './api';
import { DATE_TIME, checkDefinition, describeTrigger } from './lib';
import { RuleEditor } from './RuleEditor';
import { RunDetail, RunSummary } from './RunsPanel';

const TEMPLATE_ICON: Record<string, typeof Receipt> = {
  receipt: Receipt,
  clock: Clock,
  'trending-up': TrendingUp,
  'file-warning': FileWarning,
  'git-pull-request': GitPullRequest,
};
const TRIGGER_ICON = { manual: Hand, schedule: CalendarClock, event: Zap } as const;
const WINDOWS = [7, 30, 90];
type Tab = 'builder' | 'runs' | 'versions';

function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function TemplateGallery({ templates, onPick, busy }: { templates: Template[]; onPick: (t: Template | null) => void; busy: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-base font-semibold text-content-primary">{t('agent_rules.start_title', { defaultValue: 'Start from a template' })}</h2>
        <p className="text-sm text-content-secondary">
          {t('agent_rules.start_hint', { defaultValue: 'Every template is an ordinary rule: change anything before you switch it on.' })}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {templates.map((tpl) => {
          const Icon = TEMPLATE_ICON[tpl.icon] ?? Bot;
          return (
            <button
              key={tpl.key}
              type="button"
              disabled={busy}
              onClick={() => onPick(tpl)}
              className="group flex flex-col gap-2 rounded-2xl border border-border-light bg-surface-primary p-4 text-left transition-[border-color,box-shadow] hover:border-oe-blue/50 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 disabled:opacity-60 motion-reduce:transition-none"
            >
              <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue">
                <Icon className="h-4.5 w-4.5" aria-hidden />
              </span>
              <span className="text-sm font-semibold text-content-primary">{tpl.name}</span>
              <span className="text-xs leading-relaxed text-content-secondary">{tpl.description}</span>
              <span className="mt-auto pt-1 text-2xs text-content-tertiary">{describeTrigger(tpl.definition)}</span>
            </button>
          );
        })}
        <button
          type="button"
          disabled={busy}
          onClick={() => onPick(null)}
          className="flex flex-col items-start justify-center gap-2 rounded-2xl border border-dashed border-border p-4 text-left text-content-secondary hover:border-oe-blue/50 hover:text-oe-blue focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
        >
          <Plus className="h-5 w-5" aria-hidden />
          <span className="text-sm font-semibold">{t('agent_rules.blank', { defaultValue: 'Blank rule' })}</span>
        </button>
      </div>
    </div>
  );
}

function RuleListItem({ rule, active, onSelect }: { rule: Rule; active: boolean; onSelect: () => void }) {
  const { t } = useTranslation();
  const Icon = TRIGGER_ICON[rule.trigger_type] ?? Hand;
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-current={active ? 'true' : undefined}
        className={clsx(
          'flex w-full items-start gap-3 rounded-xl px-3 py-2.5 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
          active ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary',
        )}
      >
        <Icon className={clsx('mt-0.5 h-4 w-4 shrink-0', rule.enabled ? 'text-oe-blue' : 'text-content-tertiary')} aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-content-primary">{rule.name}</span>
          <span className="block truncate text-2xs text-content-tertiary">{describeTrigger(rule.definition)}</span>
        </span>
        <Badge variant={rule.enabled ? 'success' : 'neutral'} size="sm" dot>
          {rule.enabled ? t('agent_rules.on', { defaultValue: 'On' }) : t('agent_rules.off', { defaultValue: 'Off' })}
        </Badge>
      </button>
    </li>
  );
}

function RuleWorkspace({ rule, catalog, onBack }: { rule: Rule; catalog: Catalog; onBack: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [draft, setDraft] = useState<Definition>(rule.definition);
  const [name, setName] = useState(rule.name);
  const [tab, setTab] = useState<Tab>('builder');
  const [windowDays, setWindowDays] = useState(30);
  const [lastRun, setLastRun] = useState<Run | null>(null);
  const [openRunId, setOpenRunId] = useState<string | null>(null);

  useEffect(() => {
    setDraft(rule.definition);
    setName(rule.name);
    setLastRun(null);
    setOpenRunId(null);
  }, [rule.id]); // eslint-disable-line react-hooks/exhaustive-deps -- reset only when another rule is opened

  const problems = useMemo(() => checkDefinition(draft, catalog), [draft, catalog]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(rule.definition) || name !== rule.name;
  const source = catalog.sources.find((s) => s.key === draft.source);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['agent-rules'] });
    qc.invalidateQueries({ queryKey: ['agent-rule-runs', rule.id] });
    qc.invalidateQueries({ queryKey: ['agent-rule-versions', rule.id] });
  };
  const fail = (title: string) => (e: unknown) => addToast({ type: 'error', title, message: errorMessage(e) });

  const save = useMutation({
    mutationFn: () => agentRulesApi.update(rule.id, { name, definition: draft }),
    onSuccess: (r) => {
      refresh();
      addToast({ type: 'success', title: t('agent_rules.saved', { defaultValue: 'Saved as version {{v}}', v: r.version }) });
    },
    onError: fail(t('agent_rules.save_failed', { defaultValue: 'Could not save the rule' })),
  });
  const run = useMutation({
    mutationFn: (dry: boolean) => agentRulesApi.run(rule.id, { dry_run: dry, window_days: dry ? windowDays : undefined }),
    onSuccess: (r) => {
      setLastRun(r);
      refresh();
    },
    onError: (e) => {
      refresh();
      fail(t('agent_rules.run_failed', { defaultValue: 'The rule did not run' }))(e);
    },
  });
  const toggle = useMutation({
    mutationFn: (on: boolean) => agentRulesApi.setEnabled(rule.id, on),
    onSuccess: refresh,
    onError: fail(t('agent_rules.toggle_failed', { defaultValue: 'Could not switch the rule' })),
  });

  const runs = useQuery({ queryKey: ['agent-rule-runs', rule.id], queryFn: () => agentRulesApi.runs(rule.id), enabled: tab === 'runs' });
  const runDetail = useQuery({
    queryKey: ['agent-rule-run', rule.id, openRunId],
    queryFn: () => agentRulesApi.run_detail(rule.id, openRunId!),
    enabled: !!openRunId,
  });
  const versions = useQuery({ queryKey: ['agent-rule-versions', rule.id], queryFn: () => agentRulesApi.versions(rule.id), enabled: tab === 'versions' });
  const rollback = useMutation({
    mutationFn: (runId: string) => agentRulesApi.rollback(rule.id, runId),
    onSuccess: (rep) => {
      refresh();
      qc.invalidateQueries({ queryKey: ['agent-rule-run', rule.id] });
      addToast({
        type: rep.failed.length ? 'warning' : 'success',
        title: t('agent_rules.rolled_back', {
          defaultValue: '{{r}} undone, {{j}} withdrawn',
          r: rep.reverted.length,
          j: rep.rejected.length,
        }),
        message: rep.failed[0]?.message,
      });
    },
    onError: fail(t('agent_rules.rollback_failed', { defaultValue: 'Could not roll back' })),
  });
  const restore = useMutation({
    mutationFn: (v: number) => agentRulesApi.restore(rule.id, v),
    onSuccess: (r) => {
      setDraft(r.definition);
      refresh();
      setTab('builder');
    },
    onError: fail(t('agent_rules.restore_failed', { defaultValue: 'Could not restore' })),
  });

  const onKey = useCallback(
    (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        if (dirty && !problems.length) save.mutate();
      }
    },
    [dirty, problems.length, save],
  );
  useEffect(() => {
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onKey]);

  const first = lastRun?.results[0];
  const sample = first
    ? { ...Object.fromEntries(first.conditions.map((c) => [c.field, c.seen])), ...(first.values ?? {}), label: first.label }
    : undefined;

  return (
    <div className="min-w-0 space-y-4 pb-4">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onBack}
          className="rounded-lg p-1.5 text-content-secondary hover:bg-surface-secondary focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 lg:hidden"
          aria-label={t('agent_rules.back', { defaultValue: 'Back to rules' })}
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <input
          aria-label={t('agent_rules.name', { defaultValue: 'Rule name' })}
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={120}
          className="min-w-0 flex-1 rounded-lg border border-transparent bg-transparent px-1 text-lg font-semibold text-content-primary hover:border-border-light focus:border-border focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
        />
        <Badge variant="neutral" size="sm">v{rule.version}</Badge>
        <Toggle
          checked={rule.enabled}
          onChange={(on) => toggle.mutate(on)}
          disabled={toggle.isPending || (rule.trigger_type === 'manual' && !rule.enabled)}
          label={rule.enabled ? t('agent_rules.on', { defaultValue: 'On' }) : t('agent_rules.off', { defaultValue: 'Off' })}
          size="sm"
        />
      </div>

      <TabBar<Tab>
        ariaLabel={t('agent_rules.sections', { defaultValue: 'Rule sections' })}
        activeId={tab}
        onChange={setTab}
        tabs={[
          { id: 'builder', label: t('agent_rules.tab.builder', { defaultValue: 'Builder' }), icon: <Bot className="h-3.5 w-3.5" /> },
          { id: 'runs', label: t('agent_rules.tab.runs', { defaultValue: 'Runs' }), icon: <Play className="h-3.5 w-3.5" /> },
          { id: 'versions', label: t('agent_rules.tab.versions', { defaultValue: 'Versions' }), icon: <History className="h-3.5 w-3.5" /> },
        ]}
      />

      {tab === 'builder' && (
        <div className="grid gap-4 2xl:grid-cols-[minmax(0,1fr)_380px]">
          <RuleEditor catalog={catalog} value={draft} onChange={setDraft} problems={problems} sample={sample} />
          <aside className="space-y-3 2xl:sticky 2xl:top-4 2xl:self-start">
            <div className="rounded-2xl border border-border-light bg-surface-primary p-4">
              <h3 className="mb-1 text-sm font-semibold text-content-primary">{t('agent_rules.try_title', { defaultValue: 'Try it first' })}</h3>
              <p className="mb-3 text-xs text-content-secondary">
                {t('agent_rules.try_hint', { defaultValue: 'A dry run shows what the rule would propose. Nothing is saved.' })}
              </p>
              <div className="mb-3 inline-flex rounded-lg border border-border-light p-0.5" role="radiogroup" aria-label={t('agent_rules.window', { defaultValue: 'Look back' })}>
                {WINDOWS.map((d) => (
                  <button
                    key={d}
                    type="button"
                    role="radio"
                    aria-checked={windowDays === d}
                    onClick={() => setWindowDays(d)}
                    className={clsx(
                      'rounded-md px-2.5 py-1 text-xs focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                      windowDays === d ? 'bg-surface-secondary font-medium text-content-primary shadow-sm' : 'text-content-tertiary',
                    )}
                  >
                    {t('agent_rules.days', { defaultValue: '{{n}} days', n: d })}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<FlaskConical className="h-3.5 w-3.5" />}
                  loading={run.isPending && run.variables === true}
                  disabled={dirty || !!problems.length}
                  disabledReason={dirty ? t('agent_rules.save_first', { defaultValue: 'Save your changes first' }) : undefined}
                  onClick={() => run.mutate(true)}
                >
                  {t('agent_rules.dry_run', { defaultValue: 'Dry run' })}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<Play className="h-3.5 w-3.5" />}
                  loading={run.isPending && run.variables === false}
                  disabled={dirty || !!problems.length}
                  onClick={() => run.mutate(false)}
                >
                  {t('agent_rules.run_now', { defaultValue: 'Run now' })}
                </Button>
              </div>
            </div>
            {lastRun && (
              <div className="rounded-2xl border border-border-light bg-surface-primary p-4" aria-live="polite">
                <RunDetail run={lastRun} source={source} />
              </div>
            )}
          </aside>
          <div className="sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center justify-end gap-2 border-t border-border-light bg-surface-primary/90 px-1 py-3 backdrop-blur 2xl:col-span-2">
            {problems.length > 0 && (
              <span className="mr-auto text-xs text-semantic-error" role="status">
                {t('agent_rules.problems', { defaultValue: '{{n}} thing(s) to fix', n: problems.length })}
              </span>
            )}
            {dirty && (
              <Button variant="ghost" size="sm" onClick={() => { setDraft(rule.definition); setName(rule.name); }}>
                {t('agent_rules.discard', { defaultValue: 'Discard' })}
              </Button>
            )}
            <Button
              size="sm"
              icon={<Save className="h-3.5 w-3.5" />}
              disabled={!dirty || !!problems.length}
              loading={save.isPending}
              onClick={() => save.mutate()}
            >
              {t('agent_rules.save', { defaultValue: 'Save new version' })}
            </Button>
          </div>
        </div>
      )}

      {tab === 'runs' && (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,360px)_minmax(0,1fr)]">
          <div>
            {runs.isLoading ? (
              <Skeleton className="h-40 w-full" />
            ) : runs.isError ? (
              <ErrorState title={t('agent_rules.runs_failed', { defaultValue: 'Could not load runs' })} onRetry={() => runs.refetch()} />
            ) : !runs.data?.length ? (
              <EmptyState
                icon={<Play className="h-7 w-7" />}
                title={t('agent_rules.no_runs', { defaultValue: 'No runs yet' })}
                description={t('agent_rules.no_runs_hint', { defaultValue: 'Dry-run the rule from the Builder tab to see what it would do.' })}
              />
            ) : (
              <ul className="space-y-1">
                {runs.data.map((r) => (
                  <li key={r.id}>
                    <button
                      type="button"
                      onClick={() => setOpenRunId(r.id)}
                      aria-current={openRunId === r.id ? 'true' : undefined}
                      className={clsx(
                        'w-full rounded-xl px-3 py-2 text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                        openRunId === r.id ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary',
                      )}
                    >
                      <span className="sr-only">{t('agent_rules.open_run', { defaultValue: 'Open run' })}</span>
                      <RunSummary run={r} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="rounded-2xl border border-border-light bg-surface-primary p-4">
            {!openRunId ? (
              <p className="py-8 text-center text-sm text-content-tertiary">{t('agent_rules.pick_run', { defaultValue: 'Pick a run to see what matched and why.' })}</p>
            ) : runDetail.isLoading || !runDetail.data ? (
              <Skeleton className="h-40 w-full" />
            ) : (
              <RunDetail
                run={runDetail.data}
                source={source}
                rollingBack={rollback.isPending}
                onRollback={() => rollback.mutate(runDetail.data!.id)}
              />
            )}
          </div>
        </div>
      )}

      {tab === 'versions' && (
        <ol className="space-y-2">
          {versions.isLoading && <Skeleton className="h-24 w-full" />}
          {versions.data?.map((v) => (
            <li key={v.version} className="flex flex-wrap items-center gap-3 rounded-xl border border-border-light px-4 py-3">
              <Badge variant={v.version === rule.version ? 'blue' : 'neutral'} size="sm">v{v.version}</Badge>
              <span className="min-w-0 flex-1 text-sm text-content-primary">
                {describeTrigger(v.definition)} · {v.definition.conditions.length}{' '}
                {t('agent_rules.conditions', { defaultValue: 'conditions' })}
                {v.note && <span className="text-content-tertiary"> · {v.note}</span>}
              </span>
              <span className="text-2xs text-content-tertiary">{fmtDate(v.created_at, DATE_TIME)}</span>
              {v.version !== rule.version && (
                <Button variant="ghost" size="sm" loading={restore.isPending && restore.variables === v.version} onClick={() => restore.mutate(v.version)}>
                  {t('agent_rules.restore', { defaultValue: 'Restore' })}
                </Button>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

export function AgentRulesPage() {
  const { t } = useTranslation();
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const addToast = useToastStore((s) => s.addToast);
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const catalog = useQuery({ queryKey: ['agent-rules-catalog'], queryFn: agentRulesApi.catalog, staleTime: 5 * 60_000 });
  const rules = useQuery({ queryKey: ['agent-rules', projectId], queryFn: () => agentRulesApi.list(projectId!), enabled: !!projectId });

  const create = useMutation({
    mutationFn: (tpl: Template | null) =>
      agentRulesApi.create({
        project_id: projectId!,
        name: tpl?.name ?? t('agent_rules.untitled', { defaultValue: 'New rule' }),
        description: tpl?.description ?? '',
        ...(tpl
          ? { template_key: tpl.key }
          : {
              definition: {
                trigger: { type: 'manual' },
                source: 'rfis',
                match: 'all',
                conditions: [],
                actions: [{ tool: 'propose_create_task', args: { title: 'Follow up {{label}}' } }],
              },
            }),
      }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['agent-rules', projectId] });
      setSelected(r.id);
      setCreating(false);
    },
    onError: (e) => addToast({ type: 'error', title: t('agent_rules.create_failed', { defaultValue: 'Could not create the rule' }), message: errorMessage(e) }),
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return;
      if (e.key === 'n' && !e.ctrlKey && !e.metaKey) setCreating(true);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const rule = rules.data?.find((r) => r.id === selected) ?? null;
  const showGallery = creating || (rules.data && rules.data.length === 0);

  return (
    <div className="space-y-5 pb-10 animate-fade-in">
      <PageHeader
        srTitle={t('agent_rules.title', { defaultValue: 'Agent rules' })}
        subtitle={t('agent_rules.subtitle', {
          defaultValue: 'Your own project agents, no code: when something happens, check your conditions and propose the next step. Nothing changes until someone applies it.',
        })}
        actions={
          projectId ? (
            <Button size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => { setCreating(true); setSelected(null); }}>
              {t('agent_rules.new', { defaultValue: 'New rule' })}
            </Button>
          ) : undefined
        }
      />
      {!projectId ? (
        <EmptyState
          icon={<Bot className="h-8 w-8" />}
          title={t('agent_rules.no_project', { defaultValue: 'Open a project first' })}
          description={t('agent_rules.no_project_hint', { defaultValue: 'Rules belong to one project and see only what you can see there.' })}
        />
      ) : catalog.isError || rules.isError ? (
        <ErrorState
          title={t('agent_rules.load_failed', { defaultValue: 'Could not load agent rules' })}
          onRetry={() => { catalog.refetch(); rules.refetch(); }}
        />
      ) : catalog.isLoading || rules.isLoading || !catalog.data ? (
        <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-96 w-full" />
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[300px_minmax(0,1fr)]">
          <nav
            aria-label={t('agent_rules.list', { defaultValue: 'Rules' })}
            className={clsx('lg:block', (rule || showGallery) && 'hidden')}
          >
            {rules.data!.length > 0 && (
              <ul className="space-y-0.5">
                {rules.data!.map((r) => (
                  <RuleListItem key={r.id} rule={r} active={r.id === selected} onSelect={() => { setSelected(r.id); setCreating(false); }} />
                ))}
              </ul>
            )}
          </nav>
          <main className={clsx('min-w-0', !rule && !showGallery && 'hidden lg:block')}>
            {showGallery ? (
              <TemplateGallery templates={catalog.data.templates} busy={create.isPending} onPick={(tpl) => create.mutate(tpl)} />
            ) : rule ? (
              <RuleWorkspace key={rule.id} rule={rule} catalog={catalog.data} onBack={() => setSelected(null)} />
            ) : (
              <p className="py-16 text-center text-sm text-content-tertiary">
                {t('agent_rules.pick', { defaultValue: 'Pick a rule, or press N for a new one.' })}
              </p>
            )}
          </main>
        </div>
      )}
    </div>
  );
}

export default AgentRulesPage;
