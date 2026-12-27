// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { ProjectColorDot } from './ProjectColorField';
import { projectColor } from '@/shared/lib/projectColor';
import React, { useState, useMemo, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useDialogFocus } from '@/shared/hooks/useDialogFocus';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useLocation, Link } from 'react-router-dom';
import { useOpenProject } from './useOpenProject';
import {
  FolderPlus, FolderOpen, ArrowRight, MoreHorizontal, Copy, Trash2, Archive, ArchiveRestore, ExternalLink,
  Search, ArrowUpDown, Star, Map as MapIcon, CloudSun,
  Building2, DollarSign, Euro, PoundSterling, Globe2, MapPin, Layers, AlertTriangle,
} from 'lucide-react';
import { formatDistanceToNowStrict, isValid as isValidDate, parseISO } from 'date-fns';
import { projectUnitSystem } from './ProjectUnitSystemCard';
import { projectWeatherUnits } from './projectWeatherUnits';
import { Button, Card, Badge, EmptyState, Skeleton, SkeletonGrid, Breadcrumb, ProjectMap, ProjectWeather, FileTypeChips, ConfirmDialog, ModuleGuideButton, RecoveryCard, type LatLng } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { DismissibleInfo, IntroRichText } from '@/shared/ui/DismissibleInfo';
import { useWidgetSettingsStore } from '@/stores/useWidgetSettingsStore';
import { fmtNumber, getIntlLocale, fmtFixed } from '@/shared/lib/formatters';
import { formatSecondaryDate } from '@/shared/lib/secondaryCalendar';
import { toNum } from '@/shared/lib/money';
import { useNameCollator } from '@/shared/lib/collator';
import { getDateFnsLocale } from '@/shared/lib/dateFnsLocale';
import { projectsApi, type Project } from './api';
import { apiGet, apiPatch, apiPost, apiDelete } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useLocalStorage } from '@/shared/hooks/useLocalStorage';
import { matchesSearch } from '@/shared/lib/highlightMatch';
import { CreateProjectModal } from './CreateProjectPage';
import { projectsGuide } from './projectsGuide';
import { ProjectStatusBadge, CURATED_PROJECT_STATUSES, useProjectStatusLabel } from './ProjectStatusBadge';
import { BIMConverterStatusBanner } from '../bim/BIMConverterStatusBanner';
import { getNumberLocale, useSecondaryCalendar } from '@/stores/usePreferencesStore';
import { invalidateProjectLists } from './invalidateProjectLists';
import { DemoSeedingHint } from '@/features/processes/DemoSeedingHint';
import { useDemoScope } from '@/shared/lib/useDemoScope';
import { DemoScopeNotice } from '@/shared/ui/DemoScopeNotice';
import { effectiveEntityId } from '@/features/legal-entities/api';
import { CompanyFilterSelect } from '@/features/legal-entities/CompanyFilterSelect';
import { useCompaniesUi } from '@/features/legal-entities/useCompanies';
import { ProjectFacetSelects } from '@/shared/ui/ProjectFacetSelects';
import {
  FACET_ALL,
  applyProjectFacets,
  isFacetFilterActive,
  type ProjectFacetFilters,
} from '@/shared/lib/projectFacets';

const LIVE_DEFAULT_MIGRATED_KEY = 'oe_projects_filters_live_default';

interface ProjectBOQStats {
  projectId: string;
  boqCount: number;
  totalValue: number;
  hasError?: boolean;
}

type SortOption = 'name_asc' | 'newest' | 'oldest' | 'value';
// The status filter accepts two view sentinels plus any concrete project
// status string: 'all' (every project, archived included), 'active' (every
// non-archived working project), 'archived', or an exact status token
// (on_hold / finished / cancelled / a custom status). It is a free string
// because project.status is free-form on the backend, so the option list is
// built from the curated set UNION whatever statuses the fetched projects
// actually carry (see availableStatuses).
type StatusFilter = string;

const ITEMS_PER_PAGE = 12;

// Concrete statuses the backend GET /projects?status= filter accepts as an
// exact-match server-side filter (its regex). Anything outside this set
// (e.g. 'cancelled' or a custom status) is fetched with the lighter default
// list() - which returns every non-archived project - and narrowed to the
// exact status client-side, so we never trip a 422 on an unrecognised value.
const SERVER_FILTERABLE_STATUSES = new Set(['on_hold', 'finished']);

/**
 * Build the status-filter option list shown in the toolbar dropdown.
 *
 * Mirrors the availableRegions pattern: start from the curated recommended
 * statuses, then UNION any distinct statuses actually present on the fetched
 * projects so a custom/legacy status (set elsewhere) is always selectable and
 * never silently hidden. 'all' + 'active' are the two leading view sentinels;
 * 'archived' keeps its curated slot. Returns the option VALUES only; the
 * caller resolves each to a translated label.
 */
export function buildStatusFilterOptions(
  projectStatuses: Iterable<string | null | undefined>,
): string[] {
  // 'all' and 'active' are view sentinels, not stored statuses. The curated
  // set already carries 'active'/'archived'; keep their lifecycle order and
  // de-duplicate while preserving insertion order.
  const ordered: string[] = ['all', ...CURATED_PROJECT_STATUSES];
  const seen = new Set(ordered);
  for (const s of projectStatuses) {
    const status = (s ?? '').trim();
    if (status && !seen.has(status)) {
      seen.add(status);
      ordered.push(status);
    }
  }
  return ordered;
}

/**
 * Whether any non-default filter or search is currently applied.
 *
 * This drives the "no matching projects" empty state and - critically -
 * keeps the filter toolbar mounted when a filtered fetch (e.g. the Archived
 * view) comes back empty. Without it, an empty Archived list dropped the
 * whole toolbar, stranding the user with no Active/Archived switch (#284).
 */
export function isProjectFilterActive(
  searchQuery: string,
  statusFilter: StatusFilter,
  regionFilter: string,
  facets?: Partial<ProjectFacetFilters>,
): boolean {
  // 'active' is the default view, so it is not a filter the user applied.
  return (
    Boolean(searchQuery) || statusFilter !== 'active' || regionFilter !== 'all' || isFacetFilterActive(facets)
  );
}

// Region tags + colours are derived from actual project data — no
// region-specific list is hard-coded in the default UI per the
// "no country-specific standards or city names in default UI" rule.
// Avatar colours cycle through a palette indexed by region string.
const REGION_AVATAR_PALETTE = [
  'bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300',
  'bg-purple-100 text-purple-700 dark:bg-purple-900/40 dark:text-purple-300',
  'bg-semantic-error-bg text-semantic-error',
  'bg-semantic-warning-bg text-semantic-warning',
  'bg-semantic-success-bg text-semantic-success',
  'bg-cyan-100 text-cyan-700 dark:bg-cyan-900/40 dark:text-cyan-300',
  'bg-surface-secondary text-content-secondary',
];

function getRegionAvatarClass(region?: string): string {
  if (!region) return 'bg-oe-blue-subtle text-oe-blue-text';
  // Stable hash → palette index so the same region always renders the same colour.
  let h = 0;
  for (let i = 0; i < region.length; i++) h = (h * 31 + region.charCodeAt(i)) >>> 0;
  return REGION_AVATAR_PALETTE[h % REGION_AVATAR_PALETTE.length] ?? 'bg-oe-blue-subtle text-oe-blue-text';
}

/**
 * A whole-number amount in the reader's language.
 *
 * This used to be an `Intl.NumberFormat` built at module scope. The language
 * switcher deliberately does not reload the app, so a formatter built when
 * the chunk first loaded kept writing in whatever language the page opened
 * in: a German reader who arrived in English saw `12,550,880` beside rows
 * formatted `12.550.880`. Reading the locale per call is what every other
 * helper in `shared/lib/formatters` already does.
 */
const currencyFmt = { format: (value: number) => fmtNumber(value, 0) };

export function ProjectsPage() {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  // Create project modal
  const [createModalOpen, setCreateModalOpen] = useState(false);
  useEffect(() => {
    const state = location.state as { openCreateModal?: boolean } | null;
    if (state?.openCreateModal) {
      setCreateModalOpen(true);
      window.history.replaceState({}, '');
    }
  }, [location.state]);

  const [searchQuery, setSearchQuery] = useState('');
  // The default view is the working projects. Deleting a project archives it,
  // so a default that included archived rows showed every deleted project as a
  // card that opened on "Project not found"; archived ones now appear only
  // under the explicit Archived (or All) filter.
  const [filters, setFilters] = useLocalStorage('oe_projects_filters', {
    status: 'active' as StatusFilter,
    region: 'all',
    sort: 'newest' as SortOption,
    company: 'all',
    phase: FACET_ALL,
    project_type: FACET_ALL,
  });
  // One-time move for browsers that saved the old 'all' default: without it
  // the deleted projects would stay on screen for every existing user.
  useEffect(() => {
    try {
      if (window.localStorage.getItem(LIVE_DEFAULT_MIGRATED_KEY)) return;
      window.localStorage.setItem(LIVE_DEFAULT_MIGRATED_KEY, '1');
    } catch {
      return;
    }
    if (filters.status === 'all') setFilters((p) => ({ ...p, status: 'active' }));
    // Runs once on mount by design.
  }, []);
  const statusFilter = filters.status;
  const regionFilter = filters.region;
  const sortOption = filters.sort;
  const setStatusFilter = (v: StatusFilter) => setFilters((p) => ({ ...p, status: v }));
  const setRegionFilter = (v: string) => setFilters((p) => ({ ...p, region: v }));
  const setSortOption = (v: SortOption) => setFilters((p) => ({ ...p, sort: v }));
  // Saved filters from before companies existed carry no `company` key.
  const companyFilter = filters.company ?? 'all';
  const setCompanyFilter = (v: string) => setFilters((p) => ({ ...p, company: v }));
  const companiesUi = useCompaniesUi();
  // Settings links here with ?company=<id> from the companies table.
  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get('company');
    if (fromUrl) setFilters((p) => ({ ...p, company: fromUrl }));
    // Runs once on mount by design.
  }, []);
  // Filters saved before #567 have no phase/type; read them as "all".
  const facetFilters: ProjectFacetFilters = useMemo(
    () => ({ phase: filters.phase ?? FACET_ALL, project_type: filters.project_type ?? FACET_ALL }),
    [filters.phase, filters.project_type],
  );
  const setFacetFilters = (v: ProjectFacetFilters) => setFilters((p) => ({ ...p, ...v }));
  const [page, setPage] = useState(1);

  const {
    data: projects,
    isLoading,
    isError: projectsError,
    error: projectsErrorValue,
    refetch: refetchProjects,
  } = useQuery({
    queryKey: ['projects', statusFilter],
    // Fetch by status so archived projects are actually retrieved: the default
    // list endpoint excludes archived, so 'archived' and 'all' must ask for
    // them explicitly. 'active' keeps the lighter default fetch (every
    // non-archived project, custom statuses included). A concrete status the
    // backend filter recognises (on_hold / finished) is fetched server-side;
    // any other concrete status (cancelled / custom) falls back to the default
    // non-archived list and is narrowed client-side, avoiding a 422.
    queryFn: () => {
      if (statusFilter === 'archived') return projectsApi.listByStatus('archived');
      if (statusFilter === 'all') return projectsApi.listByStatus('all');
      if (statusFilter !== 'active' && SERVER_FILTERABLE_STATUSES.has(statusFilter)) {
        return projectsApi.listByStatus(statusFilter);
      }
      return projectsApi.list();
    },
    staleTime: 5 * 60_000,
  });

  /* Demo-data banner: seeded demo projects carry metadata.demo_id. The
     purge action lives in Settings > Advanced too, but new users could not
     find it there ("how do I delete all this pre-created data?"), so the
     projects list - where the demo cards actually confront the user -
     offers it directly to admins. */
  const { data: me } = useQuery({
    queryKey: ['me'],
    queryFn: () => apiGet<{ role?: string }>('/v1/users/me/'),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const demoCount = useMemo(
    () => (projects ?? []).filter((p) => Boolean((p.metadata as Record<string, unknown> | null)?.demo_id)).length,
    [projects],
  );
  const [showPurgeDemo, setShowPurgeDemo] = useState(false);
  const purgeDemoMutation = useMutation({
    mutationFn: () => apiPost<{ deleted: number }>('/v1/projects/demo-data/purge/', {}),
    onSuccess: (data) => {
      setShowPurgeDemo(false);
      invalidateProjectLists(queryClient);
      queryClient.invalidateQueries({ queryKey: ['crm'] });
      addToast({
        type: 'success',
        title: t('settings.demo_data_removed_title', { defaultValue: 'Sample data removed' }),
        message: t('settings.demo_data_removed_message', {
          defaultValue: '{{count}} sample projects were deleted. They will not be recreated on restart.',
          count: data.deleted,
        }),
      });
    },
    onError: (error: Error) => {
      setShowPurgeDemo(false);
      addToast({
        type: 'error',
        title: t('settings.demo_data_remove_failed', { defaultValue: 'Could not remove sample data' }),
        message: error.message,
      });
    },
  });

  /* Map of project_id → uploaded file extensions (rvt/ifc/dwg/pdf/…),
     served by one aggregate endpoint so the cards don't fan out N
     requests. Used to show "has BIM / drawings / docs" chips. */
  const { data: fileTypesByProject } = useQuery({
    queryKey: ['projects-file-types'],
    queryFn: () => apiGet<Record<string, string[]>>('/v1/documents/file-types-by-project/'),
    staleTime: 60_000,
  });

  /* BOQ stats per project — pulled from the single dashboard/cards aggregator
     so the grid does not fan out N requests per project. The endpoint excludes
     archived projects, so archived rows simply show 0 stats (acceptable trade-off:
     archived projects are rarely sorted by value). */
  interface DashboardCard {
    id: string;
    boq_total_value: number | string;
    boq_count: number;
    open_tasks?: number;
    open_rfis?: number;
    safety_incidents?: number;
    progress_pct?: number;
  }
  const projectIdsKey = useMemo(
    () => (projects ? projects.map((p) => p.id).join(',') : ''),
    [projects],
  );
  const {
    data: boqStats,
    error: boqStatsError,
    refetch: refetchBoqStats,
    isFetching: isFetchingBoqStats,
  } = useQuery({
    queryKey: ['projects-dashboard-cards', projectIdsKey],
    queryFn: async () => {
      const cards = await apiGet<DashboardCard[]>('/v1/projects/dashboard/cards/');
      const cardMap = new Map(cards.map((c) => [c.id, c]));
      return (projects ?? []).map((p) => {
        const c = cardMap.get(p.id);
        return {
          projectId: p.id,
          boqCount: c?.boq_count ?? 0,
          totalValue: toNum(c?.boq_total_value),
          hasError: false,
        };
      });
    },
    enabled: !!projects && projects.length > 0,
    staleTime: 60_000,
  });

  // Show a persistent warning if BOQ stats failed to load at the top level.
  // The cards still render via per-project fallback (boqStatsMap.get(id) →
  // undefined → ProjectCard's own fetcher fills in), so the whole page
  // doesn't blank out on a 500 from the rollup endpoint — but the warning
  // banner below makes the partial-data state explicit instead of leaving
  // the cards looking like "no BOQs / €0 value".
  useEffect(() => {
    if (boqStatsError) {
      if (import.meta.env.DEV) console.error('BOQ stats query failed:', boqStatsError);
    }
  }, [boqStatsError]);

  const boqStatsMap = useMemo(() => {
    if (!boqStats) return new Map<string, ProjectBOQStats>();
    return new Map(boqStats.map((s) => [s.projectId, s]));
  }, [boqStats]);

  /* ── Filter + Sort ────────────────────────────────────────────────── */

  const pinnedIds = useProjectContextStore((s) => s.pinnedProjectIds);

  // Project names are user data in whatever language the site works in, so
  // "Name A-Z" has to order them the way THIS reader's language does, not the
  // way the browser's locale happens to.
  const compareNames = useNameCollator();

  // Whether the user's projects span more than one currency. Used to guard
  // the "Value" sort (cross-currency ordering is apples-to-oranges, since
  // there is no cross-project rate table) and to label the stat cards.
  const hasMultipleCurrencies = useMemo(() => {
    if (!projects) return false;
    const set = new Set(projects.map((p) => p.currency || '').filter(Boolean));
    return set.size > 1;
  }, [projects]);

  const demoScope = useDemoScope();
  const demoProjectId = demoScope.projectId;
  const filtered = useMemo(() => {
    if (!projects) return [];
    let list = [...projects];

    // On the hosted demo the open demo's project comes first, alone, until
    // the visitor asks for every demo project.
    if (demoProjectId) {
      list = list.filter((p) => p.id === demoProjectId);
    }

    // Search by name and description
    if (searchQuery) {
      list = list.filter((p) => matchesSearch(searchQuery, p.name, p.description));
    }

    // Status filter. 'active' shows every working (non-archived) project so
    // custom statuses (on hold / finished) stay visible; 'archived' shows only
    // archived; 'all' shows everything; any other value narrows to that exact
    // status. The list is already fetched by status above (server-side where
    // the backend supports it), so this also guards against a stale cache and
    // covers concrete statuses fetched via the broader non-archived list.
    if (statusFilter === 'active') {
      list = list.filter((p) => p.status !== 'archived');
    } else if (statusFilter !== 'all') {
      list = list.filter((p) => p.status === statusFilter);
    }

    // Region filter
    if (regionFilter !== 'all') {
      list = list.filter((p) => p.region === regionFilter);
    }

    // Company filter: a project naming no company belongs to the default one.
    if (companiesUi.multiCompany && companyFilter !== 'all') {
      list =
        companyFilter === 'contacts'
          ? list.filter((p) => !!p.company_contact_id)
          : list.filter((p) => effectiveEntityId(p, companiesUi.defaultEntityId) === companyFilter);
    }
    list = applyProjectFacets(list, facetFilters);

    // Sort — pinned first, then locale priority (en → de → others)
    // so the US and German demo projects anchor the top of the list,
    // then fall through to the user-selected sort option.
    const localePriority = (p: Project): number => {
      if (p.locale === 'en') return 0;
      if (p.locale === 'de') return 1;
      return 2;
    };
    list.sort((a, b) => {
      const aPinned = pinnedIds.includes(a.id) ? 0 : 1;
      const bPinned = pinnedIds.includes(b.id) ? 0 : 1;
      if (aPinned !== bPinned) return aPinned - bPinned;

      const aLoc = localePriority(a);
      const bLoc = localePriority(b);
      if (aLoc !== bLoc) return aLoc - bLoc;

      switch (sortOption) {
        case 'name_asc':
          return compareNames(a.name, b.name);
        case 'newest':
          return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
        case 'oldest':
          return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
        case 'value': {
          // Sorting by value across currencies is apples-to-oranges (no
          // cross-project rate table). When the list spans multiple
          // currencies, group by currency first so each currency's
          // projects are ordered by value among themselves rather than
          // pretending a raw 1_000 JPY outranks 900 EUR.
          if (hasMultipleCurrencies) {
            const aCur = a.currency || '';
            const bCur = b.currency || '';
            if (aCur !== bCur) return aCur.localeCompare(bCur);
          }
          const aVal = boqStatsMap.get(a.id)?.totalValue ?? 0;
          const bVal = boqStatsMap.get(b.id)?.totalValue ?? 0;
          return bVal - aVal;
        }
        default:
          return 0;
      }
    });

    return list;
  }, [projects, demoProjectId, searchQuery, statusFilter, regionFilter, companyFilter, companiesUi.multiCompany, companiesUi.defaultEntityId, facetFilters, sortOption, boqStatsMap, pinnedIds, hasMultipleCurrencies, compareNames]);

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [searchQuery, statusFilter, regionFilter, facetFilters, sortOption]);

  // Pagination
  const totalPages = Math.max(1, Math.ceil(filtered.length / ITEMS_PER_PAGE));
  const paginatedProjects = filtered.slice(
    (page - 1) * ITEMS_PER_PAGE,
    page * ITEMS_PER_PAGE,
  );

  // Whether any non-default filter or search is currently applied. Drives
  // both the "no matching projects" empty state and - critically - keeping
  // the filter toolbar mounted when a filtered view (e.g. Archived) comes
  // back empty, so the user can always switch back to Active. Without this
  // guard an empty Archived view hid the toolbar and trapped the user (#284).
  const hasActiveFilter = isProjectFilterActive(searchQuery, statusFilter, regionFilter, facetFilters);

  // With every project deleted, the default view is empty; the toolbar must
  // still show so the Archived filter (and its Restore buttons) is reachable.
  // Shares its cache with the Archived view itself.
  const { data: archivedWhenEmpty } = useQuery({
    queryKey: ['projects', 'archived'],
    queryFn: () => projectsApi.listByStatus('archived'),
    enabled: statusFilter === 'active' && !!projects && projects.length === 0,
    staleTime: 5 * 60_000,
  });
  const hasArchivedOnly = (archivedWhenEmpty?.length ?? 0) > 0;

  /* ── Stats ────────────────────────────────────────────────────────── */

  const stats = useMemo(() => {
    if (!projects) return null;
    const totalProjects = projects.length;
    const activeProjects = projects.filter((p) => p.status === 'active').length;
    const archivedProjects = projects.filter((p) => p.status === 'archived').length;
    const totalBoqs = boqStats ? boqStats.reduce((s, b) => s + b.boqCount, 0) : 0;
    const avgBoqsPerProject = totalProjects > 0 ? totalBoqs / totalProjects : 0;

    // Money rule (b): BOQ values live in each project's own base currency
    // and there is NO cross-project rate table, so we never blend them into
    // a single scalar. Group totals BY currency; the UI shows per-currency
    // chips when more than one currency is present, or one currency-labelled
    // figure when they all share a currency. Avg is computed per currency
    // over that currency's active projects.
    const currencyOf = new Map(projects.map((p) => [p.id, p.currency || '']));
    interface CurrencyRollup {
      currency: string;
      total: number;
      largest: number;
      activeCount: number;
    }
    const byCurrency = new Map<string, CurrencyRollup>();
    if (boqStats) {
      // Seed active-project counts per currency so the average divides by
      // active projects of THAT currency (matching the legacy semantics).
      for (const p of projects) {
        if (p.status !== 'active') continue;
        const cur = p.currency || '';
        const r =
          byCurrency.get(cur) ??
          ({ currency: cur, total: 0, largest: 0, activeCount: 0 } as CurrencyRollup);
        r.activeCount += 1;
        byCurrency.set(cur, r);
      }
      for (const b of boqStats) {
        if (b.totalValue <= 0) continue;
        const cur = currencyOf.get(b.projectId) || '';
        const r =
          byCurrency.get(cur) ??
          ({ currency: cur, total: 0, largest: 0, activeCount: 0 } as CurrencyRollup);
        r.total += b.totalValue;
        if (b.totalValue > r.largest) r.largest = b.totalValue;
        byCurrency.set(cur, r);
      }
    }
    // Only currencies that actually carry value drive the per-currency UI.
    const valueByCurrency = Array.from(byCurrency.values())
      .filter((r) => r.total > 0)
      .map((r) => ({
        currency: r.currency,
        total: r.total,
        avg: r.activeCount > 0 ? r.total / r.activeCount : 0,
        largest: r.largest,
      }))
      .sort((a, b) => b.total - a.total);
    const multiCurrency = valueByCurrency.length > 1;

    const regions = new Set(projects.map((p) => p.region).filter(Boolean));
    const currencies = new Set(projects.map((p) => p.currency).filter(Boolean));

    const BIM_EXTS = new Set(['rvt', 'ifc', 'skp', 'nwc', 'nwd']);
    const bimProjectCount = fileTypesByProject
      ? projects.filter((p) =>
          (fileTypesByProject[p.id] ?? []).some((ext) =>
            BIM_EXTS.has(ext.toLowerCase()),
          ),
        ).length
      : 0;

    return {
      totalProjects,
      activeProjects,
      archivedProjects,
      totalBoqs,
      avgBoqsPerProject,
      valueByCurrency,
      multiCurrency,
      regionCount: regions.size,
      currencyCount: currencies.size,
      primaryCurrency: currencies.size === 1 ? [...currencies][0] : '',
      bimProjectCount,
    };
  }, [projects, boqStats, fileTypesByProject]);

  const formatBigValue = (v: number) =>
    v >= 1_000_000
      ? `${fmtFixed(v / 1_000_000, 1)}M`
      : v >= 1_000
        ? `${fmtFixed(v / 1_000, 0)}K`
        : currencyFmt.format(v);

  // Render a money figure with its ISO currency code, never a bare number.
  const formatMoney = (v: number, currency: string) =>
    `${formatBigValue(v)}${currency ? ` ${currency}` : ''}`;

  // Available region filter values — only regions actually present in the
  // user's project list (no globally hard-coded country/region inventory).
  const availableRegions = useMemo(() => {
    if (!projects) return ['all'];
    const set = new Set<string>();
    for (const p of projects) if (p.region) set.add(p.region);
    return ['all', ...Array.from(set).sort(compareNames)];
  }, [projects, compareNames]);

  // Available status filter values - the curated recommended set UNION any
  // distinct statuses actually present on the fetched projects (mirrors the
  // availableRegions pattern). This is what lets the dropdown offer every
  // status, including a custom/legacy one, instead of just All/Active/Archived.
  const statusLabel = useProjectStatusLabel();
  const availableStatuses = useMemo(
    () => buildStatusFilterOptions((projects ?? []).map((p) => p.status)),
    [projects],
  );

  /* ── Sort labels ──────────────────────────────────────────────────── */

  const sortOptions: { value: SortOption; label: string; title?: string }[] = [
    { value: 'name_asc', label: t('projects.sort_name', { defaultValue: 'Name A-Z' }) },
    { value: 'newest', label: t('projects.sort_newest', { defaultValue: 'Newest' }) },
    { value: 'oldest', label: t('projects.sort_oldest', { defaultValue: 'Oldest' }) },
    {
      value: 'value',
      label: t('projects.sort_value', { defaultValue: 'Value' }),
      // Value ordering is only meaningful within one currency — there is no
      // cross-project rate table. Flag that when the list spans currencies.
      title: hasMultipleCurrencies
        ? t('projects.sort_value_mixed_hint', {
            defaultValue: 'Sorts by value within each currency (projects span multiple currencies)',
          })
        : t('projects.sort_value', { defaultValue: 'Value' }),
    },
  ];

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb items={[{ label: t('projects.title', 'Projects') }]} />
      {/* Header — the module name + icon live in the global top bar; this
          page renders only the muted subtitle + actions (canon §2). */}
      <PageHeader
        srTitle={t('nav.projects', { defaultValue: 'Projects' })}
        subtitle={
          projects
            ? t('projects.subtitle_count', {
                defaultValue: 'Manage your construction estimation projects ({{count}} total)',
                count: projects.length,
              })
            : t('common.loading', { defaultValue: 'Loading...' })
        }
        actions={
          <div className="flex items-center gap-2">
            {/* "How it works" guide — explains what a project is and how to
                fill it in. Sibling to the primary action so the header reads
                as one control cluster. Its closing CTA opens the create
                modal, matching the guide's "Create your first project" call. */}
            <ModuleGuideButton
              content={projectsGuide}
              onCta={() => setCreateModalOpen(true)}
            />
            <Button
              variant="primary"
              size="sm"
              icon={<FolderPlus size={16} />}
              onClick={() => setCreateModalOpen(true)}
            >
              {t('projects.new_project')}
            </Button>
          </div>
        }
      />

      <DemoScopeNotice scope={demoScope} />

      <DismissibleInfo
        storageKey="projects"
        title={t('projects.intro_title', { defaultValue: "One home for every project's numbers" })}
        more={
          t('projects.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('projects.intro_more')} />
            : undefined
        }
        links={[
          {
            label: t('nav.projects_new', { defaultValue: 'New project' }),
            onClick: () => setCreateModalOpen(true),
          },
          {
            label: t('nav.analytics', { defaultValue: 'Analytics' }),
            onClick: () => navigate('/analytics'),
          },
          {
            label: t('nav.reporting', { defaultValue: 'Reporting' }),
            onClick: () => navigate('/reporting'),
          },
        ]}
      >
        {t('projects.intro_body', {
          defaultValue:
            'Every project you create lands here as a card carrying its BOQ count, total value in its own currency, region and uploaded file types, so you see the whole portfolio at a glance without opening each one. Open a card to reach the project hub, or pin and filter to keep daily work on top. Totals feed Analytics and the role dashboards in Reporting.',
        })}
      </DismissibleInfo>

      {/* Demo-data notice: admins see how to clear the seeded showcase
          projects right where those cards live. */}
      {demoCount > 0 && me?.role === 'admin' && (
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 rounded-lg border border-border bg-surface-elevated px-4 py-3">
          <p className="text-sm text-content-secondary min-w-0">
            {t('projects.demo_banner', {
              defaultValue:
                '{{count}} of these are sample projects, included so you can explore the platform with realistic content. Want to start with an empty workspace? Remove them here. Your own projects are never affected.',
              count: demoCount,
            })}
          </p>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setShowPurgeDemo(true)}
            data-testid="projects-remove-demo"
          >
            {t('settings.remove_demo_action', { defaultValue: 'Remove sample data' })}
          </Button>
        </div>
      )}
      <ConfirmDialog
        open={showPurgeDemo}
        loading={purgeDemoMutation.isPending}
        title={t('settings.remove_demo_confirm_title', { defaultValue: 'Remove sample data?' })}
        message={t('settings.remove_demo_confirm_message', {
          defaultValue:
            'All sample projects and their data will be permanently deleted, including archived ones. This cannot be undone.',
        })}
        confirmLabel={t('settings.remove_demo_action', { defaultValue: 'Remove sample data' })}
        onCancel={() => { if (!purgeDemoMutation.isPending) setShowPurgeDemo(false); }}
        onConfirm={() => purgeDemoMutation.mutate()}
      />

      {/* Stats cards — 4-up portfolio summary, each card with primary
          number + sub-line so no card is sparse. */}
      {stats && projects && projects.length > 0 && (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {/* 1. Total Projects */}
            <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
              <div className="text-2xs font-medium text-content-tertiary uppercase tracking-wider">
                {t('projects.stats_total', { defaultValue: 'Total Projects' })}
              </div>
              <div className="mt-1 text-xl font-semibold text-content-primary tabular-nums leading-none">
                {stats.totalProjects}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-1">
                <Badge variant="success" size="sm" dot>
                  {t('projects.stats_active', {
                    defaultValue: '{{count}} active',
                    count: stats.activeProjects,
                  })}
                </Badge>
                {stats.archivedProjects > 0 && (
                  <Badge variant="neutral" size="sm" dot>
                    {t('projects.stats_archived', {
                      defaultValue: '{{count}} archived',
                      count: stats.archivedProjects,
                    })}
                  </Badge>
                )}
              </div>
            </div>

            {/* 2. Total BOQs */}
            <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
              <div className="text-2xs font-medium text-content-tertiary uppercase tracking-wider">
                {t('projects.stats_boqs', { defaultValue: 'Total BOQs' })}
              </div>
              <div className="mt-1 text-xl font-semibold text-content-primary tabular-nums leading-none">
                {boqStats ? stats.totalBoqs.toLocaleString(getNumberLocale()) : (
                  <Skeleton width={40} height={20} className="inline-block align-middle" />
                )}
              </div>
              <div className="mt-2 text-2xs text-content-tertiary">
                {boqStats && stats.totalProjects > 0
                  ? t('projects.stats_boqs_per_project', {
                      defaultValue: '{{avg}} per project',
                      avg: fmtFixed(stats.avgBoqsPerProject, 1),
                    })
                  : ''}
              </div>
            </div>

            {/* 3. Total Value — never blend currencies into one scalar.
                Single currency → one labelled total. Multiple → "Mixed
                currencies" headline + a per-currency subtotal line. */}
            <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
              <div className="text-2xs font-medium text-content-tertiary uppercase tracking-wider">
                {t('projects.stats_value', { defaultValue: 'Total Value' })}
              </div>
              {!boqStats ? (
                <div className="mt-1 leading-none">
                  <Skeleton width={64} height={20} className="inline-block align-middle" />
                </div>
              ) : stats.valueByCurrency.length === 0 ? (
                <div className="mt-1 text-xl font-semibold text-content-primary tabular-nums leading-none">
                  {currencyFmt.format(0)}
                </div>
              ) : stats.multiCurrency ? (
                <>
                  <div className="mt-1 text-sm font-semibold text-content-primary leading-none">
                    {t('projects.stats_value_mixed', { defaultValue: 'Mixed currencies' })}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1">
                    {stats.valueByCurrency.map((c) => (
                      <span
                        key={c.currency || 'unknown'}
                        className="inline-flex items-center gap-1 rounded-md bg-surface-secondary px-1.5 py-0.5 text-2xs font-semibold tabular-nums text-content-secondary"
                      >
                        {formatBigValue(c.total)}
                        <span className="font-medium text-content-tertiary">
                          {c.currency || t('common.unknown', { defaultValue: 'Unknown' })}
                        </span>
                      </span>
                    ))}
                  </div>
                </>
              ) : (
                <>
                  <div className="mt-1 flex items-baseline gap-1.5 leading-none">
                    <span className="text-xl font-semibold text-content-primary tabular-nums">
                      {formatBigValue(stats.valueByCurrency[0]!.total)}
                    </span>
                    <span className="text-2xs font-semibold uppercase tracking-wider text-content-tertiary">
                      {stats.valueByCurrency[0]!.currency}
                    </span>
                  </div>
                  <div className="mt-2 text-2xs text-content-tertiary">
                    {stats.valueByCurrency[0]!.currency}
                  </div>
                </>
              )}
            </div>

            {/* 4. Avg Project Size — per-currency average; never a blended
                scalar. Single currency → one labelled figure; multiple →
                "Mixed currencies" + per-currency average chips. */}
            <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
              <div className="text-2xs font-medium text-content-tertiary uppercase tracking-wider">
                {t('projects.stats_avg', { defaultValue: 'Avg Project Size' })}
              </div>
              {!boqStats ? (
                <div className="mt-1 leading-none">
                  <Skeleton width={64} height={20} className="inline-block align-middle" />
                </div>
              ) : stats.valueByCurrency.length === 0 ? (
                <div className="mt-1 text-xl font-semibold text-content-primary tabular-nums leading-none">
                  {currencyFmt.format(0)}
                </div>
              ) : stats.multiCurrency ? (
                <>
                  <div className="mt-1 text-sm font-semibold text-content-primary leading-none">
                    {t('projects.stats_value_mixed', { defaultValue: 'Mixed currencies' })}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1">
                    {stats.valueByCurrency.map((c) => (
                      <span
                        key={c.currency || 'unknown'}
                        className="inline-flex items-center gap-1 rounded-md bg-surface-secondary px-1.5 py-0.5 text-2xs font-semibold tabular-nums text-content-secondary"
                      >
                        {formatBigValue(c.avg)}
                        <span className="font-medium text-content-tertiary">
                          {c.currency || t('common.unknown', { defaultValue: 'Unknown' })}
                        </span>
                      </span>
                    ))}
                  </div>
                </>
              ) : (
                <>
                  <div className="mt-1 flex items-baseline gap-1.5 leading-none">
                    <span className="text-xl font-semibold text-content-primary tabular-nums">
                      {formatBigValue(stats.valueByCurrency[0]!.avg)}
                    </span>
                    <span className="text-2xs font-semibold uppercase tracking-wider text-content-tertiary">
                      {stats.valueByCurrency[0]!.currency}
                    </span>
                  </div>
                  <div className="mt-2 text-2xs text-content-tertiary">
                    {stats.valueByCurrency[0]!.largest > 0
                      ? t('projects.stats_largest', {
                          defaultValue: 'Largest {{value}}',
                          value: formatMoney(
                            stats.valueByCurrency[0]!.largest,
                            stats.valueByCurrency[0]!.currency,
                          ),
                        })
                      : ''}
                  </div>
                </>
              )}
            </div>
          </div>

        </>
      )}

      {/* Search + Filters. Stay mounted whenever there are projects OR a
          filter/search is active: a filtered fetch (e.g. Archived) can return
          an empty list, and hiding the toolbar there would strand the user on
          the Archived view with no Active/Archived switch to get back. */}
      {((projects && projects.length > 0) || hasActiveFilter || hasArchivedOnly) && (
        <Card padding="none">
          <div className="flex flex-col gap-2 p-3 sm:flex-row sm:items-center">
            {/* Search */}
            <div className="relative flex-1">
              <div className="pointer-events-none absolute inset-y-0 start-0 flex items-center ps-3 text-content-tertiary">
                <Search size={14} />
              </div>
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={t('projects.search_placeholder', {
                  defaultValue: 'Search projects...',
                })}
                aria-label={t('projects.search_placeholder', { defaultValue: 'Search projects...' })}
                className="oe-input ps-9"
              />
            </div>

            {/* Status filter. Options = curated statuses UNION any custom
                status present on the fetched projects (availableStatuses).
                'all'/'active' are view sentinels with their own labels;
                'archived' keeps its existing filter label; every other
                concrete status resolves through the shared status label. */}
            <div className="relative">
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
                aria-label={t('a11y.projects.status_filter', {
                  defaultValue: 'Filter projects by status',
                })}
                className="oe-select sm:w-36"
              >
                {availableStatuses.map((s) => (
                  <option key={s} value={s}>
                    {s === 'all'
                      ? t('projects.filter_all', { defaultValue: 'All' })
                      : s === 'active'
                        ? t('projects.filter_active', { defaultValue: 'Active' })
                        : s === 'archived'
                          ? t('projects.filter_archived', { defaultValue: 'Archived' })
                          : statusLabel(s)}
                  </option>
                ))}
              </select>
            </div>

            <CompanyFilterSelect value={companyFilter} onChange={setCompanyFilter} />

            {/* Region filter */}
            <div className="relative">
              <select
                value={regionFilter}
                onChange={(e) => setRegionFilter(e.target.value)}
                aria-label={t('a11y.projects.region_filter', {
                  defaultValue: 'Filter projects by region',
                })}
                className="oe-select sm:w-40"
              >
                {availableRegions.map((r) => (
                  <option key={r} value={r}>
                    {r === 'all'
                      ? t('projects.filter_all_regions', { defaultValue: 'All Regions' })
                      : r}
                  </option>
                ))}
              </select>
            </div>

            {/* Phase and project type: options come from the projects themselves. */}
            <ProjectFacetSelects projects={projects ?? []} value={facetFilters} onChange={setFacetFilters} />

            {/* Sort buttons */}
            <div className="flex items-center gap-1 shrink-0">
              {sortOptions.map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setSortOption(opt.value)}
                  title={opt.title}
                  className={`flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium transition-colors ${
                    sortOption === opt.value
                      ? 'bg-oe-blue-subtle text-oe-blue-text'
                      : 'text-content-tertiary hover:text-content-secondary hover:bg-surface-secondary'
                  }`}
                >
                  {opt.label}
                  {sortOption === opt.value && <ArrowUpDown size={10} />}
                </button>
              ))}
            </div>

            {/* Widget toggles — map + weather */}
            <WidgetToggles />
          </div>
        </Card>
      )}

      {/* Results */}
      {isLoading ? (
        <SkeletonGrid items={3} />
      ) : projectsError ? (
        // Genuine fetch failure — surface a recovery affordance instead of
        // the "No projects yet" empty state, which would silently hide an
        // auth/permission/server error behind a create-your-first CTA.
        <RecoveryCard error={projectsErrorValue} onRetry={() => refetchProjects()} />
      ) : filtered.length === 0 && hasActiveFilter ? (
        <EmptyState
          icon={<Search size={28} strokeWidth={1.5} />}
          title={t('projects.no_results', { defaultValue: 'No matching projects' })}
          description={
            statusFilter === 'archived'
              ? t('projects.no_archived_hint', {
                  defaultValue: 'No archived projects. Switch back to active projects below.',
                })
              : t('projects.no_results_hint', {
                  defaultValue: 'Try adjusting your search or filters',
                })
          }
          // Give a one-click escape back to the active list. The filter
          // toolbar above already lets the user switch, but a primary action
          // here makes the way out unmissable from an empty filtered view.
          action={{
            label: t('projects.show_active', { defaultValue: 'Show active projects' }),
            onClick: () => {
              setSearchQuery('');
              setFilters((p) => ({ ...p, status: 'active', region: 'all', company: 'all', phase: FACET_ALL, project_type: FACET_ALL }));
            },
          }}
        />
      ) : !projects || projects.length === 0 ? (
        <div className="space-y-4">
          {/* Surface the BIM converter status here so a fresh-install user
           *  can see at a glance whether RVT/IFC/DWG drag-and-drop will
           *  work BEFORE creating the first project. Dismissible — once
           *  acknowledged it stays out of the way until the user resets
           *  the localStorage flag. */}
          <BIMConverterStatusBanner dismissible />
          {/* Empty-state copy unified per Probe-D P2-11. Title +
              description follow the shared "No {entity} yet" / "Create
              your first {entity}" template; the description retains the
              project-specific elaboration so users understand what a
              project is for. */}
          <DemoSeedingHint />
          <EmptyState
            icon={<FolderOpen size={28} strokeWidth={1.5} />}
            title={t('projects.no_projects', { defaultValue: 'No projects yet' })}
            description={t('projects.no_projects_description', {
              defaultValue:
                'Projects organize your estimates, documents, and team. Create your first project to get started with cost estimation.',
            })}
            action={{
              label: t('projects.create_first', { defaultValue: 'Create your first project' }),
              onClick: () => setCreateModalOpen(true),
            }}
          />
        </div>
      ) : (
        <>
          {/* Rollup-failure banner. The aggregated /v1/projects/dashboard/
              cards endpoint feeds every card's BOQ count + value. When it
              500s the cards still render via per-project fallback (the
              card fetches its own stats), but the user has no idea the
              numbers are partial — they look identical to a zero-data
              project. Surface the failure explicitly with a Retry CTA. */}
          {boqStatsError && (
            <div
              role="status"
              className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2"
            >
              <AlertTriangle
                size={16}
                className="text-semantic-warning shrink-0 mt-0.5"
              />
              <div className="flex-1 min-w-0">
                <p className="text-sm text-semantic-warning">
                  {t('projects.rollup_error', {
                    defaultValue:
                      'Could not load aggregated stats. Showing individual project data only.',
                  })}
                </p>
              </div>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => refetchBoqStats()}
                disabled={isFetchingBoqStats}
              >
                {isFetchingBoqStats
                  ? t('common.loading', { defaultValue: 'Loading...' })
                  : t('common.retry', { defaultValue: 'Retry' })}
              </Button>
            </div>
          )}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {paginatedProjects.map((project, i) => (
              <ProjectCard
                key={project.id}
                project={project}
                boqStats={boqStatsMap.get(project.id)}
                fileTypes={fileTypesByProject?.[project.id] ?? []}
                style={{ animationDelay: `${50 + i * 30}ms` }}
                onDeleted={() => setStatusFilter('active')}
              />
            ))}
          </div>

          {/* Pagination */}
          <div className="mt-6 flex flex-col items-center gap-3">
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <button
                  onClick={() => setPage(1)}
                  disabled={page === 1}
                  className="rounded-lg border border-border-light px-3 py-2 text-sm font-medium text-content-secondary hover:bg-surface-secondary disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                  title={t('common.first_page', { defaultValue: 'First page' })}
                  aria-label={t('common.first_page', { defaultValue: 'First page' })}
                >
                  &laquo;
                </button>
                <button
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  disabled={page === 1}
                  className="rounded-lg border border-border-light px-4 py-2 text-sm font-medium text-content-secondary hover:bg-surface-secondary disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                >
                  {t('common.previous', { defaultValue: 'Previous' })}
                </button>

                {/* Page numbers */}
                {Array.from({ length: totalPages }, (_, i) => i + 1)
                  .filter((p) => p === 1 || p === totalPages || Math.abs(p - page) <= 1)
                  .reduce<(number | 'dots')[]>((acc, p, i, arr) => {
                    if (i > 0 && arr[i - 1] !== undefined && p - (arr[i - 1] as number) > 1) acc.push('dots');
                    acc.push(p);
                    return acc;
                  }, [])
                  .map((item, i) =>
                    item === 'dots' ? (
                      <span key={`dots-${i}`} className="px-1 text-content-quaternary">...</span>
                    ) : (
                      <button
                        key={item}
                        onClick={() => setPage(item as number)}
                        className={`rounded-lg min-w-[40px] py-2 text-sm font-semibold transition-colors ${
                          page === item
                            ? 'bg-oe-blue text-white shadow-sm'
                            : 'border border-border-light text-content-secondary hover:bg-surface-secondary'
                        }`}
                      >
                        {item}
                      </button>
                    ),
                  )}

                <button
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  disabled={page === totalPages}
                  className="rounded-lg border border-border-light px-4 py-2 text-sm font-medium text-content-secondary hover:bg-surface-secondary disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                >
                  {t('common.next', { defaultValue: 'Next' })}
                </button>
                <button
                  onClick={() => setPage(totalPages)}
                  disabled={page === totalPages}
                  className="rounded-lg border border-border-light px-3 py-2 text-sm font-medium text-content-secondary hover:bg-surface-secondary disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                  title={t('common.last_page', { defaultValue: 'Last page' })}
                  aria-label={t('common.last_page', { defaultValue: 'Last page' })}
                >
                  &raquo;
                </button>
              </div>
            )}
            <p className="text-sm text-content-tertiary">
              {t('projects.showing_of', {
                defaultValue: '{{from}}–{{to}} of {{filtered}} projects',
                from: (page - 1) * ITEMS_PER_PAGE + 1,
                to: Math.min(page * ITEMS_PER_PAGE, filtered.length),
                filtered: filtered.length,
              })}
              {hasActiveFilter && filtered.length !== (projects?.length ?? 0)
                ? ` (${t('projects.filtered_from', { defaultValue: 'filtered from {{total}}', total: projects?.length ?? 0 })})`
                : ''}
            </p>
          </div>
        </>
      )}

      <CreateProjectModal
        open={createModalOpen}
        onClose={() => setCreateModalOpen(false)}
      />
    </div>
  );
}

// Exported for the call-site tests of its delete / restore / archive paths.
export function ProjectCard({
  project,
  boqStats,
  fileTypes,
  style,
  onDeleted,
}: {
  project: Project;
  boqStats?: ProjectBOQStats;
  /** Uploaded file extensions for this project (e.g. ['rvt','dwg','pdf']). */
  fileTypes?: string[];
  style?: React.CSSProperties;
  onDeleted?: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const openProject = useOpenProject();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const purgeDialogRef = useRef<HTMLDivElement>(null);
  const isPurgeDialogTopmost = useDialogFocus(purgeDialogRef, confirmDelete);
  const [typedName, setTypedName] = useState('');
  const menuRef = React.useRef<HTMLDivElement>(null);

  // Close dropdown on outside click
  useEffect(() => {
    if (!menuOpen) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [menuOpen]);

  // Escape cancels the permanent-delete confirmation like its Cancel button.
  useEffect(() => {
    if (!confirmDelete) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !isPurgeDialogTopmost()) return;
      setConfirmDelete(false);
      setTypedName('');
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [confirmDelete, isPurgeDialogTopmost]);

  // Close dropdown on Escape key
  useEffect(() => {
    if (!menuOpen) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [menuOpen]);

  const deleteMutation = useMutation({
    mutationFn: () =>
      project.status === 'archived'
        ? apiPost(`/v1/projects/${project.id}/purge/`, { confirm_name: typedName })
        : apiDelete(`/v1/projects/${project.id}`),
    onSuccess: () => {
      setConfirmDelete(false);
      setTypedName('');
      invalidateProjectLists(queryClient);
      addToast({ type: 'success', title: t('projects.deleted', 'Project deleted successfully') });
      onDeleted?.();
    },
    onError: (e: Error) => {
      addToast({
        type: 'error',
        title: t('projects.delete_failed', 'Failed to delete project'),
        message: e.message,
      });
    },
  });

  const duplicateMutation = useMutation({
    mutationFn: () => projectsApi.duplicate(project.id),
    onSuccess: (newProject) => {
      invalidateProjectLists(queryClient);
      addToast({ type: 'success', title: t('projects.duplicated', 'Project duplicated successfully') });
      navigate(`/projects/${newProject.id}`);
    },
    onError: (e: Error) => {
      addToast({
        type: 'error',
        title: t('projects.duplicate_failed', 'Failed to duplicate project'),
        message: e.message,
      });
    },
  });

  const restoreMutation = useMutation({
    mutationFn: () => projectsApi.restore(project.id),
    onSuccess: () => {
      invalidateProjectLists(queryClient);
      addToast({
        type: 'success',
        title: t('toasts.project_restored', { defaultValue: 'Project restored' }),
      });
    },
    onError: (error: Error) => {
      addToast({
        type: 'error',
        title: t('toasts.restore_failed', { defaultValue: 'Failed to restore project' }),
        message: error.message,
      });
    },
  });

  const archiveMutation = useMutation({
    mutationFn: () => apiPatch(`/v1/projects/${project.id}`, { status: 'archived' }),
    onSuccess: () => {
      invalidateProjectLists(queryClient);
      // Offer an immediate Undo — re-activates the project (the canonical
      // un-archive path) so an accidental archive is one click to reverse.
      addToast({
        type: 'success',
        title: t('toasts.project_archived', { defaultValue: 'Project archived successfully' }),
        action: {
          label: t('common.undo', { defaultValue: 'Undo' }),
          onClick: () => restoreMutation.mutate(),
        },
      });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.archive_failed', { defaultValue: 'Failed to archive project' }), message: error.message });
    },
  });

  // The third mirror of the backend's classification registry. It has to name
  // every standard the picker on CreateProjectPage can write, or the project
  // list prints a raw identifier where the card next to it prints a name.
  const standardLabels: Record<string, string> = {
    din276: 'DIN 276',
    nrm: 'NRM',
    masterformat: 'MasterFormat',
    uniformat: 'UniFormat',
    uniclass: 'Uniclass',
    omniclass: 'OmniClass',
    gb50500: 'GB/T',
    tetelrend: 'Tételrend',
    gesn: 'GESN / FER',
    bc3: 'BC3',
    untec: 'UNTEC',
    dpgf: 'DPGF',
    voci: 'VOCI',
    onorm: 'ÖNORM',
    gaeb: 'GAEB',
    sinapi: 'SINAPI',
    sekisan: 'Sekisan',
    kbim: 'KBIM',
    birimfiyat: 'Birim Fiyat',
    nlsfb: 'NL/SfB',
    knr: 'KNR',
    hksmm4: 'HKSMM4',
  };

  // Currency symbol icon — falls back to neutral DollarSign for unknown codes
  // so we never render an empty chip. Tabular currency labels still appear
  // alongside the icon for unambiguous reading.
  const CurrencyIcon =
    project.currency === 'EUR'
      ? Euro
      : project.currency === 'GBP'
        ? PoundSterling
        : DollarSign;

  // Last-modified relative time. We prefer updated_at when present so the
  // freshness signal reflects actual edits rather than only project age.
  // date-fns gracefully degrades for invalid input — guard so a malformed
  // timestamp can't crash the card render.
  const modifiedSource = project.updated_at || project.created_at;
  const modifiedDate = modifiedSource ? parseISO(modifiedSource) : null;
  const relativeModified =
    modifiedDate && isValidDate(modifiedDate)
      ? formatDistanceToNowStrict(modifiedDate, {
          addSuffix: true,
          // Without `locale` date-fns answers in en-US, so this line stayed
          // "3 hours ago" next to an absolute date that was already localised.
          locale: getDateFnsLocale(),
        })
      : null;
  const absoluteModified = modifiedDate && isValidDate(modifiedDate)
    ? modifiedDate.toLocaleDateString(getIntlLocale())
    : '';
  const secondaryCalendar = useSecondaryCalendar();
  const secondaryModified =
    modifiedDate && isValidDate(modifiedDate)
      ? formatSecondaryDate(modifiedDate, getIntlLocale(), secondaryCalendar)
      : '';

  // Variations marker — rendered only when project metadata exposes a
  // non-zero count. Acts as a passive warning chip; clicking the card
  // still opens the project (variations module owns the resolution UI).
  const openVariations = (() => {
    const meta = project.metadata as Record<string, unknown> | undefined;
    const v = meta?.open_variations;
    return typeof v === 'number' && v > 0 ? v : 0;
  })();

  const isArchived = project.status === 'archived';
  const mapEnabled = useWidgetSettingsStore((s) => s.projectMapEnabled);
  const weatherEnabled = useWidgetSettingsStore((s) => s.projectWeatherEnabled);
  const [cardCoords, setCardCoords] = useState<LatLng | null>(
    project.address?.lat && project.address?.lng
      ? { lat: project.address.lat, lng: project.address.lng }
      : null,
  );

  return (
    <Card
      hoverable
      // The only stable hook on a project card. Everything a test could reach
      // for before this was incidental: the title is the one <h3> on the page
      // today and the first neighbouring component to add one silently moves
      // the click somewhere else, with the spec staying syntactically valid.
      // Deliberately not project-card-<id>, because a prefix match on that
      // would also catch project-card-view-on-map on the button inside.
      data-testid="project-card"
      padding="none"
      className={`group relative animate-card-in overflow-hidden rounded-xl bg-gradient-to-b from-surface-elevated to-surface-primary hover:shadow-sm hover:border-oe-blue/40 focus-within:ring-2 focus-within:ring-oe-blue/30 motion-safe:transition-all ${isArchived ? 'cursor-default opacity-90' : 'cursor-pointer'}`}
      style={style}
      // An archived (deleted) project has no page to open: the project route
      // answers 404 for it. Its card offers Restore instead.
      onClick={isArchived ? undefined : () => void openProject(project.id, project.name)}
    >
      {mapEnabled && !isArchived && (
        <div className="relative min-h-24" onClick={(e) => e.stopPropagation()}>
          <ProjectMap
            variant="card"
            lat={project.address?.lat ?? null}
            lng={project.address?.lng ?? null}
            address={project.address?.street}
            city={project.address?.city}
            country={project.address?.country}
            label={[project.address?.city, project.address?.country]
              .filter(Boolean)
              .join(', ')}
            className="rounded-none border-none"
            onResolved={setCardCoords}
          />
          {/* Geo Hub overlay CTA — only when coords are resolved so we
              never ship a deeplink to an unanchored project. Sits over
              the map (top-right) with a glass pill so the underlying
              tiles remain visible. */}
          {cardCoords && (
            <Link
              to={`/projects/${project.id}/geo`}
              onClick={(e) => e.stopPropagation()}
              className="absolute top-2 right-2 z-10 inline-flex items-center gap-1 rounded-full border border-white/40 bg-white/85 px-2.5 py-1 text-2xs font-semibold text-oe-blue shadow-sm backdrop-blur-md transition-all hover:bg-white hover:shadow-md hover:scale-[1.03] focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/60 dark:text-sky-300"
              title={t('projects.card.fly_to_on_map', {
                defaultValue: 'Fly camera to {{name}} on the globe',
                name: project.name,
              })}
              aria-label={t('projects.card.fly_to_on_map', {
                defaultValue: 'Fly camera to {{name}} on the globe',
                name: project.name,
              })}
              data-testid="project-card-view-on-map"
            >
              <Globe2 size={12} strokeWidth={2.25} />
              {t('projects.card.view_on_map', { defaultValue: 'On map' })}
            </Link>
          )}
        </div>
      )}
      <div className="p-4">
        <div className="flex items-start justify-between gap-3">
          <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-sm font-semibold ring-1 ring-inset ring-white/40 dark:ring-white/5 ${getRegionAvatarClass(project.region)}`}>
            {project.name.charAt(0).toUpperCase()}
          </div>
          <div className="flex items-center gap-1.5">
            {/* Surface any non-active status (on hold / finished / cancelled /
                archived) as a coloured pill. Active is the implied default,
                so we omit its badge to keep the common case uncluttered. */}
            {project.status && project.status !== 'active' && (
              <ProjectStatusBadge status={project.status} dot={false} />
            )}
            <PinButton projectId={project.id} />
            <button
              type="button"
              className="flex h-7 w-7 min-h-[44px] min-w-[44px] items-center justify-center rounded-md text-content-tertiary hover:bg-surface-secondary transition-colors"
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpen(!menuOpen);
              }}
              aria-label={t('a11y.projects.card_actions', {
                defaultValue: 'Project actions for {{name}}',
                name: project.name,
              })}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
            >
              <MoreHorizontal size={14} />
            </button>
          </div>
        </div>

        {/* Dropdown menu */}
        {menuOpen && (
          <div
            ref={menuRef}
            className="absolute top-14 right-4 z-20 w-44 rounded-lg border border-border bg-surface-elevated shadow-lg overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            {!isArchived && (
              <button
                onClick={() => {
                  void openProject(project.id, project.name);
                  setMenuOpen(false);
                }}
                className="flex w-full items-center gap-2 px-3 py-2 text-sm text-content-primary hover:bg-surface-secondary transition-colors"
              >
                <ExternalLink size={14} /> {t('common.open', 'Open')}
              </button>
            )}
            <button
              onClick={() => {
                duplicateMutation.mutate();
                setMenuOpen(false);
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-sm text-content-primary hover:bg-surface-secondary transition-colors"
            >
              <Copy size={14} /> {t('common.duplicate', 'Duplicate')}
            </button>
            {project.status === 'archived' ? (
              <button
                onClick={() => {
                  restoreMutation.mutate();
                  setMenuOpen(false);
                }}
                disabled={restoreMutation.isPending}
                className="flex w-full items-center gap-2 px-3 py-2 text-sm text-content-secondary hover:bg-surface-secondary transition-colors disabled:opacity-60"
              >
                <ArchiveRestore size={14} /> {t('common.restore', { defaultValue: 'Restore' })}
              </button>
            ) : (
              <button
                onClick={() => {
                  archiveMutation.mutate();
                  setMenuOpen(false);
                }}
                disabled={archiveMutation.isPending}
                className="flex w-full items-center gap-2 px-3 py-2 text-sm text-content-secondary hover:bg-surface-secondary transition-colors disabled:opacity-60"
              >
                <Archive size={14} /> {t('common.archive', 'Archive')}
              </button>
            )}
            {isArchived && (
              <>
                <div className="h-px bg-border-light" />
                <button
                  onClick={() => {
                    setConfirmDelete(true);
                    setMenuOpen(false);
                  }}
                  className="flex w-full items-center gap-2 px-3 py-2 text-sm text-semantic-error hover:bg-semantic-error-bg transition-colors"
                >
                  <Trash2 size={14} /> {t('projects.delete_permanently', { defaultValue: 'Delete permanently' })}
                </button>
              </>
            )}
          </div>
        )}

        {/* Permanent delete: typed-name confirmation (archived projects only) */}
        {confirmDelete &&
          createPortal(
            <div
              className="fixed inset-0 z-modal flex items-center justify-center bg-black/50 p-4"
              onClick={(e) => e.stopPropagation()}
            >
              <div
                ref={purgeDialogRef}
                role="dialog"
                aria-modal="true"
                aria-labelledby={`purge-title-${project.id}`}
                className="w-full max-w-md rounded-xl bg-surface-elevated p-5 shadow-xl"
              >
                <div className="mb-3 flex items-center gap-3">
                  <div className="flex h-10 w-10 items-center justify-center rounded-full bg-semantic-error-bg">
                    <Trash2 size={20} className="text-semantic-error" />
                  </div>
                  <p id={`purge-title-${project.id}`} className="text-base font-semibold text-content-primary">
                    {t('projects.purge_title', { defaultValue: 'Delete this project permanently?' })}
                  </p>
                </div>
                <p className="mb-2 text-sm text-content-secondary">
                  {t('projects.purge_body', {
                    defaultValue:
                      'This removes the project and everything in it: BOQs, schedules, documents and uploaded files, tasks, finance, procurement, BIM models and all other linked records. The audit log keeps a record of the deletion. This cannot be undone.',
                  })}
                </p>
                <label className="mb-1 block text-xs text-content-tertiary" htmlFor={`purge-${project.id}`}>
                  {t('projects.purge_type_name', {
                    defaultValue: 'Type the project name to confirm: {{name}}',
                    name: project.name,
                  })}
                </label>
                <input
                  id={`purge-${project.id}`}
                  value={typedName}
                  onChange={(e) => setTypedName(e.target.value)}
                  autoFocus
                  className="oe-input mb-4"
                />
                <div className="flex items-center justify-end gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setConfirmDelete(false);
                      setTypedName('');
                    }}
                  >
                    {t('common.cancel', 'Cancel')}
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => deleteMutation.mutate()}
                    loading={deleteMutation.isPending}
                    disabled={typedName.trim() !== project.name.trim()}
                  >
                    {t('projects.delete_permanently', { defaultValue: 'Delete permanently' })}
                  </Button>
                </div>
              </div>
            </div>,
            document.body,
          )}

        <h3 className="oe-card-title mt-4 flex items-center gap-2">
          <ProjectColorDot color={projectColor(project)} />
          <span className="truncate">{project.name}</span>
        </h3>
        {isArchived && (
          <div
            className="mt-2 flex items-center justify-between gap-2 rounded-lg border border-border-light bg-surface-secondary px-3 py-2"
            onClick={(e) => e.stopPropagation()}
          >
            <span className="text-xs text-content-secondary">
              {t('projects.archived_card_hint', {
                defaultValue: 'Deleted. Restore it to open the project again.',
              })}
            </span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => restoreMutation.mutate()}
              loading={restoreMutation.isPending}
              data-testid="project-card-restore"
            >
              {t('common.restore', { defaultValue: 'Restore' })}
            </Button>
          </div>
        )}
        {project.description && (
          <p className="mt-1 text-xs leading-relaxed text-content-secondary line-clamp-2 transition-colors group-hover:text-content-primary/80">
            {project.description}
          </p>
        )}
        <div className="mt-3.5 flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 rounded-full border border-oe-blue/20 bg-oe-blue-subtle px-2 py-0.5 text-2xs font-medium text-oe-blue-text">
            <Building2 size={12} strokeWidth={2.25} />
            {standardLabels[project.classification_standard] ?? project.classification_standard}
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-border-light bg-surface-secondary px-2 py-0.5 text-2xs font-medium text-content-secondary">
            <CurrencyIcon size={12} strokeWidth={2.25} />
            {project.currency}
          </span>
          {project.region && (
            <span className="inline-flex items-center gap-1 rounded-full border border-border-light bg-surface-secondary px-2 py-0.5 text-2xs font-medium text-content-secondary">
              <Globe2 size={12} strokeWidth={2.25} />
              {project.region}
            </span>
          )}
          {project.address?.city && (
            <span className="inline-flex items-center gap-1 rounded-full border border-border-light bg-surface-secondary px-2 py-0.5 text-2xs font-medium text-content-secondary">
              <MapPin size={12} strokeWidth={2.25} />
              {project.address.city}
            </span>
          )}
          {/* Inline fallback: when the map widget is OFF we still want a
              discoverable jump-to-Geo affordance on geo-anchored projects.
              Hidden when the overlay version is already shown above. */}
          {!mapEnabled && cardCoords && !isArchived && (
            <Link
              to={`/projects/${project.id}/geo`}
              onClick={(e) => e.stopPropagation()}
              className="inline-flex items-center gap-1 rounded-full border border-oe-blue/30 bg-oe-blue-subtle px-2 py-0.5 text-2xs font-semibold text-oe-blue-text transition-all hover:bg-oe-blue hover:text-white hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/60"
              title={t('projects.card.fly_to_on_map', {
                defaultValue: 'Fly camera to {{name}} on the globe',
                name: project.name,
              })}
              aria-label={t('projects.card.fly_to_on_map', {
                defaultValue: 'Fly camera to {{name}} on the globe',
                name: project.name,
              })}
              data-testid="project-card-view-on-map-inline"
            >
              <Globe2 size={12} strokeWidth={2.25} />
              {t('projects.card.view_on_map', { defaultValue: 'On map' })}
            </Link>
          )}
          {fileTypes && fileTypes.length > 0 && (
            <div className="ml-auto">
              <FileTypeChips fileTypes={fileTypes} size="md" />
            </div>
          )}
        </div>
      </div>
      {/* Feature row: total cost as the visual anchor — gradient underline,
       *  large tabular numerals, currency code aligned for legibility. */}
      {boqStats && boqStats.boqCount > 0 && boqStats.totalValue > 0 && (
        <div className="relative px-5 pb-3">
          <div className="rounded-xl border border-border-light bg-gradient-to-br from-oe-blue-subtle/60 via-surface-elevated to-surface-elevated px-4 py-3">
            <div className="text-2xs font-medium uppercase tracking-wider text-content-tertiary">
              {t('projects.card_total_value', { defaultValue: 'Total value' })}
            </div>
            <div className="mt-0.5 flex items-baseline gap-1.5">
              <span className="text-xl font-semibold tabular-nums text-content-primary">
                {currencyFmt.format(boqStats.totalValue)}
              </span>
              <span className="text-2xs font-semibold uppercase tracking-wider text-content-tertiary">
                {project.currency}
              </span>
            </div>
          </div>
        </div>
      )}
      <div className="border-t border-border-light px-5 py-3">
        {weatherEnabled && cardCoords && (
          <div className="mb-2" onClick={(e) => e.stopPropagation()}>
            <ProjectWeather
              variant="summary"
              unitSystem={projectWeatherUnits(project) ?? projectUnitSystem(project)}
              lat={cardCoords.lat}
              lng={cardCoords.lng}
            />
          </div>
        )}
        <div className="flex items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {relativeModified && (
              <span
                className="text-2xs text-content-tertiary"
                title={secondaryModified ? `${absoluteModified} / ${secondaryModified}` : absoluteModified}
              >
                {relativeModified}
                {secondaryModified && <span className="block">{secondaryModified}</span>}
              </span>
            )}
            {boqStats && boqStats.boqCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-md bg-surface-secondary px-1.5 py-0.5 text-2xs font-medium text-content-secondary">
                <Layers size={10} strokeWidth={2.25} />
                <span className="tabular-nums">{boqStats.boqCount}</span>
                <span>
                  {t('projects.boq_short', { defaultValue: 'BOQs' })}
                </span>
              </span>
            )}
            {openVariations > 0 && (
              <span
                className="inline-flex items-center gap-1 rounded-md bg-semantic-warning-bg px-1.5 py-0.5 text-2xs font-semibold text-semantic-warning ring-1 ring-semantic-warning/30"
                title={t('projects.card_open_variations', {
                  defaultValue: 'Open variations',
                })}
              >
                <AlertTriangle size={10} strokeWidth={2.25} />
                <span className="tabular-nums">{openVariations}</span>
              </span>
            )}
          </div>
          <ArrowRight
            size={14}
            className="shrink-0 text-content-tertiary transition-transform duration-normal ease-oe group-hover:translate-x-0.5 group-hover:text-oe-blue"
          />
        </div>
      </div>
    </Card>
  );
}

/**
 * WidgetToggles — inline on/off switches for the map + weather widgets.
 *
 * Lives in the filters toolbar next to sort.  State is persisted via
 * `useWidgetSettingsStore`, so the choice sticks across reloads without
 * a server round-trip.
 */
function WidgetToggles() {
  const { t } = useTranslation();
  const mapEnabled = useWidgetSettingsStore((s) => s.projectMapEnabled);
  const weatherEnabled = useWidgetSettingsStore((s) => s.projectWeatherEnabled);
  const toggleMap = useWidgetSettingsStore((s) => s.toggleProjectMap);
  const toggleWeather = useWidgetSettingsStore((s) => s.toggleProjectWeather);

  const btn = (active: boolean) =>
    `flex items-center gap-1 rounded-md px-2 py-1.5 text-2xs font-medium transition-colors ${
      active
        ? 'bg-oe-blue-subtle text-oe-blue-text'
        : 'text-content-tertiary hover:text-content-secondary hover:bg-surface-secondary'
    }`;

  return (
    <div className="flex items-center gap-1 shrink-0 border-l border-border-light pl-2 ml-1">
      <button
        type="button"
        onClick={toggleMap}
        className={btn(mapEnabled)}
        title={t('widget_settings.toggle_map', { defaultValue: 'Toggle project map' })}
      >
        <MapIcon size={12} />
        {t('widget_settings.map', { defaultValue: 'Map' })}
      </button>
      <button
        type="button"
        onClick={toggleWeather}
        className={btn(weatherEnabled)}
        title={t('widget_settings.toggle_weather', { defaultValue: 'Toggle weather forecast' })}
      >
        <CloudSun size={12} />
        {t('widget_settings.weather', { defaultValue: 'Weather' })}
      </button>
    </div>
  );
}

function PinButton({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const togglePinned = useProjectContextStore((s) => s.togglePinned);
  const isPinned = useProjectContextStore((s) => s.pinnedProjectIds.includes(projectId));

  return (
    <button
      className={`flex h-7 w-7 min-h-[44px] min-w-[44px] items-center justify-center rounded-md transition-colors ${
        isPinned
          ? 'text-semantic-warning hover:bg-semantic-warning-bg'
          : 'text-content-tertiary hover:bg-surface-secondary hover:text-content-secondary'
      }`}
      onClick={(e) => {
        e.stopPropagation();
        togglePinned(projectId);
      }}
      title={isPinned ? t('common.unpin', 'Unpin') : t('common.pin', 'Pin')}
    >
      <Star size={14} fill={isPinned ? 'currentColor' : 'none'} />
    </button>
  );
}

