// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Unified Issue Hub - one pane for everything open on a project.
//
// A defect, snag, non-conformance, RFI, inspection finding, clash or
// coordination topic can be raised in many modules, each with its own list.
// The server-side register (`GET /v1/issues/`) unions them; this page shows its
// counts, filters, saved views, export and guest links, and deep-links back to
// the owning module to act on any row.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  Inbox,
  AlertTriangle,
  Flame,
  CircleDot,
  Filter,
  ArrowUpDown,
  Search,
  ArrowUpRight,
  RefreshCw,
  PenTool,
  ListChecks,
  AlertOctagon,
  Radar,
  MessageSquare,
  SquareDashed,
  Megaphone,
  HelpCircle,
  ClipboardCheck,
  Eye,
  CheckSquare,
  Bug,
  Gauge,
  History,
  FileWarning,
  type LucideIcon,
} from 'lucide-react';
import {
  Button,
  Card,
  Badge,
  EmptyState,
  Breadcrumb,
  SkeletonTable,
  KpiBand,
  type KpiBandItem,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import { fetchProjectList } from '@/shared/lib/projectList';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useAllIssues, SOURCE_ORDER, PAGE_SIZE } from './useAllIssues';
import { IssueRegisterTools } from './IssueRegisterTools';
import type { IssueFilters } from './api';
import {
  type IssueSource,
  type IssuePriority,
  type IssueStatusBucket,
  type IssueSortKey,
  type UnifiedIssue,
} from './issueSources';
import { fmtList } from '@/shared/lib/formatters';

/* --- Constants + small helpers -------------------------------------------- */

interface Project {
  id: string;
  name: string;
}

type BadgeVariant = 'neutral' | 'blue' | 'success' | 'warning' | 'error';

const controlCls =
  'oe-select oe-input-lg' +
  'focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Show a short, readable token for an owner id (UUIDs get a #prefix stub). */
function assigneeLabel(token: string): string {
  return UUID_RE.test(token) ? `#${token.slice(0, 8)}` : token;
}

const SOURCE_META: Record<
  IssueSource,
  { icon: LucideIcon; labelKey: string; labelDefault: string; variant: BadgeVariant }
> = {
  punch: { icon: ListChecks, labelKey: 'issues.source_punch', labelDefault: 'Punch', variant: 'warning' },
  ncr: { icon: AlertOctagon, labelKey: 'issues.source_ncr', labelDefault: 'NCR', variant: 'error' },
  clash: { icon: Radar, labelKey: 'issues.source_clash', labelDefault: 'Clash', variant: 'blue' },
  markup: { icon: PenTool, labelKey: 'issues.source_markup', labelDefault: 'Mark-up', variant: 'blue' },
  bcf: { icon: MessageSquare, labelKey: 'issues.source_bcf', labelDefault: 'BCF', variant: 'neutral' },
  opening: { icon: SquareDashed, labelKey: 'issues.source_opening', labelDefault: 'Opening', variant: 'warning' },
  neighbour: {
    icon: Megaphone,
    labelKey: 'issues.source_neighbour',
    labelDefault: 'Neighbour',
    variant: 'warning',
  },
  rfi: { icon: HelpCircle, labelKey: 'issues.source_rfi', labelDefault: 'RFI', variant: 'blue' },
  inspection: {
    icon: ClipboardCheck,
    labelKey: 'issues.source_inspection',
    labelDefault: 'Inspection',
    variant: 'warning',
  },
  supervision: {
    icon: Eye,
    labelKey: 'issues.source_supervision',
    labelDefault: 'Supervision',
    variant: 'warning',
  },
  task: { icon: CheckSquare, labelKey: 'issues.source_task', labelDefault: 'Task', variant: 'neutral' },
  defect: { icon: Bug, labelKey: 'issues.source_defect', labelDefault: 'Defect', variant: 'error' },
  commissioning: {
    icon: Gauge,
    labelKey: 'issues.source_commissioning',
    labelDefault: 'Commissioning',
    variant: 'blue',
  },
  site_notice: {
    icon: FileWarning,
    labelKey: 'issues.source_site_notice',
    labelDefault: 'Site notice',
    variant: 'error',
  },
};

const PRIORITY_BADGE: Record<IssuePriority, BadgeVariant> = {
  critical: 'error',
  high: 'warning',
  medium: 'blue',
  low: 'neutral',
  none: 'neutral',
};

const STATUS_BADGE: Record<IssueStatusBucket, BadgeVariant> = {
  open: 'error',
  in_progress: 'warning',
  resolved: 'blue',
  closed: 'neutral',
};

const PRIORITY_LABEL_DEFAULT: Record<IssuePriority, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  none: '-',
};

const STATUS_LABEL_DEFAULT: Record<IssueStatusBucket, string> = {
  open: 'Open',
  in_progress: 'In progress',
  resolved: 'Resolved',
  closed: 'Closed',
};

type BucketKey = 'assigned_to_me' | 'issued_by_me' | 'my_team' | 'overdue' | 'due_this_week';

const BUCKETS: {
  key: BucketKey;
  count: 'assigned_to_me' | 'issued_by_me' | 'overdue' | 'due_this_week' | null;
  labelKey: string;
  labelDefault: string;
}[] = [
  {
    key: 'assigned_to_me',
    count: 'assigned_to_me',
    labelKey: 'issues.bucket_assigned_to_me',
    labelDefault: 'Assigned to me',
  },
  {
    key: 'issued_by_me',
    count: 'issued_by_me',
    labelKey: 'issues.bucket_issued_by_me',
    labelDefault: 'Issued by me',
  },
  { key: 'my_team', count: null, labelKey: 'issues.bucket_my_team', labelDefault: 'My company / team' },
  { key: 'overdue', count: 'overdue', labelKey: 'issues.bucket_overdue', labelDefault: 'Overdue' },
  {
    key: 'due_this_week',
    count: 'due_this_week',
    labelKey: 'issues.bucket_due_this_week',
    labelDefault: 'Due this week',
  },
];

/** Deep links into the hub can carry a file or a location: `/issues?document_id=...`. */
function initialFilters(): IssueFilters {
  if (typeof window === 'undefined') return {};
  const p = new URLSearchParams(window.location.search);
  const f: IssueFilters = {};
  const doc = p.get('document_id');
  const ver = p.get('file_version_id');
  const loc = p.get('location');
  if (doc) f.document_id = doc;
  if (ver) f.file_version_id = ver;
  if (loc) f.location = loc;
  return f;
}

/* --- Page ----------------------------------------------------------------- */

export function IssuesHubPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);

  const { data: projects = [] } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  const projectId = activeProjectId || projects[0]?.id || '';
  const breadcrumbProjectName = activeProjectId
    ? projects.find((p) => p.id === activeProjectId)?.name
    : undefined;

  // Filters + sort. Every filter runs on the server, so counts and paging
  // cover the whole register, not one page of it.
  const [sortKey, setSortKey] = useState<IssueSortKey>('priority');
  const [filters, setFilters] = useState<IssueFilters>(() => initialFilters());
  const [page, setPage] = useState(0);
  const [searchDraft, setSearchDraft] = useState(filters.q ?? '');

  const patch = (next: Partial<IssueFilters>) => {
    setFilters((prev) => ({ ...prev, ...next }));
    setPage(0);
  };

  const { issues, bySource, sources, warnings, isLoading, isError, refetch, total, counts, week } =
    useAllIssues(projectId, sortKey, filters, page);

  const filterSource: IssueSource | 'all' = filters.sources?.length === 1 ? filters.sources[0]! : 'all';
  const filterStatus: IssueStatusBucket | 'all' =
    filters.statuses?.length === 1 ? filters.statuses[0]! : 'all';
  const filterPriority: IssuePriority | 'all' =
    filters.priorities?.length === 1 ? filters.priorities[0]! : 'all';
  const setFilterSource = (s: IssueSource | 'all') => patch({ sources: s === 'all' ? undefined : [s] });

  const metrics = {
    total: counts?.total ?? 0,
    overdue: counts?.overdue ?? 0,
    critical: counts?.by_priority.critical ?? 0,
    high: counts?.by_priority.high ?? 0,
    medium: counts?.by_priority.medium ?? 0,
    low: counts?.by_priority.low ?? 0,
  };

  const hasActiveFilters = Object.values(filters).some((v) =>
    Array.isArray(v) ? v.length > 0 : typeof v === 'string' ? v.trim().length > 0 : !!v,
  );

  const clearFilters = () => {
    setFilters({});
    setSearchDraft('');
    setPage(0);
  };

  const showPriority = (p: IssuePriority) =>
    patch({ priorities: filterPriority === p ? undefined : [p], overdue: false });

  const kpiItems: KpiBandItem[] = [
    {
      key: 'total',
      label: t('issues.kpi_total', { defaultValue: 'Open issues' }),
      value: metrics.total,
      sub: t('issues.kpi_total_sub', { defaultValue: 'across all sources' }),
      icon: Inbox,
      tone: metrics.total > 0 ? 'blue' : 'success',
      tintValue: metrics.total > 0,
      onClick: clearFilters,
      ariaLabel: t('issues.kpi_total_aria', { defaultValue: 'Show all open issues' }),
    },
    {
      key: 'overdue',
      label: t('issues.kpi_overdue', { defaultValue: 'Overdue' }),
      value: metrics.overdue,
      sub: t('issues.kpi_overdue_sub', { defaultValue: 'past due date' }),
      icon: AlertTriangle,
      tone: metrics.overdue > 0 ? 'danger' : 'default',
      tintValue: metrics.overdue > 0,
      onClick: () => patch({ overdue: true, priorities: undefined }),
      ariaLabel: t('issues.kpi_overdue_aria', { defaultValue: 'Filter to overdue issues' }),
    },
    {
      key: 'critical',
      label: t('issues.priority_critical', { defaultValue: 'Critical' }),
      value: metrics.critical,
      icon: Flame,
      tone: metrics.critical > 0 ? 'danger' : 'default',
      tintValue: metrics.critical > 0,
      onClick: () => showPriority('critical'),
      ariaLabel: t('issues.kpi_critical_aria', { defaultValue: 'Filter to critical issues' }),
    },
    {
      key: 'high',
      label: t('issues.priority_high', { defaultValue: 'High' }),
      value: metrics.high,
      icon: AlertTriangle,
      tone: metrics.high > 0 ? 'warning' : 'default',
      tintValue: metrics.high > 0,
      onClick: () => showPriority('high'),
      ariaLabel: t('issues.kpi_high_aria', { defaultValue: 'Filter to high priority issues' }),
    },
    {
      key: 'medium',
      label: t('issues.priority_medium', { defaultValue: 'Medium' }),
      value: metrics.medium,
      icon: CircleDot,
      tone: 'blue',
      tintValue: metrics.medium > 0,
      onClick: () => showPriority('medium'),
      ariaLabel: t('issues.kpi_medium_aria', { defaultValue: 'Filter to medium priority issues' }),
    },
    {
      key: 'low',
      label: t('issues.priority_low', { defaultValue: 'Low' }),
      value: metrics.low,
      icon: CircleDot,
      tone: 'default',
      onClick: () => showPriority('low'),
      ariaLabel: t('issues.kpi_low_aria', { defaultValue: 'Filter to low priority issues' }),
    },
  ];

  return (
    <div className="animate-fade-in space-y-5">
      <Breadcrumb
        items={[
          ...(breadcrumbProjectName && activeProjectId
            ? [{ label: breadcrumbProjectName, to: `/projects/${activeProjectId}` }]
            : []),
          { label: t('issues.title', { defaultValue: 'Issue Hub' }) },
        ]}
      />

      <PageHeader
        srTitle={t('issues.title', { defaultValue: 'Issue Hub' })}
        subtitle={t('issues.subtitle', {
          defaultValue:
            'One list of everything open on the project - punch items, NCRs, clashes, mark-ups and coordination topics - so nothing falls between the cracks.',
        })}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {projectId && (
              <IssueRegisterTools
                projectId={projectId}
                filters={filters}
                sort={sortKey}
                onApplyView={(f, s) => {
                  setFilters(f);
                  setSearchDraft(f.q ?? '');
                  setSortKey(s);
                  setPage(0);
                }}
              />
            )}
            <Button
              variant="secondary"
              size="sm"
              onClick={() => refetch()}
              disabled={!projectId}
              icon={<RefreshCw size={14} />}
            >
              {t('common.refresh', { defaultValue: 'Refresh' })}
            </Button>
          </div>
        }
      />

      {!projectId ? (
        <RequiresProject
          emptyHint={t('issues.select_project', {
            defaultValue: 'Open a project first to see its open issues.',
          })}
        >
          {null}
        </RequiresProject>
      ) : (
        <>
          <KpiBand items={kpiItems} columns={6} />

          {/* Source chips - counts per module, click to filter to one source. */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setFilterSource('all')}
              className={clsx(
                'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                filterSource === 'all'
                  ? 'border-oe-blue bg-oe-blue/10 text-oe-blue-text'
                  : 'border-border bg-surface-primary text-content-secondary hover:bg-surface-secondary',
              )}
              aria-pressed={filterSource === 'all'}
            >
              {t('issues.source_all', { defaultValue: 'All sources' })}
              <span className="tabular-nums font-semibold">{metrics.total}</span>
            </button>
            {SOURCE_ORDER.map((source) => {
              const state = sources.find((s) => s.source === source);
              // Hide a source that is disabled and empty (e.g. BCF not wired yet).
              if (state && state.status === 'disabled') return null;
              const meta = SOURCE_META[source];
              const Icon = meta.icon;
              const count = bySource[source] ?? 0;
              const isErr = state?.status === 'error';
              const active = filterSource === source;
              return (
                <button
                  key={source}
                  type="button"
                  onClick={() => setFilterSource(active ? 'all' : source)}
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                    active
                      ? 'border-oe-blue bg-oe-blue/10 text-oe-blue-text'
                      : 'border-border bg-surface-primary text-content-secondary hover:bg-surface-secondary',
                  )}
                  aria-pressed={active}
                  title={
                    isErr
                      ? t('issues.source_failed', { defaultValue: 'This source could not be loaded' })
                      : undefined
                  }
                >
                  <Icon size={14} className="shrink-0" />
                  {t(meta.labelKey, { defaultValue: meta.labelDefault })}
                  {isErr ? (
                    <AlertTriangle size={12} className="text-semantic-error shrink-0" />
                  ) : (
                    <span className="tabular-nums font-semibold">{count}</span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Personal and time buckets - each chip is a server-side filter with its count. */}
          <div className="flex flex-wrap items-center gap-2">
            {BUCKETS.map((bk) => {
              const active = !!filters[bk.key];
              const count = counts && bk.count ? counts[bk.count] : null;
              return (
                <button
                  key={bk.key}
                  type="button"
                  onClick={() => patch({ [bk.key]: !active })}
                  aria-pressed={active}
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                    active
                      ? 'border-oe-blue bg-oe-blue/10 text-oe-blue-text'
                      : 'border-border bg-surface-primary text-content-secondary hover:bg-surface-secondary',
                  )}
                >
                  {t(bk.labelKey, { defaultValue: bk.labelDefault })}
                  {count != null && <span className="tabular-nums font-semibold">{count}</span>}
                </button>
              );
            })}
            {filters.document_id && (
              <button
                type="button"
                onClick={() => patch({ document_id: undefined, file_version_id: undefined })}
                className="inline-flex items-center gap-1.5 rounded-full border border-oe-blue bg-oe-blue/10 px-3 py-1.5 text-xs font-medium text-oe-blue-text"
                title={t('issues.clear_file_filter', { defaultValue: 'Show issues on every file' })}
              >
                {t('issues.filter_on_file', { defaultValue: 'One file only' })} x
              </button>
            )}
            {filters.due_this_week && week && (
              <span className="text-xs text-content-tertiary">
                <DateDisplay value={week.start} /> - <DateDisplay value={week.end} />
              </span>
            )}
          </div>

          {/* Partial-failure banner - some sources loaded, others did not. */}
          {warnings.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2 text-xs text-semantic-warning">
              <AlertTriangle size={14} className="shrink-0" />
              <span>
                {t('issues.partial_warning', {
                  defaultValue:
                    'Some sources could not be loaded, so this list may be incomplete: {{sources}}.',
                  sources: fmtList(warnings
                    .map((w) =>
                      t(SOURCE_META[w.source].labelKey, {
                        defaultValue: SOURCE_META[w.source].labelDefault,
                      }),
                    )),
                })}
              </span>
              <Button variant="ghost" size="sm" onClick={() => refetch()} className="ml-auto">
                <RefreshCw size={12} className="mr-1 shrink-0" />
                {t('common.retry', { defaultValue: 'Retry' })}
              </Button>
            </div>
          )}

          {/* Toolbar: search + filters + sort */}
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="relative max-w-sm flex-1">
              <Search
                size={16}
                className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary"
              />
              <input
                value={searchDraft}
                onChange={(e) => setSearchDraft(e.target.value)}
                onBlur={() => patch({ q: searchDraft.trim() || undefined })}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') patch({ q: searchDraft.trim() || undefined });
                }}
                placeholder={t('issues.search', { defaultValue: 'Search title or owner...' })}
                aria-label={t('issues.search', { defaultValue: 'Search title or owner...' })}
                className={controlCls + ' w-full pl-9'}
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Filter size={14} className="text-content-tertiary" />

              <select
                value={filterStatus}
                onChange={(e) => {
                  const v = e.target.value as IssueStatusBucket | 'all';
                  patch({ statuses: v === 'all' ? undefined : [v] });
                }}
                aria-label={t('issues.filter_status', { defaultValue: 'Status' })}
                className={controlCls}
              >
                <option value="all">{t('issues.all_statuses', { defaultValue: 'All statuses' })}</option>
                <option value="open">{t('issues.status_open', { defaultValue: 'Open' })}</option>
                <option value="in_progress">
                  {t('issues.status_in_progress', { defaultValue: 'In progress' })}
                </option>
                <option value="resolved">
                  {t('issues.status_resolved', { defaultValue: 'Resolved' })}
                </option>
                <option value="closed">{t('issues.status_closed', { defaultValue: 'Closed' })}</option>
              </select>

              <input
                key={`company-${filters.company ?? ''}`}
                defaultValue={filters.company ?? ''}
                onBlur={(e) => patch({ company: e.target.value.trim() || undefined })}
                placeholder={t('issues.filter_company', { defaultValue: 'Company' })}
                aria-label={t('issues.filter_company', { defaultValue: 'Company' })}
                className={controlCls + ' w-36'}
              />
              <input
                key={`location-${filters.location ?? ''}`}
                defaultValue={filters.location ?? ''}
                onBlur={(e) => patch({ location: e.target.value.trim() || undefined })}
                placeholder={t('issues.filter_location', { defaultValue: 'Location' })}
                aria-label={t('issues.filter_location', { defaultValue: 'Location' })}
                className={controlCls + ' w-36'}
              />

              <div className="flex items-center gap-1">
                <ArrowUpDown size={14} className="text-content-tertiary" />
                <select
                  value={sortKey}
                  onChange={(e) => {
                    setSortKey(e.target.value as IssueSortKey);
                    setPage(0);
                  }}
                  aria-label={t('issues.sort_by', { defaultValue: 'Sort by' })}
                  className={controlCls}
                >
                  <option value="priority">
                    {t('issues.sort_priority', { defaultValue: 'Priority' })}
                  </option>
                  <option value="due">{t('issues.sort_due', { defaultValue: 'Due date' })}</option>
                  <option value="created">
                    {t('issues.sort_created', { defaultValue: 'Newest' })}
                  </option>
                </select>
              </div>

              {hasActiveFilters && (
                <Button variant="ghost" size="sm" onClick={clearFilters}>
                  {t('issues.clear_filters', { defaultValue: 'Clear' })}
                </Button>
              )}
            </div>
          </div>

          {/* Body */}
          {isLoading ? (
            <SkeletonTable rows={6} columns={6} />
          ) : isError ? (
            <EmptyState
              icon={<AlertTriangle size={28} strokeWidth={1.5} />}
              title={t('issues.error_title', { defaultValue: 'Could not load issues' })}
              description={t('issues.error_desc', {
                defaultValue: 'None of the issue sources responded. Check your connection and try again.',
              })}
              action={{
                label: t('common.retry', { defaultValue: 'Retry' }),
                onClick: () => refetch(),
              }}
            />
          ) : issues.length === 0 ? (
            <EmptyState
              icon={<Inbox size={28} strokeWidth={1.5} />}
              title={
                hasActiveFilters
                  ? t('issues.empty_filtered_title', { defaultValue: 'No issues match these filters' })
                  : t('issues.empty_title', { defaultValue: 'Nothing open right now' })
              }
              description={
                hasActiveFilters
                  ? t('issues.empty_filtered_desc', {
                      defaultValue: 'Try clearing a filter to widen the list.',
                    })
                  : t('issues.empty_desc', {
                      defaultValue:
                        'Open punch items, NCRs, clashes and mark-up call-outs will appear here as they are raised.',
                    })
              }
              action={
                hasActiveFilters
                  ? {
                      label: t('issues.clear_filters', { defaultValue: 'Clear filters' }),
                      onClick: clearFilters,
                    }
                  : undefined
              }
            />
          ) : (
            <>
              <p className="text-sm text-content-tertiary">
                {t('issues.showing_range', {
                  defaultValue: 'Showing {{from}}-{{to}} of {{total}} issues',
                  from: page * PAGE_SIZE + 1,
                  to: page * PAGE_SIZE + issues.length,
                  total,
                })}
              </p>
              <Card padding="none" className="overflow-x-auto">
                {/* Header */}
                <div className="flex items-center gap-3 border-b border-border-light bg-surface-secondary/30 px-4 py-2.5 text-2xs font-medium uppercase tracking-wider text-content-tertiary min-w-[760px]">
                  <span className="w-24 shrink-0">{t('issues.col_source', { defaultValue: 'Source' })}</span>
                  <span className="flex-1 min-w-0">{t('issues.col_title', { defaultValue: 'Title' })}</span>
                  <span className="w-24 shrink-0 text-center">
                    {t('issues.col_priority', { defaultValue: 'Priority' })}
                  </span>
                  <span className="w-28 shrink-0 text-center">
                    {t('issues.col_status', { defaultValue: 'Status' })}
                  </span>
                  <span className="hidden w-32 shrink-0 md:block">
                    {t('issues.col_assignee', { defaultValue: 'Owner' })}
                  </span>
                  <span className="w-28 shrink-0 text-right">
                    {t('issues.col_due', { defaultValue: 'Due' })}
                  </span>
                  <span className="w-6 shrink-0" />
                </div>

                {issues.map((issue) => (
                  <IssueRow key={issue.id} issue={issue} onOpen={() => navigate(issue.deepLink)} />
                ))}
              </Card>
              {total > PAGE_SIZE && (
                <div className="flex items-center justify-end gap-2">
                  <Button variant="ghost" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                    {t('common.previous', { defaultValue: 'Previous' })}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={(page + 1) * PAGE_SIZE >= total}
                    onClick={() => setPage(page + 1)}
                  >
                    {t('common.next', { defaultValue: 'Next' })}
                  </Button>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

/* --- Row ------------------------------------------------------------------ */

function IssueRow({ issue, onOpen }: { issue: UnifiedIssue; onOpen: () => void }) {
  const { t } = useTranslation();
  const meta = SOURCE_META[issue.source];
  const SourceIcon = meta.icon;
  const overdue = issue.isOverdue ?? false;
  const stale = issue.staleness?.is_stale ?? false;

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onOpen();
        }
      }}
      title={t('issues.open_in_module', { defaultValue: 'Open in its module' })}
      className={clsx(
        'flex cursor-pointer items-center gap-3 border-b border-border-light px-4 py-3 text-sm transition-colors last:border-b-0 min-w-[760px]',
        'hover:bg-surface-secondary/50 focus:outline-none focus-visible:bg-surface-secondary/60',
        overdue && 'bg-semantic-error/10',
      )}
    >
      {/* Source */}
      <span className="w-24 shrink-0">
        <Badge variant={meta.variant} size="sm">
          <SourceIcon size={12} className="mr-1 shrink-0" />
          {t(meta.labelKey, { defaultValue: meta.labelDefault })}
        </Badge>
      </span>

      {/* Title */}
      <span className="flex min-w-0 flex-1 items-center gap-2" title={issue.title}>
        {issue.reference && (
          <span className="shrink-0 font-mono text-xs text-content-tertiary">{issue.reference}</span>
        )}
        <span className="truncate text-content-primary">{issue.title}</span>
        {stale && (
          <span
            data-testid="issue-stale-badge"
            className="inline-flex shrink-0 items-center gap-1 rounded border border-semantic-warning/40 bg-semantic-warning-bg px-1.5 py-0.5 text-2xs font-medium text-semantic-warning"
            title={t('issues.stale_hint', {
              defaultValue: 'Raised on revision {{raised}}; the current revision is {{current}}.',
              raised: issue.staleness?.raised_label ?? '?',
              current: issue.staleness?.current_label ?? '?',
            })}
          >
            <History size={11} className="shrink-0" />
            {t('issues.stale_badge', {
              defaultValue: 'Raised on {{raised}}, now {{current}}',
              raised: issue.staleness?.raised_label ?? '?',
              current: issue.staleness?.current_label ?? '?',
            })}
          </span>
        )}
        {(issue.guestResponses ?? 0) > 0 && (
          <Badge variant="blue" size="sm">
            {t('issues.guest_replies', {
              defaultValue: '{{count}} external replies',
              count: issue.guestResponses,
            })}
          </Badge>
        )}
      </span>

      {/* Priority */}
      <span className="w-24 shrink-0 text-center">
        {issue.priority === 'none' ? (
          <span className="text-content-quaternary">-</span>
        ) : (
          <Badge variant={PRIORITY_BADGE[issue.priority]} size="sm">
            {t(`issues.priority_${issue.priority}`, {
              defaultValue: PRIORITY_LABEL_DEFAULT[issue.priority],
            })}
          </Badge>
        )}
      </span>

      {/* Status */}
      <span className="w-28 shrink-0 text-center">
        <Badge variant={STATUS_BADGE[issue.status]} size="sm">
          {t(`issues.status_${issue.status}`, {
            defaultValue: STATUS_LABEL_DEFAULT[issue.status],
          })}
        </Badge>
      </span>

      {/* Owner */}
      <span className="hidden w-32 shrink-0 truncate text-content-secondary md:block">
        {issue.assignee ? (
          (issue.assigneeName ?? assigneeLabel(issue.assignee)) + (issue.company ? ` / ${issue.company}` : '')
        ) : (
          <span className="text-content-quaternary">
            {t('issues.unassigned', { defaultValue: 'Unassigned' })}
          </span>
        )}
      </span>

      {/* Due */}
      <span
        className={clsx(
          'w-28 shrink-0 text-right tabular-nums',
          overdue ? 'font-medium text-semantic-error' : 'text-content-tertiary',
        )}
      >
        {issue.dueDate ? (
          <span className="inline-flex items-center justify-end gap-1">
            {overdue && <AlertTriangle size={12} className="shrink-0" />}
            <DateDisplay value={issue.dueDate} />
          </span>
        ) : (
          <span className="text-content-quaternary">-</span>
        )}
      </span>

      {/* Open affordance */}
      <span className="w-6 shrink-0 text-content-quaternary">
        <ArrowUpRight size={16} />
      </span>
    </div>
  );
}
