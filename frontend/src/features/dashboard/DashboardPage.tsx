// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useDialogFocus } from '@/shared/hooks/useDialogFocus';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { apiGet, apiPost, apiDelete, type Page } from '@/shared/lib/api';
import { fetchProjectList } from '@/shared/lib/projectList';
import { publicAsset } from '@/shared/lib/publicAsset';
import { APP_VERSION } from '@/shared/lib/version';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { useMeOnboardingQueryKey } from '@/app/layout/meOnboardingQuery';
import { fmtList, fmtFixed } from '@/shared/lib/formatters';
import { SUPPORTED_LANGUAGES } from '@/app/i18n';
import { uploadDocument, fetchDocuments, type DocumentItem } from '@/features/documents/api';
import { CostDatabaseInvite } from '@/features/costs/CostDatabaseInvite';
import {
  FolderPlus,
  ArrowRight,
  Layers,
  Globe,
  Zap,
  ShieldCheck,
  BarChart3,
  Database,
  Sparkles,
  Cpu,
  FileSpreadsheet,
  CheckCircle2,
  Download,
  X,
  Building2,
  Loader2,
  DollarSign,
  FileText,
  Calendar,
  Upload,
  ExternalLink,
  AlertTriangle,
  TrendingUp,
  Users,
  Lightbulb,
  CircleDashed,
  Activity,
  LayoutGrid,
  ChevronDown,
  ChevronUp,
  MapPin,
} from 'lucide-react';
import { Card, CardHeader, CardContent, Button, Badge, Skeleton, ActivityFeed as CrossModuleActivityFeed, EmptyState, ModuleHelpButton, ModuleGuideButton, PartnerLogoBadge } from '@/shared/ui';
import { dashboardGuide } from './dashboardGuide';
import { pricedPositions, type PositionCounts } from './pricedPositions';
import { MultiCurrencyTotal } from '@/shared/ui/MultiCurrencyTotal';
import { WhatsNewCard } from '@/shared/ui/WhatsNewCard';
import { DemoSeedingHint } from '@/features/processes/DemoSeedingHint';
import { CompactProjectCard } from './components/CompactProjectCard';
import { type ProjectPin } from './components/DashboardProjectsMap';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { DashboardLayoutManager } from './DashboardLayoutManager';
import { NextStepStrip } from '@/features/onboarding/NextStepStrip';
import { DASHBOARD_WIDGET_IDS, DASHBOARD_WIDGET_BY_ID } from './widgetRegistry';
import {
  useDashboardLayoutStore,
  reconcileOrder,
  hydrateDashboardLayoutFromServer,
} from '@/stores/useDashboardLayoutStore';
import {
  DashboardRollupProvider,
  useDashboardRollupContext,
} from './context/DashboardRollupContext';
import { useDashboardRollup } from './hooks/useDashboardRollup';
import { getNumberLocale } from '@/stores/usePreferencesStore';

// Static Tailwind class strings (dynamic `lg:col-span-${n}` would be purged).
const DASH_SPAN_CLASS: Record<number, string> = {
  2: 'lg:col-span-2',
  3: 'lg:col-span-3',
  4: 'lg:col-span-4',
  6: 'lg:col-span-6',
};

/* ── Progressive load ─────────────────────────────────────────────────────
 * The dashboard's widget cards are code-split so the page shell + skeletons
 * paint immediately and each widget's JS (and its own data fetch) streams in
 * independently, top-to-bottom, instead of the whole page blocking on one big
 * chunk. Every lazy card below is rendered inside a per-cell <Suspense> in the
 * widget grid; self-hiding cards keep a `null` fallback (see WIDGET_NULL_FALLBACK)
 * so an empty widget never flashes a skeleton before it removes itself.
 * ─────────────────────────────────────────────────────────────────────── */
const InboxPanel = lazy(() => import('@/features/inbox/InboxPanel'));
const BIMCoverageCard = lazy(() => import('./BIMCoverageCard'));
const FinanceSummaryCard = lazy(() =>
  import('./FinanceSummaryCard').then((m) => ({ default: m.FinanceSummaryCard })),
);
const EstimateResourceCard = lazy(() =>
  import('./EstimateResourceCard').then((m) => ({ default: m.EstimateResourceCard })),
);
const DashboardProjectsMap = lazy(() =>
  import('./components/DashboardProjectsMap').then((m) => ({ default: m.DashboardProjectsMap })),
);
const DashboardSitesPanel = lazy(() =>
  import('./components/DashboardSitesPanel').then((m) => ({ default: m.DashboardSitesPanel })),
);
const WeatherSiteWidget = lazy(() =>
  import('./components/NewWidgets').then((m) => ({ default: m.WeatherSiteWidget })),
);
const OperationsSnapshotCard = lazy(() =>
  import('./components/OperationsSnapshotCard').then((m) => ({
    default: m.OperationsSnapshotCard,
  })),
);
const LatestSitePhotosCard = lazy(() =>
  import('./components/LatestSitePhotosCard').then((m) => ({ default: m.LatestSitePhotosCard })),
);
const LabourCostWidget = lazy(() =>
  import('./LabourCostWidget').then((m) => ({ default: m.LabourCostWidget })),
);
const UpcomingMilestonesCard = lazy(() =>
  import('./UpcomingMilestonesCard').then((m) => ({ default: m.UpcomingMilestonesCard })),
);
const RfiTurnaroundCard = lazy(() =>
  import('./RfiTurnaroundCard').then((m) => ({ default: m.RfiTurnaroundCard })),
);
const SubmittalsPendingCard = lazy(() =>
  import('./SubmittalsPendingCard').then((m) => ({ default: m.SubmittalsPendingCard })),
);
const CarbonBudgetCard = lazy(() =>
  import('@/features/carbon/CarbonBudgetCard').then((m) => ({ default: m.CarbonBudgetCard })),
);
const GuaranteesSummaryCard = lazy(() =>
  import('@/features/guarantees/GuaranteesSummaryCard').then((m) => ({ default: m.GuaranteesSummaryCard })),
);
const WipSummaryCard = lazy(() =>
  import('@/features/wip_report/WipSummaryCard').then((m) => ({ default: m.WipSummaryCard })),
);
const InspectionsQualityCard = lazy(() =>
  import('./InspectionsQualityCard').then((m) => ({ default: m.InspectionsQualityCard })),
);
const OnSiteNowCard = lazy(() =>
  import('./OnSiteNowCard').then((m) => ({ default: m.OnSiteNowCard })),
);
const FleetUtilisationCard = lazy(() =>
  import('./FleetUtilisationCard').then((m) => ({ default: m.FleetUtilisationCard })),
);
const SensorAlertsCard = lazy(() =>
  import('./SensorAlertsCard').then((m) => ({ default: m.SensorAlertsCard })),
);
const PunchListQualityCard = lazy(() =>
  import('./PunchListQualityCard').then((m) => ({ default: m.PunchListQualityCard })),
);
const PromoVideos = lazy(() => import('@/features/videos/PromoVideos'));
const RegionalPackCard = lazy(() =>
  import('./RegionalPackCard').then((m) => ({ default: m.RegionalPackCard })),
);
// Both cases cards carry the full playbook catalogue, which must stay out of the entry chunk.
const DashboardCasesCard = lazy(() =>
  import('./DashboardCasesCard').then((m) => ({ default: m.DashboardCasesCard })),
);
const DashboardMarketCasesCard = lazy(() =>
  import('./DashboardMarketCasesCard').then((m) => ({ default: m.DashboardMarketCasesCard })),
);
const AccountingSyncCard = lazy(() =>
  import('@/features/accounting-sync/AccountingSyncCard').then((m) => ({ default: m.AccountingSyncCard })),
);
const ValidationPortfolioCard = lazy(() =>
  import('./ValidationPortfolioCard').then((m) => ({ default: m.ValidationPortfolioCard })),
);

/**
 * Widget ids whose card self-hides internally (renders `null` when its module
 * has no data). These get a `null` Suspense fallback so a still-loading empty
 * widget never flashes a skeleton and then vanishes. Widgets that always render
 * something (inbox, projects map) instead show a WidgetSkeleton while loading.
 */
const WIDGET_NULL_FALLBACK = new Set<string>([
  'finance_summary',
  'estimate_resources',
  'bim_coverage',
  'operations_snapshot',
  'upcoming_milestones',
  'rfi_turnaround',
  'submittals_pending',
  'inspections_quality',
  'punch_quality',
  'guarantees_summary',
  'carbon_budget',
  'accounting_sync',
  'on_site_now',
  'wip_summary',
  'weather_site',
  'labour_cost',
  'latest_photos',
]);

/**
 * Widget ids whose card keeps its own height instead of taking the row's.
 * Every other cell stretches to the tallest card in its grid row, which is
 * right for cards that lay their content out to fill the height. A short fact
 * card sharing a row with a tall one does not: stretched to the height of the
 * market cases card beside it, the regional pack card was mostly empty frame.
 */
const WIDGET_NO_STRETCH = new Set<string>(['regional_pack']);

/**
 * Placeholder shown in a widget's grid cell while its code-split chunk (and
 * first data) load, so the dashboard paints structure immediately instead of a
 * blank gap. Purely visual (no translated text), so it is safe to render before
 * the active locale finishes loading - no useI18nReady() gating needed.
 */
function WidgetSkeleton() {
  return (
    <div
      aria-hidden="true"
      className="h-full min-h-[8rem] w-full animate-pulse rounded-2xl border border-border-subtle bg-surface-muted/40"
    />
  );
}

/* ── Helpers ──────────────────────────────────────────────────────────── */

/**
 * Derive a presentable first name from a signed-in user's email.
 *
 * The auth store only persists the email (no full_name), so we build a
 * friendly label from the local-part: take everything before "@", split on
 * dots / underscores / hyphens / digits, title-case the first usable token,
 * and trim. Returns `undefined` when nothing usable can be derived so the
 * greeting can render name-less - we never expose a raw email or "undefined".
 *
 * Examples:
 *   "artem.boiko@acme.io" → "Artem"
 *   "j_smith42@x.com"     → "J"
 *   "demo@openconstructionerp.com" → "Demo"
 *   "@x.com" / "" / null  → undefined
 */
function deriveGreetingName(email: string | null | undefined): string | undefined {
  if (!email) return undefined;
  const local = email.split('@', 1)[0]?.trim();
  if (!local) return undefined;
  // First token before any common separator; drop trailing digits.
  const token = local
    .split(/[._\-+]/)
    .map((s) => s.replace(/\d+$/, '').trim())
    .find((s) => s.length > 0);
  if (!token) return undefined;
  return token.charAt(0).toUpperCase() + token.slice(1).toLowerCase();
}

/**
 * Pick a friendly first name from a user's profile ``full_name``.
 *
 * Greetings read most naturally with a single given name ("Good morning,
 * Artem"), so we take the first whitespace-separated token of the real name.
 * Returns ``undefined`` for an empty / whitespace-only name so the caller can
 * fall back to {@link deriveGreetingName}. The casing of the stored name is
 * preserved (it is a real name, not a guessed email token).
 */
function firstNameFromFullName(fullName: string | null | undefined): string | undefined {
  const trimmed = (fullName ?? '').trim();
  if (!trimmed) return undefined;
  const first = trimmed.split(/\s+/)[0];
  return first && first.length > 0 ? first : undefined;
}

/* ── Types ────────────────────────────────────────────────────────────── */

interface ProjectSummary {
  id: string;
  name: string;
  description: string;
  region: string;
  classification_standard: string;
  currency: string;
  locale?: string;
  created_at: string;
  // Optional location fields - only present on /v1/projects/ payload
  // when the project has been geocoded. The map widget needs them.
  address?: {
    street?: string | null;
    city?: string | null;
    country?: string | null;
    lat?: number | null;
    lng?: number | null;
  } | null;
}

interface ProjectCardMetrics {
  id: string;
  name: string;
  description: string;
  region: string;
  currency: string;
  classification_standard: string;
  status: string;
  phase: string | null;
  created_at: string | null;
  updated_at: string | null;
  boq_total_value: number | string;
  boq_count: number;
  position_count: number;
  open_tasks: number;
  open_rfis: number;
  safety_incidents: number;
  progress_pct: number;
}

interface BOQWithTotal {
  id: string;
  project_id: string;
  name: string;
  status: string;
  grand_total: number;
  /**
   * Whether this project has any BOQ positions at all, and whether any of
   * them carry a price.
   *
   * These used to be a synthesized ``positions: { total: number }[]`` of
   * length one, which read fine as a boolean but was also *counted* by the
   * Priced positions tile as though it were the position list - one project
   * with 1 priced and 99 unpriced positions counted as 1 of 1. Two booleans
   * cannot be mistaken for a population. The real counts live on the
   * ``boq_summary`` rollup and are passed to the tile directly.
   */
  hasPositions: boolean;
  hasPricedPositions: boolean;
}

/** Per-currency BOQ value subtotal from ``boq_summary.by_currency``. */
interface CurrencyTotal {
  currency: string;
  total_value: string;
}

/**
 * Multi-currency fields the backend adds to the ``boq_summary`` rollup
 * (see backend dashboard/service.py). The shared rollup payload type does
 * not yet declare them, so we read them through this narrow local shape.
 * RULE: across projects with different currencies there is no blended
 * rate - render per-currency chips, never one mixed scalar.
 */
interface BoqCurrencyBreakdown {
  by_currency?: CurrencyTotal[];
  multi_currency?: boolean;
}

interface RegionStat {
  region: string;
  count: number;
}

interface OnboardingStep {
  id: number;
  icon: React.ReactNode;
  titleKey: string;
  titleDefault: string;
  descKey: string;
  descDefault: string;
  buttonKey: string;
  buttonDefault: string;
  done: boolean;
  disabled: boolean;
  onClick: () => void;
}

interface SystemStatusData {
  api: { status: string; version: string };
  database: { status: string; engine?: string; error?: string };
  vector_db: { status: string; engine: string; collections?: number; vectors?: number };
  ai: { providers: { name: string; configured: boolean }[]; configured: boolean };
}

interface DemoCatalogEntry {
  demo_id: string;
  name: string;
  description: string;
  country: string;
  currency: string;
  budget: string;
  type: string;
  sections: number;
  positions: number;
}

interface DemoInstallResult {
  project_id: string;
  project_name: string;
  demo_id: string;
  sections: number;
  positions: number;
  markups: number;
  grand_total: number;
  currency: string;
  schedule_months: number;
}

const COUNTRY_FLAGS: Record<string, string> = {
  DE: '\uD83C\uDDE9\uD83C\uDDEA',
  GB: '\uD83C\uDDEC\uD83C\uDDE7',
  AE: '\uD83C\uDDE6\uD83C\uDDEA',
  FR: '\uD83C\uDDEB\uD83C\uDDF7',
};

const DEMO_TYPE_COLORS: Record<string, string> = {
  Residential: '#2563eb',
  Commercial: '#7c3aed',
  Healthcare: '#dc2626',
  Industrial: '#ca8a04',
  Education: '#16a34a',
};

/* ── Import Demo Modal ─────────────────────────────────────────────────── */

function ImportDemoModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [installingId, setInstallingId] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const isTopmost = useDialogFocus(dialogRef, open);

  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isTopmost()) onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [open, onClose, isTopmost]);

  const { data: catalog } = useQuery({
    queryKey: ['demo-catalog'],
    queryFn: () => apiGet<DemoCatalogEntry[]>('/demo/catalog'),
    enabled: open,
    retry: false,
  });

  const installMutation = useMutation({
    mutationFn: (demoId: string) =>
      apiPost<DemoInstallResult>(`/demo/install/${demoId}`),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
      onClose();
      navigate(`/projects/${result.project_id}`);
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('demo.install_failed', { defaultValue: 'Failed to install demo' }), message: err.message });
    },
    onSettled: () => {
      setInstallingId(null);
    },
  });

  const handleInstall = useCallback(
    (demoId: string) => {
      setInstallingId(demoId);
      installMutation.mutate(demoId);
    },
    [installMutation],
  );

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-modal flex items-center justify-center">
      {/* Backdrop */}
      <div
        className="absolute inset-0 bg-black/70 backdrop-blur-lg"
        aria-hidden="true"
        onClick={onClose}
      />

      {/* Modal */}
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="demo-modal-title" className="relative z-10 w-full max-w-2xl mx-4 rounded-xl bg-surface-primary shadow-2xl border border-border-light animate-card-in">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-border-light">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-oe-blue-subtle">
              <Download size={16} className="text-oe-blue" strokeWidth={2} />
            </div>
            <div>
              <h3 id="demo-modal-title" className="oe-section-title">
                {t('demo.modal_title', 'Import Demo Project')}
              </h3>
              <p className="text-xs text-content-tertiary">
                {t('demo.modal_subtitle', 'Install a complete project with BOQ, schedule, budget, and tendering')}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary hover:bg-surface-secondary transition-colors"
            aria-label={t('common.close', { defaultValue: 'Close' })}
          >
            <X size={16} />
          </button>
        </div>

        {/* Demo cards */}
        <div className="p-6 space-y-3 max-h-[60vh] overflow-y-auto">
          {!catalog ? (
            <div className="space-y-3">
              {[1, 2, 3].map((i) => (
                <Skeleton key={i} height={80} className="w-full" rounded="lg" />
              ))}
            </div>
          ) : (
            catalog.map((demo) => {
              const isInstalling = installingId === demo.demo_id;
              const typeColor = DEMO_TYPE_COLORS[demo.type] || '#6b7280';
              return (
                <div
                  key={demo.demo_id}
                  className="flex items-center gap-4 rounded-lg border border-border-light p-4 transition-all hover:border-oe-blue/30 hover:bg-surface-secondary/50"
                >
                  {/* Icon + flag */}
                  <div className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-surface-secondary">
                    <Building2
                      size={20}
                      strokeWidth={1.5}
                      style={{ color: typeColor }}
                    />
                    <span className="absolute -bottom-1 -right-1 text-sm leading-none">
                      {COUNTRY_FLAGS[demo.country] || ''}
                    </span>
                  </div>

                  {/* Info */}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold text-content-primary truncate">
                        {demo.name}
                      </span>
                      <Badge variant="blue" size="sm">
                        {demo.budget}
                      </Badge>
                    </div>
                    <p className="mt-0.5 text-xs text-content-tertiary line-clamp-1">
                      {demo.description}
                    </p>
                    <div className="mt-1 flex items-center gap-3 text-2xs text-content-quaternary">
                      <span>{demo.type}</span>
                      <span>{demo.sections} {t('demo.sections', { defaultValue: 'sections' })}</span>
                      <span>{demo.positions} {t('demo.positions', { defaultValue: 'positions' })}</span>
                      <span>{demo.currency}</span>
                    </div>
                  </div>

                  {/* Install button */}
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={installingId !== null}
                    onClick={() => handleInstall(demo.demo_id)}
                    icon={
                      isInstalling ? (
                        <Loader2 size={14} className="animate-spin" />
                      ) : (
                        <Download size={14} />
                      )
                    }
                  >
                    {isInstalling
                      ? t('demo.installing', 'Installing...')
                      : t('demo.install', 'Install')}
                  </Button>
                </div>
              );
            })
          )}

          {installMutation.isError && (
            <div className="rounded-lg bg-semantic-error-bg p-3 text-xs text-semantic-error">
              {t('demo.install_error', 'Failed to install demo project. Please try again.')}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── Onboarding Steps ──────────────────────────────────────────────────── */

function OnboardingSteps({
  projects,
  regionStats,
  boqs,
  vectorCount,
}: {
  projects?: ProjectSummary[];
  regionStats?: RegionStat[];
  boqs?: BOQWithTotal[];
  vectorCount?: number;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [demoModalOpen, setDemoModalOpen] = useState(false);

  const hasDatabase = Boolean(regionStats && regionStats.length > 0);
  const hasProjects = Boolean(projects && projects.length > 0);
  const hasBoqs = Boolean(boqs && boqs.length > 0);
  const hasVectors = Boolean(vectorCount && vectorCount > 0);
  const hasQuantities = Boolean(boqs && boqs.some((b) => b.hasPricedPositions));

  const aiConfigured = (() => {
    try {
      return Boolean(localStorage.getItem('oe_ai_provider'));
    } catch {
      return false;
    }
  })();

  const completedCount = [
    hasDatabase,
    hasVectors,
    aiConfigured,
    hasProjects,
    hasBoqs,
    hasQuantities,
  ].filter(Boolean).length;

  const TOTAL_STEPS = 6;

  const steps: OnboardingStep[] = [
    {
      id: 1,
      icon: <Database size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_load_db',
      titleDefault: 'Load Cost Database',
      descKey: 'dashboard.step_load_db_desc',
      descDefault: 'Import regional pricing data with 55,000+ items',
      buttonKey: 'dashboard.import_database',
      buttonDefault: 'Import Database',
      done: hasDatabase,
      disabled: false,
      onClick: () => navigate('/costs/import'),
    },
    {
      id: 2,
      icon: <Sparkles size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_ai_search',
      titleDefault: 'Enable AI Search',
      descKey: 'dashboard.step_ai_search_desc',
      descDefault: 'Generate vector embeddings for semantic cost matching',
      buttonKey: 'dashboard.configure',
      buttonDefault: 'Configure',
      done: hasVectors,
      disabled: !hasDatabase,
      onClick: () => navigate('/costs/import'),
    },
    {
      id: 3,
      icon: <Cpu size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_connect_ai',
      titleDefault: 'Connect AI',
      descKey: 'dashboard.step_connect_ai_desc',
      descDefault: 'Add your API keys for AI-powered estimation',
      buttonKey: 'dashboard.add_api_keys',
      buttonDefault: 'Add API Keys',
      done: aiConfigured,
      disabled: false,
      onClick: () => navigate('/settings'),
    },
    {
      id: 4,
      icon: <FolderPlus size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_create_project',
      titleDefault: 'Create Project',
      descKey: 'dashboard.step_create_project_desc',
      descDefault: 'Start your first construction estimation project',
      buttonKey: 'dashboard.new_project',
      buttonDefault: 'New Project',
      done: hasProjects,
      disabled: false,
      onClick: () => navigate('/projects/new'),
    },
    {
      id: 5,
      icon: <FileSpreadsheet size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_build_boq',
      titleDefault: 'Build Your BOQ',
      descKey: 'dashboard.step_build_boq_desc',
      descDefault: 'Create a Bill of Quantities with AI assistance',
      buttonKey: 'dashboard.create_boq',
      buttonDefault: 'Create BOQ',
      done: hasBoqs,
      disabled: !hasProjects,
      onClick: () => navigate(hasProjects ? '/projects' : '/projects/new'),
    },
    {
      id: 6,
      icon: <BarChart3 size={22} strokeWidth={1.5} />,
      titleKey: 'dashboard.step_set_quantities',
      titleDefault: 'Set Quantities',
      descKey: 'dashboard.step_set_quantities_desc',
      descDefault: 'Add quantities and unit rates to your BOQ positions',
      buttonKey: 'dashboard.open_boq',
      buttonDefault: 'Open BOQ',
      done: hasQuantities,
      disabled: !hasBoqs,
      onClick: () => {
        if (boqs && boqs.length > 0) {
          navigate(`/boq/${boqs[0]!.id}`);
        } else {
          navigate('/projects');
        }
      },
    },
  ];

  return (
    <div>
      {/* Nothing imported yet, so the checklist opens with the one thing that
          unblocks the rest. Same invitation the /costs page shows, in its band
          density, and it leaves on its own the moment `hasDatabase` turns true
          - no second query, no permanent advertisement. */}
      {!hasDatabase && (
        <div className="mb-5 animate-card-in" style={{ animationDelay: '60ms' }}>
          <CostDatabaseInvite
            variant="compact"
            onImport={() => navigate('/costs/import')}
          />
        </div>
      )}

      {/* Section header */}
      <div
        className="mb-5 flex items-center justify-between animate-card-in"
        style={{ animationDelay: '80ms' }}
      >
        <div className="flex items-center gap-3">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-oe-blue-subtle">
            <Zap size={14} className="text-oe-blue" strokeWidth={2} />
          </div>
          <h2 className="oe-section-title">
            {t('dashboard.getting_started', { defaultValue: 'Getting Started' })}
          </h2>
          <Badge variant="blue" size="sm">
            {completedCount}/{TOTAL_STEPS}
          </Badge>
        </div>
      </div>

      {/* Progress bar */}
      <div
        className="mb-5 animate-card-in"
        style={{ animationDelay: '100ms' }}
      >
        <div className="h-1.5 w-full rounded-full bg-surface-secondary overflow-hidden">
          <div
            className="h-full rounded-full transition-all duration-slow ease-oe"
            style={{
              width: `${(completedCount / TOTAL_STEPS) * 100}%`,
              background: 'linear-gradient(90deg, var(--oe-blue), #5856d6)',
            }}
          />
        </div>
      </div>

      {/* Step cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6">
        {steps.map((step, index) => (
          <div
            key={step.id}
            className="animate-card-in"
            style={{ animationDelay: `${120 + index * 60}ms` }}
          >
            <Card
              padding="none"
              hoverable={!step.disabled}
              className={`relative overflow-hidden h-full flex flex-col ${step.done ? 'opacity-75' : ''} ${step.disabled ? 'opacity-50' : ''}`}
            >
              {/* Completed overlay checkmark */}
              {step.done && (
                <div className="absolute top-3 right-3 z-10">
                  <div className="flex h-6 w-6 items-center justify-center rounded-full bg-semantic-success">
                    <CheckCircle2 size={14} className="text-content-inverse" strokeWidth={2.5} />
                  </div>
                </div>
              )}

              <div className="flex flex-1 flex-col p-5">
                {/* Step number + icon row */}
                <div className="mb-4 flex items-center gap-3">
                  <div
                    className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
                      step.done
                        ? 'bg-semantic-success-bg text-semantic-success'
                        : 'bg-oe-blue-subtle text-oe-blue-text'
                    }`}
                  >
                    {step.id}
                  </div>
                  <div
                    className={`${step.done ? 'text-semantic-success' : 'text-content-tertiary'}`}
                  >
                    {step.icon}
                  </div>
                </div>

                {/* Title */}
                <h4 className="text-sm font-semibold text-content-primary leading-snug">
                  {t(step.titleKey, { defaultValue: step.titleDefault })}
                </h4>

                {/* Description */}
                <p className="mt-1.5 flex-1 text-xs leading-relaxed text-content-tertiary">
                  {t(step.descKey, { defaultValue: step.descDefault })}
                </p>

                {/* CTA button(s) */}
                <div className="mt-4">
                  {step.id === 4 && !step.done ? (
                    <div className="flex gap-1.5">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={step.onClick}
                        className="flex-[3]"
                        icon={<ArrowRight size={14} strokeWidth={2} />}
                        iconPosition="right"
                      >
                        {t(step.buttonKey, { defaultValue: step.buttonDefault })}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setDemoModalOpen(true)}
                        className="flex-1 !px-2"
                        title={t('demo.import_demo', 'Import Demo')}
                        icon={<Download size={14} strokeWidth={2} />}
                      >
                        {t('dashboard.demo', { defaultValue: 'Demo' })}
                      </Button>
                    </div>
                  ) : (
                    <Button
                      variant={step.done ? 'ghost' : 'secondary'}
                      size="sm"
                      disabled={step.disabled}
                      onClick={step.onClick}
                      className="w-full"
                      icon={
                        step.done ? (
                          <CheckCircle2 size={14} strokeWidth={2} />
                        ) : (
                          <ArrowRight size={14} strokeWidth={2} />
                        )
                      }
                      iconPosition="right"
                    >
                      {step.done
                        ? t('dashboard.completed', { defaultValue: 'Completed' })
                        : t(step.buttonKey, { defaultValue: step.buttonDefault })}
                    </Button>
                  )}
                </div>
              </div>

              {/* Bottom accent line */}
              <div
                className="h-0.5 w-full"
                style={{
                  background: step.done
                    ? 'var(--oe-success)'
                    : step.disabled
                      ? 'var(--oe-border-light)'
                      : 'linear-gradient(90deg, var(--oe-blue), #5856d6)',
                  opacity: step.done ? 1 : step.disabled ? 0.3 : 0.6,
                }}
              />
            </Card>
          </div>
        ))}
      </div>

      {/* Demo import modal */}
      <ImportDemoModal open={demoModalOpen} onClose={() => setDemoModalOpen(false)} />
    </div>
  );
}

/* ── KPI Ribbon ────────────────────────────────────────────────────────── */

interface ScheduleSummary {
  id: string;
  project_id: string;
  name: string;
  status: string;
}

function KpiRibbon({
  loaded,
  activeEstimates,
  scheduleCount,
  projects,
  byCurrency,
  multiCurrency,
  positionCounts,
}: {
  /** False while the rollup behind these tiles is still in flight; every
   *  tile renders its skeleton rather than a zero. */
  loaded: boolean;
  /**
   * Non-archived BOQs in scope, straight from ``boq_summary.active_boqs``.
   * This used to be counted off the synthesized ``allBoqs`` stubs, which hold
   * ONE entry per project rather than one per BOQ - so the tile reported the
   * number of projects, and scoping it to a single project would have read
   * "1 estimate" no matter how many that project has.
   */
  activeEstimates: number;
  /** Schedules in scope, from ``schedule_critical.total_schedules``. */
  scheduleCount: number;
  projects?: ProjectSummary[];
  /** Per-currency BOQ value subtotals from the rollup. */
  byCurrency?: CurrencyTotal[];
  /** True when projects span more than one currency. */
  multiCurrency?: boolean;
  /**
   * Real position totals from the ``boq_summary`` rollup, for the Priced
   * positions tile. ``undefined`` while the rollup is in flight.
   */
  positionCounts?: PositionCounts;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  // After 8 seconds of loading, show a static "--" instead of the infinite
  // shimmer so the demo VPS does not look broken when the rollup times out.
  const [showFallback, setShowFallback] = useState(false);
  useEffect(() => {
    if (loaded) { setShowFallback(false); return; }
    const timer = setTimeout(() => setShowFallback(true), 8000);
    return () => clearTimeout(timer);
  }, [loaded]);

  // Per-currency value buckets straight from the backend rollup. Summing
  // amounts across currencies into one scalar is financially meaningless
  // (no cross-project rate table), so the Total Value tile renders one
  // labelled total when everything shares a currency, or per-currency
  // chips when ``multiCurrency`` is true.
  const currencyTotals = useMemo<CurrencyTotal[]>(() => {
    if (byCurrency && byCurrency.length > 0) return byCurrency;
    return [];
  }, [byCurrency]);

  // Share of positions carrying a price, from the rollup's own position
  // counts. It used to be derived from the synthesized ``positions`` stub,
  // which holds one flag per project rather than one entry per position, so
  // a project with 1 priced and 99 unpriced positions computed 1/1 = 100%.
  // ``null`` = nothing to measure yet, rendered as an empty state below.
  const priced = useMemo(() => pricedPositions(positionCounts), [positionCounts]);

  // Fallback currency for the rare case the rollup has no per-currency
  // buckets yet (no priced BOQs) \u2014 only used to label a zero figure.
  const fallbackCurrency =
    currencyTotals[0]?.currency ?? projects?.[0]?.currency ?? 'EUR';

  // Compact currency formatter using Intl.NumberFormat \u2014 handles every ISO
  // 4217 code natively (BRL, INR, JPY, etc.). For values \u2265 1M we use the
  // built-in compact notation; below that, the currency's own minor units. The
  // ISO code is ALWAYS rendered next to the figure (Intl currency style emits
  // the symbol/code), so a per-currency chip is never ambiguous.
  //
  // Below the threshold the decimals are deliberately NOT stated here. This
  // read `maximumFractionDigits: compact ? 1 : 2` with no floor under it, which
  // looks like "two decimals" and is not: with no `minimumFractionDigits` the
  // engine takes the floor from the currency itself, so the ceiling only ever
  // bit the currencies whose own count is not two. The tile printed a tenth of
  // a yen, a unit the yen does not have, and dropped the third digit of a
  // dinar, a unit the dinar does. EUR and USD render identically either way,
  // which is why it read as correct for as long as it did. Saying nothing
  // leaves the count to the currency, which is the one thing that knows it.
  const formatMoney = (raw: number | string | null | undefined, code: string) => {
    // Harden against backend Decimal-strings sneaking past TypeScript: any
    // string that can't be parsed degrades to 0 rather than crashing.
    const value = typeof raw === 'number' ? raw : Number(raw ?? 0);
    if (!Number.isFinite(value)) return `0 ${code}`;
    try {
      const compact = value >= 1_000;
      return new Intl.NumberFormat(getNumberLocale(), {
        style: 'currency',
        currency: code,
        // A ceiling belongs to compact notation, where one decimal is the
        // point of compacting. It does not belong to the full-length figure.
        ...(compact ? { notation: 'compact' as const, minimumFractionDigits: 0, maximumFractionDigits: 1 } : {}),
      }).format(value);
    } catch {
      // Unknown currency code \u2014 fall back to raw number with code suffix.
      return `${value.toFixed(2)} ${code}`;
    }
  };

  // The Total Value tile value: a single labelled figure when all projects
  // share one currency, or comma-joined per-currency chips when they don't.
  // ``null`` means "still loading" (skeleton); an empty bucket list shows a
  // labelled zero.
  const totalValueDisplay = useMemo<string | null>(() => {
    if (!loaded) return null;
    if (currencyTotals.length === 0) return formatMoney(0, fallbackCurrency);
    return currencyTotals
      .map((ct) => formatMoney(ct.total_value, ct.currency))
      .join(' \u00b7 ');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded, currencyTotals, fallbackCurrency]);

  const cards = [
    {
      icon: <DollarSign size={20} strokeWidth={1.75} />,
      value: totalValueDisplay,
      sublabel: multiCurrency
        ? t('dashboard.kpi_multi_currency', { defaultValue: 'multi-currency' })
        : '',
      label: t('dashboard.kpi_total_value', { defaultValue: 'Total Value' }),
      color: 'text-oe-blue',
      bg: 'bg-oe-blue-subtle',
    },
    {
      icon: <FileText size={20} strokeWidth={1.75} />,
      value: loaded ? `${activeEstimates}` : null,
      sublabel: loaded
        ? t('dashboard.kpi_estimates_unit', { defaultValue: 'estimates' })
        : '',
      label: t('dashboard.kpi_active_estimates', { defaultValue: 'Active Estimates' }),
      color: 'text-violet-600 dark:text-violet-400',
      bg: 'bg-violet-500/10',
    },
    {
      icon: <Calendar size={20} strokeWidth={1.75} />,
      value: loaded ? `${scheduleCount}` : null,
      sublabel: loaded
        ? scheduleCount > 0
          ? t('dashboard.kpi_schedule_active', { defaultValue: 'active' })
          : t('dashboard.kpi_no_schedules', { defaultValue: 'No schedules' })
        : '',
      label: t('dashboard.kpi_schedule', { defaultValue: 'Schedule Status' }),
      color: 'text-cyan-600 dark:text-cyan-400',
      bg: 'bg-cyan-500/10',
    },
    {
      icon: <ShieldCheck size={20} strokeWidth={1.75} />,
      // The percentage appears only when there are enough positions behind it
      // to mean something; below that the dashed circle reads as "not
      // measured". It covers an empty BOQ and a two-line BOQ alike, which is
      // the point - "50%" over two positions is arithmetically true and
      // useless, and the proxy this tile used to read rendered 1 of 1 as
      // 100%, in green.
      value: positionCounts === undefined || priced === null
        ? null
        : priced.pct !== null
          ? `${priced.pct}%`
          : (<CircleDashed size={20} strokeWidth={1.75} className="text-content-quaternary opacity-70" />),
      // The counts are shown at every size, including "0 of 0 priced". They
      // say what the percentage would have said, without the false
      // precision, so zero needs no special case of its own.
      sublabel: positionCounts === undefined || priced === null
        ? ''
        : t('dashboard.kpi_priced_of', {
            defaultValue: '{{priced}} of {{total}} priced',
            priced: priced.priced,
            total: priced.total,
          }),
      // Renamed 2026-05-11 from "Quality Score" → "Priced positions".
      // Previously the label implied DIN/NRM validation but the math was
      // just `positions_with_unit_rate / total_positions`. The renamed tile
      // is accurate to what it measures.
      label: t('dashboard.kpi_priced_positions', { defaultValue: 'Priced positions' }),
      // No percentage, no colour verdict. A green tile over four positions
      // would be the same overclaim in a different form.
      color: priced?.pct != null && priced.pct >= 80 ? 'text-semantic-success' : priced?.pct != null && priced.pct >= 50 ? 'text-[#b45309]' : 'text-content-tertiary',
      bg: priced?.pct != null && priced.pct >= 80 ? 'bg-semantic-success-bg' : priced?.pct != null && priced.pct >= 50 ? 'bg-semantic-warning-bg' : 'bg-surface-secondary',
      // An empty BOQ sends the user to the BOQ editor, which is where
      // positions and rates are written. It used to send them to /validation,
      // left over from when this tile was called "Quality Score".
      onClick: priced !== null && priced.total === 0 ? () => navigate('/boq') : undefined,
    },
  ];

  return (
    <div
      className="mb-8 grid grid-cols-2 gap-3 lg:grid-cols-4 animate-card-in"
      style={{ animationDelay: '50ms' }}
      data-testid="dashboard-tour-kpi-ribbon"
    >
      {cards.map((card, i) => {
        const clickable = 'onClick' in card && typeof card.onClick === 'function';
        const TileTag = clickable ? 'button' : 'div';
        return (
          <TileTag
            key={`${card.label}-${i}`}
            type={clickable ? 'button' : undefined}
            onClick={clickable ? card.onClick : undefined}
            className={`group flex w-full items-center gap-3 rounded-xl border border-border-light bg-surface-elevated/90 p-4 text-left shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm animate-stagger-in ${
              clickable ? 'cursor-pointer focus:outline-none focus:ring-2 focus:ring-oe-blue/30' : ''
            }`}
            style={{ animationDelay: `${80 + i * 50}ms` }}
          >
            <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${card.bg} ${card.color} transition-transform duration-normal ease-oe group-hover:scale-105`}>
              {card.icon}
            </div>
            <div className="min-w-0">
              <div className="flex items-baseline gap-1.5">
                <span className="text-lg font-semibold tabular-nums text-content-primary leading-tight truncate">
                  {card.value ?? (showFallback ? <span className="text-content-tertiary">--</span> : <span className="inline-block h-5 w-14 animate-pulse rounded bg-surface-tertiary" />)}
                </span>
                {'sublabel' in card && card.sublabel && (
                  <span className="text-xs text-content-tertiary">{card.sublabel}</span>
                )}
              </div>
              <div className="text-xs text-content-tertiary mt-0.5 truncate">{card.label}</div>
            </div>
          </TileTag>
        );
      })}
    </div>
  );
}

/* ── Portfolio Overview ────────────────────────────────────────────────── */

interface AnalyticsOverview {
  total_projects: number;
  projects_with_budget: number;
  total_planned: number;
  total_actual: number;
  total_variance: number;
  // A-DASH-01: each project carries its own currency, so the flat
  // total_* scalars above blend currencies whenever multi_currency is
  // true and must NOT be rendered as a single headline figure. Use
  // totals_by_currency for an honest per-currency rollup.
  multi_currency?: boolean;
  totals_by_currency?: {
    currency: string;
    total_planned: number;
    total_actual: number;
    total_variance: number;
  }[];
  over_budget_count: number;
  projects: {
    id: string;
    name: string;
    budget: number;
    actual: number;
    variance: number;
    variance_pct: number;
    status: string;
  }[];
}

// Takes no props: the panel fetches its own portfolio-wide rollup and the
// caller already decides whether it should exist at all. It used to receive
// the project list solely to length it into the query key (see below).
function PortfolioOverview() {
  const { t } = useTranslation();
  const navigate = useNavigate();

  // Portfolio-wide by design: this panel answers "how does the estate
  // compare", so it deliberately ignores the top bar's project (#412) and
  // its key carries no scope. It used to carry ``projects.length``, which
  // looked like a scope but was a lossy one - two different project sets of
  // the same size share a cache entry, so deleting one project and creating
  // another served the stale figures. A constant key drops that, and the
  // 60 s staleTime is what keeps the panel fresh.
  const { data: analytics } = useQuery({
    queryKey: ['portfolio-analytics'],
    queryFn: () => apiGet<AnalyticsOverview>('/v1/projects/analytics/overview/'),
    retry: false,
    staleTime: 60_000,
  });

  if (!analytics) return null;

  // A-DASH-01: the flat total_planned scalar blends per-project
  // currencies. Render the Total Budget card honestly: when more than
  // one currency is in play (multi_currency flag, or totals_by_currency
  // carries >1 ISO entry) show a per-currency rollup via
  // <MultiCurrencyTotal>; only show a single headline figure when there
  // is exactly one currency, and always attach its ISO code so we never
  // print a bare, currency-less number.
  const totalsByCurrency = analytics.totals_by_currency ?? [];
  const totalBudgetItems = totalsByCurrency.map((row) => ({
    amount: row.total_planned,
    currency: row.currency,
  }));

  const overBudgetSeen = new Set<string>();
  const overBudgetProjects = (analytics.projects || []).filter((p) => {
    if (p.status !== 'over_budget' || overBudgetSeen.has(p.id)) return false;
    overBudgetSeen.add(p.id);
    return true;
  });

  return (
    <div
      className="rounded-xl border border-border-light bg-surface-primary/70 p-4 animate-card-in"
      style={{ animationDelay: '70ms' }}
    >
      <div className="flex items-center gap-2 mb-3">
        <TrendingUp size={16} className="text-content-tertiary" strokeWidth={1.75} />
        <h3 className="text-sm font-semibold text-content-primary">
          {t('dashboard.portfolio_overview', { defaultValue: 'Portfolio Overview' })}
        </h3>
      </div>
      <div className="grid grid-cols-1 min-[400px]:grid-cols-2 sm:grid-cols-3 gap-3">
        <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
          <div className="text-2xs font-medium uppercase tracking-wider text-content-tertiary">
            {t('dashboard.active_projects', { defaultValue: 'Active Projects' })}
          </div>
          <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
            {analytics.total_projects}
          </div>
        </div>
        <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
          <div className="text-2xs font-medium uppercase tracking-wider text-content-tertiary">
            {t('dashboard.total_budget_all', { defaultValue: 'Total Budget' })}
          </div>
          <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
            <MultiCurrencyTotal items={totalBudgetItems} variant="inline" compact />
          </div>
        </div>
        <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
          <div className="text-2xs font-medium uppercase tracking-wider text-content-tertiary">
            {t('dashboard.with_budget', { defaultValue: 'With Budget' })}
          </div>
          <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
            {analytics.projects_with_budget}
          </div>
        </div>
      </div>
      {overBudgetProjects.length > 0 && (
        <div className="mt-3 pt-3 border-t border-border-light">
          <p className="text-2xs font-medium text-semantic-warning uppercase tracking-wider mb-2">
            {t('dashboard.projects_over_budget', { defaultValue: 'Projects Over Budget' })}
          </p>
          <div className="space-y-1.5">
            {overBudgetProjects.slice(0, 3).map((p) => (
              <button
                key={p.id}
                onClick={() => navigate(`/projects/${p.id}`)}
                className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-xs hover:bg-surface-secondary transition-colors text-left"
              >
                <span className="text-content-primary font-medium truncate">{p.name}</span>
                <span className="text-semantic-warning tabular-nums shrink-0 ml-2">
                  {p.variance_pct > 0 ? '+' : ''}{p.variance_pct}%
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ── Today widget - action items, scoped to the active project ────────
   Source data is `/v1/projects/dashboard/cards/` (per-project aggregates).
   The destination pages (/tasks, /rfi, /safety) are project-scoped via
   `useProjectContextStore.activeProjectId`. To prevent the dashboard
   widget from showing a portfolio total that doesn't match the next
   page, we scope this widget the same way:
     · activeProjectId set → that project's counts, /tasks etc. land
       on the same data.
     · not set            → portfolio aggregate as a read-only summary;
       clicks route to /projects so the user can pick a project first. */

function TodaySnapshot({ cards }: { cards?: ProjectCardMetrics[] }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const activeProjectName = useProjectContextStore((s) => s.activeProjectName);

  // Scope to the active project's row if there is one; otherwise sum.
  const activeCard = activeProjectId
    ? cards?.find((c) => c.id === activeProjectId)
    : undefined;

  const totals = useMemo(() => {
    if (activeCard) {
      return {
        tasks:     activeCard.open_tasks ?? 0,
        rfis:      activeCard.open_rfis ?? 0,
        incidents: activeCard.safety_incidents ?? 0,
        projects:  1,
      };
    }
    if (!cards || cards.length === 0) {
      return { tasks: 0, rfis: 0, incidents: 0, projects: 0 };
    }
    return cards.reduce(
      (acc, c) => ({
        tasks:     acc.tasks     + (c.open_tasks ?? 0),
        rfis:      acc.rfis      + (c.open_rfis ?? 0),
        incidents: acc.incidents + (c.safety_incidents ?? 0),
        projects:  acc.projects  + 1,
      }),
      { tasks: 0, rfis: 0, incidents: 0, projects: 0 },
    );
  }, [activeCard, cards]);

  const everythingClear = totals.tasks === 0 && totals.rfis === 0 && totals.incidents === 0;
  if (everythingClear || !cards || cards.length === 0) return null;

  type ItemTone = 'urgent' | 'attention' | 'info';
  const tone = (count: number, urgentAt: number, attentionAt: number): ItemTone =>
    count >= urgentAt ? 'urgent' : count >= attentionAt ? 'attention' : 'info';

  // When we're in portfolio mode, clicking a tile sends the user to the
  // project list so they can pick one - the destination pages need a
  // project context to render anything meaningful.
  const tileUrl = (singleProjectUrl: string) =>
    activeCard ? singleProjectUrl : '/projects';

  const items: Array<{
    id: string;
    value: number;
    label: string;
    sublabel: string;
    icon: React.ReactNode;
    tone: ItemTone;
    url: string;
  }> = [
    {
      id: 'tasks',
      value: totals.tasks,
      label: t('dashboard.today_tasks', { defaultValue: 'Open tasks' }),
      sublabel: t('dashboard.today_tasks_sub', { defaultValue: 'awaiting your attention' }),
      icon: <CheckCircle2 size={20} strokeWidth={1.75} />,
      tone: tone(totals.tasks, 10, 3),
      url: tileUrl('/tasks'),
    },
    {
      id: 'rfis',
      value: totals.rfis,
      label: t('dashboard.today_rfis', { defaultValue: 'Open RFIs' }),
      sublabel: t('dashboard.today_rfis_sub', { defaultValue: 'awaiting response' }),
      icon: <FileText size={20} strokeWidth={1.75} />,
      tone: tone(totals.rfis, 5, 1),
      url: tileUrl('/rfi'),
    },
    {
      id: 'incidents',
      value: totals.incidents,
      label: t('dashboard.today_incidents', { defaultValue: 'Safety incidents' }),
      sublabel: t('dashboard.today_incidents_sub', { defaultValue: 'open this week' }),
      icon: <AlertTriangle size={20} strokeWidth={1.75} />,
      tone: tone(totals.incidents, 1, 1),
      url: tileUrl('/safety'),
    },
  ];

  const toneStyles: Record<
    ItemTone,
    { dot: string; value: string; iconColor: string; iconBg: string }
  > = {
    urgent: {
      dot:       'bg-semantic-error',
      value:     'text-semantic-error',
      iconColor: 'text-semantic-error',
      iconBg:    'bg-semantic-error-bg',
    },
    attention: {
      dot:       'bg-semantic-warning',
      value:     'text-semantic-warning',
      iconColor: 'text-semantic-warning',
      iconBg:    'bg-semantic-warning-bg',
    },
    info: {
      dot:       'bg-content-quaternary',
      value:     'text-content-secondary',
      iconColor: 'text-oe-blue',
      iconBg:    'bg-oe-blue-subtle',
    },
  };

  return (
    <div
      className="rounded-xl border border-border-light bg-surface-primary/70 p-4 animate-card-in"
      style={{ animationDelay: '80ms' }}
    >
      <div className="flex items-center gap-2 mb-3">
        <Activity size={14} className="text-oe-blue" strokeWidth={2} />
        <h3 className="text-sm font-semibold text-content-primary">
          {activeCard
            ? t('dashboard.today_title_single', { defaultValue: 'Today · {{project}}', project: activeProjectName || activeCard.name })
            : t('dashboard.today_title', { defaultValue: 'Today across your portfolio' })}
        </h3>
        <span className="text-2xs text-content-tertiary tabular-nums">
          {activeCard
            ? t('dashboard.today_meta_single', { defaultValue: 'this project' })
            : t('dashboard.today_meta', { defaultValue: '{{count}} projects · pick one to drill in', count: totals.projects })}
        </span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        {items.map((it, itIdx) => {
          const s = toneStyles[it.tone];
          const hasItems = it.value > 0;
          return (
            <button
              key={`${it.id}-${itIdx}`}
              onClick={() => navigate(it.url)}
              className="group flex items-center gap-3 rounded-xl border border-border-light bg-surface-elevated/90 px-3.5 py-3 text-left shadow-xs transition-all duration-normal ease-oe hover:border-oe-blue/40 hover:shadow-sm focus:outline-none focus:ring-2 focus:ring-oe-blue/30"
            >
              <span
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${s.iconBg} ${s.iconColor}`}
              >
                {it.icon}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span
                    className={`text-2xl font-semibold leading-none tabular-nums ${hasItems ? s.value : 'text-content-tertiary'}`}
                  >
                    {it.value}
                  </span>
                  <span className="truncate text-xs font-medium text-content-secondary">
                    {it.label}
                  </span>
                </div>
                <div className="mt-1 truncate text-2xs text-content-tertiary">{it.sublabel}</div>
              </div>
              {hasItems && (
                <span className={`relative flex h-1.5 w-1.5 shrink-0 ${s.dot} rounded-full`}>
                  {it.tone === 'urgent' && (
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-semantic-error opacity-60" />
                  )}
                </span>
              )}
              <ArrowRight
                size={14}
                className="shrink-0 text-content-quaternary opacity-0 transition-all group-hover:translate-x-0.5 group-hover:text-oe-blue group-hover:opacity-100"
              />
            </button>
          );
        })}
      </div>
    </div>
  );
}

/* ── Next Steps (context-aware suggestions) ───────────────────────────── */

interface NextStepSuggestion {
  id: string;
  icon: React.ReactNode;
  title: string;
  description: string;
  actionLabel: string;
  url: string;
}

function NextSteps({
  projects,
  boqs,
  schedules,
  allContacts,
}: {
  projects?: ProjectSummary[];
  boqs?: BOQWithTotal[];
  schedules?: ScheduleSummary[];
  allContacts?: number;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  const suggestions = useMemo(() => {
    const items: NextStepSuggestion[] = [];

    const hasProjects = Boolean(projects && projects.length > 0);
    const hasBoqs = Boolean(boqs && boqs.length > 0);
    const hasPositions = Boolean(boqs && boqs.some((b) => b.hasPositions));
    const hasRates = Boolean(boqs && boqs.some((b) => b.hasPricedPositions));
    const hasSchedules = Boolean(schedules && schedules.length > 0);
    const hasContacts = Boolean(allContacts && allContacts > 0);

    // If no BOQ -- suggest creating one
    if (hasProjects && !hasBoqs) {
      items.push({
        id: 'create-boq',
        icon: <FileSpreadsheet size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_create_boq', { defaultValue: 'Create your first Bill of Quantities' }),
        description: t('dashboard.next_create_boq_desc', { defaultValue: 'A BOQ is the foundation of your estimate. Add sections and positions to start building your cost breakdown.' }),
        actionLabel: t('dashboard.next_create_boq_action', { defaultValue: 'Create BOQ' }),
        url: `/projects/${projects![0]!.id}`,
      });
    }

    // If BOQ has no positions -- suggest adding them
    if (hasBoqs && !hasPositions) {
      const firstBoq = boqs!.find((b) => !b.hasPositions) ?? boqs![0];
      items.push({
        id: 'add-positions',
        icon: <FileText size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_add_positions', { defaultValue: 'Add positions to your estimate' }),
        description: t('dashboard.next_add_positions_desc', { defaultValue: 'Your BOQ is empty. Add trade sections and work item positions with quantities and unit descriptions.' }),
        actionLabel: t('dashboard.next_add_positions_action', { defaultValue: 'Open BOQ Editor' }),
        url: `/boq/${firstBoq!.id}`,
      });
    }

    // If positions have no rates -- suggest importing cost database
    if (hasPositions && !hasRates) {
      items.push({
        id: 'import-costs',
        icon: <Database size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_import_costs', { defaultValue: 'Import cost database to auto-fill rates' }),
        description: t('dashboard.next_import_costs_desc', { defaultValue: 'Load regional pricing data with 55,000+ items to automatically match unit rates to your BOQ positions.' }),
        actionLabel: t('dashboard.next_import_costs_action', { defaultValue: 'Import Database' }),
        url: '/costs/import',
      });
    }

    // If BOQ has rates but not validated -- suggest validation
    if (hasRates) {
      items.push({
        id: 'run-validation',
        icon: <ShieldCheck size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_validate', { defaultValue: 'Run validation to check quality' }),
        description: t('dashboard.next_validate_desc', { defaultValue: 'Check your estimate for missing quantities, zero prices, duplicates, and compliance with industry standards.' }),
        actionLabel: t('dashboard.next_validate_action', { defaultValue: 'Run Validation' }),
        url: '/validation',
      });
    }

    // If no schedule -- suggest creating one
    if (hasProjects && !hasSchedules) {
      items.push({
        id: 'create-schedule',
        icon: <Calendar size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_create_schedule', { defaultValue: 'Create a project schedule' }),
        description: t('dashboard.next_create_schedule_desc', { defaultValue: 'Plan your project timeline with activities, dependencies, and milestones. The Gantt chart updates automatically.' }),
        actionLabel: t('dashboard.next_create_schedule_action', { defaultValue: 'Go to Schedule' }),
        url: '/schedule',
      });
    }

    // If no contacts -- suggest adding them
    if (!hasContacts) {
      items.push({
        id: 'add-contacts',
        icon: <Users size={20} strokeWidth={1.75} />,
        title: t('dashboard.next_add_contacts', { defaultValue: 'Add your team contacts' }),
        description: t('dashboard.next_add_contacts_desc', { defaultValue: 'Store clients, subcontractors, and suppliers in your contacts directory. Import from CSV or add manually.' }),
        actionLabel: t('dashboard.next_add_contacts_action', { defaultValue: 'Add Contacts' }),
        url: '/contacts',
      });
    }

    // Evergreen filler - always-on suggestions added at the END so they
    // only surface when the conditional state-aware ones leave space.
    // Guarantees the 3-card grid stays visually complete regardless of
    // the user's setup. (Added 2026-05-11.)
    items.push({
      id: 'try-ai-estimate',
      icon: <Sparkles size={20} strokeWidth={1.75} />,
      title: t('dashboard.next_ai_estimate', { defaultValue: 'Try the AI Quick Estimate' }),
      description: t('dashboard.next_ai_estimate_desc', { defaultValue: 'Describe a project in plain language and get a draft BOQ in seconds - review, adjust, and ship.' }),
      actionLabel: t('dashboard.next_ai_estimate_action', { defaultValue: 'Open AI Estimate' }),
      url: '/ai-estimate',
    });

    items.push({
      id: 'upload-cad',
      icon: <Layers size={20} strokeWidth={1.75} />,
      title: t('dashboard.next_upload_cad', { defaultValue: 'Upload a CAD or BIM model' }),
      description: t('dashboard.next_upload_cad_desc', { defaultValue: 'Drop a RVT, IFC or DWG file, the converter extracts quantities and matches elements to cost positions.' }),
      actionLabel: t('dashboard.next_upload_cad_action', { defaultValue: 'Open BIM' }),
      url: '/bim',
    });

    items.push({
      id: 'explore-costs',
      icon: <Database size={20} strokeWidth={1.75} />,
      title: t('dashboard.next_explore_costs', { defaultValue: 'Explore the cost database' }),
      description: t('dashboard.next_explore_costs_desc', { defaultValue: 'Browse 55,000+ regional unit rates with semantic search across CWICR / GAEB sources.' }),
      actionLabel: t('dashboard.next_explore_costs_action', { defaultValue: 'Open Costs' }),
      url: '/costs',
    });

    return items.slice(0, 3);
  }, [projects, boqs, schedules, allContacts, t]);

  if (suggestions.length === 0) return null;

  return (
    <div
      className="animate-card-in"
      style={{ animationDelay: '90ms' }}
    >
      <div className="flex items-center gap-2 mb-3">
        <Lightbulb size={16} className="text-semantic-warning" strokeWidth={1.75} />
        <h3 className="text-sm font-semibold text-content-primary">
          {t('dashboard.next_steps', { defaultValue: 'Suggested Next Steps' })}
        </h3>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {suggestions.map((s, i) => (
          <button
            key={`${s.id}-${i}`}
            onClick={() => navigate(s.url)}
            className="group flex flex-col items-start gap-2 rounded-xl border border-border-light bg-surface-primary p-4 text-left transition-all duration-normal ease-oe hover:border-oe-blue/30 hover:bg-oe-blue-subtle/20 hover:shadow-sm animate-stagger-in"
            style={{ animationDelay: `${100 + i * 60}ms` }}
          >
            {/* Plain Stroke per 2026-05-11 design-system: icon-only, no chip.
                Amber accent comes from the icon color, not a fill block. */}
            <div className="text-semantic-warning transition-transform group-hover:scale-110">
              {s.icon}
            </div>
            <div>
              <h4 className="text-sm font-semibold text-content-primary leading-snug">
                {s.title}
              </h4>
              <p className="mt-1 text-xs leading-relaxed text-content-tertiary line-clamp-2">
                {s.description}
              </p>
            </div>
            <span className="mt-auto flex items-center gap-1 text-xs font-medium text-oe-blue">
              {s.actionLabel}
              <ArrowRight size={12} strokeWidth={2} />
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

/* ── Project Metric Cards ─────────────────────────────────────────────── */

function ProjectMetricCards({
  cards,
  loading,
}: {
  cards?: ProjectCardMetrics[];
  loading: boolean;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // Show only the first few project cards on first paint so the dashboard
  // renders fast on portfolios with many projects; the rest mount on demand
  // behind a "Show more" toggle.
  const [showAllProjects, setShowAllProjects] = useState(false);

  if (loading) {
    return (
      <div className="animate-card-in" style={{ animationDelay: '130ms' }}>
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Layers size={16} className="text-content-tertiary" strokeWidth={1.75} />
            <h3 className="text-sm font-semibold text-content-primary">
              {t('dashboard.project_cards_title', { defaultValue: 'Projects' })}
            </h3>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[1, 2, 3].map((i) => (
            <Skeleton key={i} height={160} className="w-full" rounded="lg" />
          ))}
        </div>
      </div>
    );
  }

  if (!cards || cards.length === 0) return null;

  return (
    <div
      className="animate-card-in"
      style={{ animationDelay: '130ms' }}
      data-testid="dashboard-tour-projects-list"
    >
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Layers size={16} className="text-content-tertiary" strokeWidth={1.75} />
          <h3 className="text-sm font-semibold text-content-primary">
            {t('dashboard.project_cards_title', { defaultValue: 'Projects' })}
          </h3>
          <Badge variant="blue" size="sm">{cards.length}</Badge>
        </div>
        <Button
          variant="ghost"
          size="sm"
          icon={<ArrowRight size={14} />}
          iconPosition="right"
          onClick={() => navigate('/projects')}
        >
          {t('dashboard.view_all', { defaultValue: 'View All' })}
        </Button>
      </div>

      {/* No partial rows: cap visible cards so (visible + 1 CTA) is a
          full multiple of 4 (the widest breakpoint). Examples:
          5 projects → show 3 + CTA = 4 (1 row), 2 hidden behind CTA
          7 projects → show 7 + CTA = 8 (2 rows), 0 hidden
          8 projects → show 7 + CTA = 8, 1 hidden
          11+ projects → show 11 + CTA = 12 (3 rows), rest hidden.
          For ≤2 projects we keep the partial last row (capping to 0
          would just show the CTA alone). Grid drops the lg=3 step so
          the tile math always works. */}
      {(() => {
        // First paint shows only the first 4 cards (one full row on xl); the
        // rest mount when the user expands. Keeps the dashboard fast on large
        // portfolios.
        const INITIAL_VISIBLE = 4;
        const collapsed = !showAllProjects && cards.length > INITIAL_VISIBLE;
        const visible = collapsed ? cards.slice(0, INITIAL_VISIBLE) : cards;
        const hiddenCount = cards.length - visible.length;
        return (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {visible.map((card, index) => (
                <CompactProjectCard
                  key={card.id}
                  id={card.id}
                  name={card.name}
                  description={card.description}
                  region={card.region}
                  currency={card.currency}
                  classificationStandard={card.classification_standard}
                  status={card.status}
                  boqCount={card.boq_count}
                  boqTotalValue={card.boq_total_value}
                  updatedAt={card.updated_at}
                  createdAt={card.created_at}
                  style={{ animationDelay: `${150 + index * 50}ms` }}
                />
              ))}
            </div>
            {cards.length > INITIAL_VISIBLE && (
              <div className="mt-3 flex justify-center">
                <Button
                  variant="secondary"
                  size="sm"
                  icon={showAllProjects ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                  iconPosition="right"
                  onClick={() => setShowAllProjects((v) => !v)}
                  data-testid="dashboard-projects-show-more"
                >
                  {showAllProjects
                    ? t('dashboard.show_less', { defaultValue: 'Show less' })
                    : t('dashboard.show_more_projects', {
                        defaultValue: 'Show {{count}} more',
                        count: hiddenCount,
                      })}
                </Button>
              </div>
            )}
          </>
        );
      })()}
    </div>
  );
}

/* ── System Status Summary (compact badges) ──────────────────────────── */

/* ── System Status Summary (compact badges) ──────────────────────────── */

function SystemStatusSummary({
  projects,
  boqCount,
  boqsLoading = false,
}: {
  projects?: ProjectSummary[];
  /**
   * Non-archived BOQs across the whole workspace, straight from
   * ``boq_summary.active_boqs``. Do NOT derive this from the synthesized
   * ``allBoqs`` stubs - those hold ONE entry per project rather than one
   * per BOQ, so a workspace with 13 projects and 25 BOQs would show "13"
   * here (same root cause KpiRibbon's activeEstimates tile hit, see the
   * comment there).
   */
  boqCount?: number;
  /** True while the dashboard rollup that feeds `boqCount` is still in flight. */
  boqsLoading?: boolean;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  // The same catalogue the sidebar reads, under its key and route, so one
  // request serves both. No catch inside the queryFn: this entry is shared,
  // and a cached empty list would reach the Modules page as a real answer.
  // A failed read falls back to 0 below instead.
  const { data: modules, isError: modulesFailed } = useQuery({
    queryKey: ['system-modules'],
    queryFn: () => apiGet<unknown[]>('/v1/modules/'),
    retry: false,
    staleTime: 60_000,
  });

  // `/v1/users/` requires the `users.list` permission (manager and above
  // since v2.0.0 BUG-327/386 security hardening). Skip the fetch for roles
  // without it so the team-count badge doesn't log a red 403. This used to
  // name admin and editor, which fired the call for editors, who are refused,
  // and hid the count from managers, who are allowed.
  const canListUsers = useHasPermission('users.list');
  const { data: usersList } = useQuery({
    queryKey: ['dashboard-users-count'],
    queryFn: () => apiGet<{ id: string }[]>('/v1/users/').catch(() => []),
    retry: false,
    staleTime: 60_000,
    enabled: canListUsers,
  });

  // FA-0005: `undefined` data means the query is still PENDING - every
  // queryFn above settles errors to a concrete fallback, or (the module
  // catalogue) reports them through isError, so we can safely treat
  // `undefined` as "loading" and render a skeleton pulse instead of a
  // misleading "0" on a cold server. `null` = pending.
  const moduleCount = Array.isArray(modules) ? modules.length : modulesFailed ? 0 : null;
  const projectCount = projects ? projects.length : null;
  const boqBadgeCount = boqsLoading ? null : boqCount ?? 0;
  const userCount = canListUsers ? (usersList ? usersList.length : null) : 0;

  const badges = [
    {
      icon: <Layers size={12} strokeWidth={2} />,
      value: projectCount,
      label: t('dashboard.ss_projects', { defaultValue: 'Projects' }),
      color: 'text-oe-blue',
      bg: 'bg-oe-blue-subtle',
      to: '/projects',
    },
    {
      icon: <FileSpreadsheet size={12} strokeWidth={2} />,
      value: boqBadgeCount,
      label: t('dashboard.ss_boqs', { defaultValue: 'BOQs' }),
      color: 'text-[#7c3aed]',
      bg: 'bg-[#7c3aed]/10',
      to: '/boq',
    },
    {
      icon: <Cpu size={12} strokeWidth={2} />,
      value: moduleCount,
      label: t('dashboard.ss_modules', { defaultValue: 'Modules' }),
      color: 'text-[#0891b2]',
      bg: 'bg-[#0891b2]/10',
      to: '/modules',
    },
    {
      icon: <Users size={12} strokeWidth={2} />,
      value: userCount,
      label: t('dashboard.ss_users', { defaultValue: 'Users' }),
      color: 'text-[#16a34a]',
      bg: 'bg-[#16a34a]/10',
      to: '/users',
    },
  ];

  return (
    <div
      className="flex flex-wrap items-center gap-2 animate-card-in"
      style={{ animationDelay: '40ms' }}
    >
      {badges.map((b, bi) => (
        <button
          key={`${b.label}-${bi}`}
          type="button"
          onClick={() => navigate(b.to)}
          className={`inline-flex items-center gap-1.5 rounded-lg ${b.bg} px-2.5 py-1.5 transition-colors hover:brightness-95 hover:shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 cursor-pointer`}
          aria-label={b.value === null ? b.label : `${b.value} ${b.label}`}
          aria-busy={b.value === null || undefined}
        >
          <span className={b.color}>{b.icon}</span>
          <span className={`text-xs font-semibold tabular-nums ${b.color}`}>
            {b.value ?? (
              <span
                className="inline-block h-3 w-4 animate-pulse rounded bg-surface-tertiary align-middle"
                aria-hidden="true"
              />
            )}
          </span>
          <span className="text-2xs text-content-tertiary">{b.label}</span>
        </button>
      ))}
    </div>
  );
}

/* ── Quick Upload Card ────────────────────────────────────────────────── */

function QuickUploadCard({ projects }: { projects?: ProjectSummary[] }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const activeProjectName = useProjectContextStore((s) => s.activeProjectName);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  // Inline target picker. Lets the user choose which project the file goes to
  // without leaving the dashboard. It defaults to the global active project
  // (oe_active_project) but can be overridden here; the pick is local to this
  // card and does not change the global active project.
  const [pickedProjectId, setPickedProjectId] = useState<string>('');

  const selectableProjects = (projects ?? []).filter((p) => p.id && p.name);

  // Seed the picker from the active project, then fall back to the first
  // project so a file always has a sensible target even when nothing is active.
  const defaultProjectId =
    activeProjectId ?? selectableProjects[0]?.id ?? '';
  const uploadProjectId = pickedProjectId || defaultProjectId || null;
  const uploadProjectName =
    selectableProjects.find((p) => p.id === uploadProjectId)?.name ||
    (uploadProjectId === activeProjectId ? activeProjectName : '') ||
    '';

  const { data: documentPage } = useQuery({
    queryKey: ['documents', uploadProjectId],
    // Spelled out because this query holds a page, not a list: three surfaces
    // cache under ['documents', <project>] and React Query will hand any of
    // them what another put there.
    queryFn: (): Promise<Page<DocumentItem>> => fetchDocuments(uploadProjectId ?? ''),
    enabled: !!uploadProjectId,
    staleTime: 30_000,
  });

  const handleFiles = useCallback(
    async (files: FileList | File[]) => {
      if (!uploadProjectId) {
        addToast({
          type: 'warning',
          title: t('dashboard.upload_no_project', {
            defaultValue: 'Select a project first',
          }),
          message: t('dashboard.upload_no_project_desc', {
            defaultValue: 'Choose an active project to upload files.',
          }),
        });
        return;
      }
      const fileArray = Array.from(files);
      if (fileArray.length === 0) return;

      const validFiles = fileArray;
      if (validFiles.length === 0) return;

      setUploading(true);
      let successCount = 0;
      let failCount = 0;

      for (const file of validFiles) {
        try {
          await uploadDocument(uploadProjectId, file, 'other');
          successCount += 1;
        } catch (err) {
          failCount += 1;
          addToast({
            type: 'error',
            title: t('dashboard.upload_failed', { defaultValue: 'Upload failed' }),
            message: err instanceof Error ? err.message : file.name,
          });
        }
      }

      setUploading(false);
      await queryClient.invalidateQueries({ queryKey: ['documents', uploadProjectId] });
      await queryClient.invalidateQueries({ queryKey: ['documents'] });

      if (successCount > 0) {
        addToast({
          type: 'success',
          title: t('dashboard.upload_success', {
            defaultValue: '{{count}} file(s) uploaded',
            count: successCount,
          }),
          message: failCount > 0
            ? t('dashboard.upload_partial', {
                defaultValue: '{{failed}} failed',
                failed: failCount,
              })
            : undefined,
        });
      }
    },
    [uploadProjectId, addToast, queryClient, t],
  );

  const onDrop = useCallback(
    (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      setDragOver(false);
      if (e.dataTransfer.files.length > 0) {
        void handleFiles(e.dataTransfer.files);
      }
    },
    [handleFiles],
  );

  const onDragOver = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(true);
  }, []);

  const onDragLeave = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
  }, []);

  // The project's document count, not the page's. The link says "N documents"
  // and used to say how many the first page held.
  const documentCount = documentPage?.total ?? 0;
  const hasProject = !!uploadProjectId;
  const hasProjects = selectableProjects.length > 0;

  return (
    <div className="animate-card-in h-full" style={{ animationDelay: '120ms' }}>
      <Card padding="none" className="h-full">
        <div
          onDrop={onDrop}
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          className={[
            'relative flex h-full items-center gap-4 rounded-xl border-2 border-dashed px-5 py-5 transition-all',
            dragOver
              ? 'border-oe-blue bg-oe-blue-subtle/40'
              : 'border-border-light bg-surface-secondary/30 hover:border-oe-blue/40',
            !hasProject ? 'opacity-60' : '',
          ].join(' ')}
          style={{ minHeight: 160 }}
          role="region"
          aria-label={t('dashboard.upload_zone', { defaultValue: 'File upload area' })}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(e) => {
              if (e.target.files && e.target.files.length > 0) {
                void handleFiles(e.target.files);
                e.target.value = '';
              }
            }}
          />
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-oe-blue-subtle text-oe-blue-text">
            {uploading ? (
              <Loader2 size={22} className="animate-spin" />
            ) : (
              <Upload size={22} strokeWidth={1.75} />
            )}
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold text-content-primary">
              {t('dashboard.upload_title', {
                defaultValue: 'Drop files here',
              })}
            </div>
            <p className="mt-0.5 text-xs text-content-tertiary line-clamp-1">
              {hasProjects
                ? t('dashboard.upload_desc', {
                    defaultValue: 'Upload to {{project}} - PDF, DWG, IFC, RVT, images.',
                    project: uploadProjectName || t('dashboard.active_project', { defaultValue: 'active project' }),
                  })
                : t('dashboard.upload_need_project', {
                    defaultValue: 'Create a project first, then upload files here.',
                  })}
            </p>
            {hasProjects && (
              <select
                value={uploadProjectId ?? ''}
                onChange={(e) => setPickedProjectId(e.target.value)}
                className="oe-select mt-2 w-full max-w-xs"
                aria-label={t('dashboard.upload_pick_project', { defaultValue: 'Pick a project to upload into.' })}
              >
                {selectableProjects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            )}
            {!hasProjects && (
              <button
                type="button"
                className="mt-2 inline-flex items-center gap-1 text-2xs font-medium text-oe-blue hover:text-oe-blue-text transition-colors"
                onClick={() => navigate('/projects/new')}
              >
                <span>{t('dashboard.upload_create_project', { defaultValue: 'Create a project' })}</span>
                <ArrowRight size={12} />
              </button>
            )}
            <div className="mt-2 flex items-center gap-3 text-2xs text-content-tertiary">
              <button
                type="button"
                className="inline-flex items-center gap-1 text-oe-blue hover:text-oe-blue-text transition-colors"
                onClick={() => navigate('/documents')}
                disabled={!hasProject}
              >
                <FileText size={12} />
                <span>
                  {t('dashboard.upload_count_link', {
                    defaultValue: '{{count}} documents · open in Documents →',
                    count: documentCount,
                  })}
                </span>
              </button>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              icon={<Upload size={14} />}
              disabled={!hasProject || uploading}
              onClick={() => fileInputRef.current?.click()}
            >
              {t('dashboard.upload_browse', { defaultValue: 'Upload Files' })}
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}

/* ── Main Page ─────────────────────────────────────────────────────────── */

export function DashboardPage() {
  // Mount the rollup provider ONCE so every wave-2 widget - and the inner
  // page's KPI ribbon / lastBoq / Analytics - reads from the same single
  // ``GET /api/v1/dashboard/rollup/`` instead of fanning out per-project.
  // The previous build fired 7×``/v1/boq/boqs/`` + 7×``/v1/schedule/
  // schedules/`` at 7 projects (≈100 at 50). v4.6.2 N+1 nuke 2026-05-24:
  // ≤ 2 dashboard requests on a render now.
  return (
    <DashboardRollupProvider>
      <DashboardPageInner />
    </DashboardRollupProvider>
  );
}

/** Stable stand-in for a failed project list read, so effects do not re-run. */
const NO_PROJECTS: ProjectSummary[] = [];

function DashboardPageInner() {
  const { t } = useTranslation();
  const navigate = useNavigate();

  const [showAllActivity, setShowAllActivity] = useState(false);
  const [customizing, setCustomizing] = useState(false);
  const [showUpdateWelcome, setShowUpdateWelcome] = useState(false);
  const [marketCasesExpanded, setMarketCasesExpanded] = useState(() =>
    localStorage.getItem('oe_dashboard_cases_collapsed') !== 'true',
  );

  // Single rollup-context read - every widget on this page shares this one
  // fetch via the provider mounted above. Replaces the per-project fan-out
  // for BOQs + schedules below.
  const rollup = useDashboardRollupContext();
  const boqSummary = rollup.byWidget('boq_summary');
  const scheduleCritical = rollup.byWidget('schedule_critical');

  /* ── Project scope for the project-facing surfaces ──────────────────────
     The top-bar switcher writes `useProjectContextStore.activeProjectId`.
     Until now the rollup above was fetched with no `project_ids`, so picking
     a project updated the Today strip (which scopes itself, see the note on
     `TodaySnapshot`) while every rollup-fed figure - Total Value, Active
     Estimates, Schedule Status, Priced positions, Finance summary, the
     operations tiles - kept reporting the whole workspace. That is issue
     #412: one project selected, most of the page still answering for eleven.

     The page has two audiences and they need different scopes, so we keep
     two reads rather than one:
       · `rollup` (unscoped)      - the onboarding checklist, System status
                                    and the portfolio "Project Overview"
                                    panel, all of which ask workspace-level
                                    questions ("do you have a BOQ yet?").
       · `scopedRollup` (below)   - everything that claims to describe the
                                    project the user just picked.
     With no active project `scopeProjectIds` is undefined, which produces
     the same query key as the unscoped read, so portfolio mode still costs
     exactly one request. */
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const scopeProjectIds = useMemo(
    () => (activeProjectId ? [activeProjectId] : undefined),
    [activeProjectId],
  );
  const scopedRollup = useDashboardRollup({ projectIds: scopeProjectIds });
  const scopedBoqSummary = scopedRollup.byWidget('boq_summary');
  const scopedScheduleCritical = scopedRollup.byWidget('schedule_critical');

  // The rollup feeds the KPI ribbon and most wave-2 widgets in one request.
  // Its `error` was previously never read, so a failed rollup silently
  // rendered every dependent widget as empty/zero - indistinguishable from a
  // brand-new workspace. We surface a small, non-blocking retry banner above
  // the widget grid (the rest of the dashboard still renders). The context
  // does not expose `refetch`, so retry by invalidating the rollup query.
  const queryClient = useQueryClient();
  const retryRollup = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['dashboard-rollup'] }),
    [queryClient],
  );

  const widgetOrder = useDashboardLayoutStore((s) => s.order);
  const widgetHidden = useDashboardLayoutStore((s) => s.hidden);
  const widgetSpans = useDashboardLayoutStore((s) => s.spans);
  const resolvedWidgets = useMemo(
    () => reconcileOrder(widgetOrder, DASHBOARD_WIDGET_IDS),
    [widgetOrder],
  );

  // Friendly display name for the greeting. We prefer the user's REAL profile
  // name (their ``full_name``; there is no separate display_name field) and
  // only fall back to a name guessed from the email local-part when no real
  // name is known. The name comes from the auth store, which reads the live
  // ``/v1/users/me/`` profile once at app start (syncRoleFromServer), keeps it
  // across reloads, and is refreshed again when the name is edited in
  // Settings. The dashboard used to ask ``/v1/users/me/`` a second time on
  // every open for the same field, and cached ``null`` on a failure under the
  // ['me'] key that Settings, Projects and approvals read for the profile.
  // We never surface a raw email or "undefined" - if nothing usable remains,
  // the greeting renders name-less.
  const userEmail = useAuthStore((s) => s.userEmail);
  const cachedFullName = useAuthStore((s) => s.userFullName);
  const greetingName = useMemo(
    () => firstNameFromFullName(cachedFullName) ?? deriveGreetingName(userEmail),
    [cachedFullName, userEmail],
  );

  // Pull the server-side layout once at mount so a user who customised on
  // another browser sees the same dashboard here. Idempotent: only the
  // first call actually fires.
  useEffect(() => {
    void hydrateDashboardLayoutFromServer();
  }, []);

  // No catch to an empty list in the queryFn: ['projects'] is shared with the
  // header switcher, which would read a cached [] as "every project is gone"
  // and clear the active project. A failed read shows as no projects here,
  // as it did before, without reaching the cache.
  const { data: projectsData, isError: projectsFailed } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<ProjectSummary[]>(),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const projects = projectsData ?? (projectsFailed ? NO_PROJECTS : undefined);

  // Per-user onboarding state from the server. This, and not the presence of
  // demo projects, is what decides whether the first-run wizard should show.
  // The cache entry names the user, so on a shared browser the next person is
  // judged by their own flag, not the previous person's.
  const onboardingQueryKey = useMeOnboardingQueryKey();
  const { data: onboardingState } = useQuery({
    queryKey: onboardingQueryKey,
    queryFn: () =>
      apiGet<{ completed: boolean }>('/v1/users/me/onboarding/').catch(() => null),
    retry: false,
    staleTime: 5 * 60_000,
  });

  // First launch: send a user who has NOT completed onboarding to the wizard.
  // The decision is the per-user SERVER flag, not whether the workspace has
  // projects. A fresh install seeds demo/showcase projects, so the old
  // projects.length check wrote the completed flag before the user ever saw
  // the wizard - that is why onboarding never appeared after install.
  // localStorage stays as a per-browser fast path; the server flag is
  // authoritative for a brand-new account or a fresh browser. The wizard's
  // finish handler sets the server flag, so completing it once stops the
  // redirect everywhere. Skip is also honoured for the `g d` chord.
  useEffect(() => {
    try {
      const skip = sessionStorage.getItem('oe_skip_onboarding_redirect') === '1';
      if (skip) {
        sessionStorage.removeItem('oe_skip_onboarding_redirect');
        return;
      }
      // Always wait for the server state before making decisions.
      // localStorage is a fast-path hint, but it can be STALE — WebView2
      // on Windows preserves localStorage across uninstall/reinstall, so a
      // fresh install inherits oe_onboarding_completed=true from the
      // previous one and the user never sees the wizard.
      if (onboardingState === undefined) return; // wait for fetch
      if (onboardingState === null) {
        // Fetch failed — fall back to localStorage so a network hiccup
        // does not ambush the user with the wizard.
        if (localStorage.getItem('oe_onboarding_completed') === 'true') return;
        return; // cannot determine — do nothing
      }
      if (!onboardingState.completed) {
        // Server says NOT completed — clear any stale localStorage flags
        // (e.g. from a previous install) and redirect to the wizard.
        localStorage.removeItem('oe_onboarding_completed');
        localStorage.removeItem('oe_onboarding_completed_version');
        localStorage.removeItem('oe_lang_explicit');
        navigate('/onboarding', { replace: true });
        return;
      }
      // Server says completed — sync localStorage and check version.
      localStorage.setItem('oe_onboarding_completed', 'true');
      const completedVersion = localStorage.getItem('oe_onboarding_completed_version');
      if (completedVersion && APP_VERSION) {
        const cv = completedVersion.split('.').map((x) => parseInt(x, 10) || 0);
        const av = APP_VERSION.split('.').map((x) => parseInt(x, 10) || 0);
        const majorMinorChanged =
          (av[0] ?? 0) > (cv[0] ?? 0) ||
          ((av[0] ?? 0) === (cv[0] ?? 0) && (av[1] ?? 0) > (cv[1] ?? 0));
        if (majorMinorChanged) {
          setShowUpdateWelcome(true);
        }
      } else if (!completedVersion) {
        localStorage.setItem('oe_onboarding_completed_version', APP_VERSION);
      }
    } catch { /* storage unavailable */ }
  }, [navigate, onboardingState]);

  // Fetch lightweight per-project summary metrics for dashboard cards (single endpoint)
  const { data: projectCards, isLoading: cardsLoading } = useQuery({
    queryKey: ['dashboard-project-cards'],
    queryFn: () => apiGet<ProjectCardMetrics[]>('/v1/projects/dashboard/cards/').catch(() => []),
    retry: false,
    staleTime: 30_000,
  });

  const { data: regionStats } = useQuery({
    queryKey: ['costs', 'regions', 'stats'],
    queryFn: () => apiGet<RegionStat[]>('/v1/costs/regions/stats/').catch(() => []),
    retry: false,
  });

  // Fetch system status for vector DB count (used in onboarding steps).
  // Shares the ``['system-status']`` cache with the SystemStatus panel
  // below - same 60s staleTime, no polling interval, so the two observers
  // never fire competing fetches against the expensive status endpoint.
  const { data: systemStatus } = useQuery({
    queryKey: ['system-status'],
    queryFn: () => apiGet<SystemStatusData>('/system/status'),
    retry: false,
    staleTime: 60_000,
  });

  const vectorCount = systemStatus?.vector_db?.vectors ?? 0;

  // ── allBoqs / allSchedules - derived from the rollup payload, NOT a
  // per-project fan-out (v4.6.2 N+1 nuke 2026-05-24). The wave-2 widgets
  // consume their slices directly via context; KPI ribbon + Analytics +
  // OnboardingSteps still expect ``BOQWithTotal[]`` / ``ScheduleSummary[]``
  // shapes, so we synthesize lite stubs from ``boq_summary.by_project`` +
  // ``boq_summary.last_boq`` + ``schedule_critical.total_schedules`` that
  // carry only the fields those consumers actually read. Anything beyond
  // counts / aggregates was never used here - full position arrays + per-
  // schedule rows live in the dedicated pages (``/boq`` / ``/schedule``).
  const allBoqs = useMemo<BOQWithTotal[] | undefined>(() => {
    if (!boqSummary) return undefined;
    const stubs: BOQWithTotal[] = boqSummary.by_project.map((row) => ({
      id: `summary-${row.project_id}`,
      project_id: row.project_id,
      name: row.project_name,
      // KpiRibbon counts non-archived BOQs - without per-row status we mark
      // the synthesized stub as ``active`` so it lands in the bucket. The
      // accurate count for the tile comes from ``boqSummary.active_boqs``
      // below; this stub only matters for legacy length-based checks.
      status: 'active',
      // Per-project total in project currency, as Number - KpiRibbon and
      // AnalyticsSection sum these.
      grand_total: Number(row.total_value) || 0,
      // Two booleans, not a synthetic position list. OnboardingSteps and
      // NextStepsPanel only ever ask "are there any positions" and "is
      // anything priced", and answering with a one-element array invited
      // the KPI tile to count it as the population (#187).
      hasPositions: row.position_count > 0,
      hasPricedPositions: row.position_count - row.positions_zero_price > 0,
    }));
    // If the user has at least one real BOQ but no per-project rollup row
    // covered it (defensive - should be impossible), insert a single fall-
    // back so OnboardingSteps "Build your BOQ" step still ticks.
    if (stubs.length === 0 && boqSummary.total_boqs > 0) {
      stubs.push({
        id: 'summary-fallback',
        project_id: '',
        name: '',
        status: 'active',
        grand_total: Number(boqSummary.total_value_eur) || 0,
        hasPositions: boqSummary.position_count > 0,
        hasPricedPositions:
          boqSummary.position_count - boqSummary.positions_zero_price > 0,
      });
    }
    return stubs;
  }, [boqSummary]);

  const allSchedules = useMemo<ScheduleSummary[] | undefined>(() => {
    if (!scheduleCritical) return undefined;
    const n = scheduleCritical.total_schedules ?? 0;
    return Array.from({ length: n }, (_unused, i) => ({
      id: `summary-sched-${i}`,
      project_id: '',
      name: '',
      status: 'active',
    }));
  }, [scheduleCritical]);

  // Per-currency BOQ value subtotals for the KPI ribbon. We prefer the
  // backend's ``by_currency`` / ``multi_currency`` fields; if an older backend
  // omits them we reconstruct the buckets from the per-project rows (each
  // carries its own currency). Either way we never sum across currencies into
  // one scalar. Sourced from the SCOPED rollup: with a project picked the
  // Total Value tile must show that project's money, and a single project has
  // a single currency - the "multi-currency" chip beside a project name was
  // the most visible symptom of #412.
  const boqCurrency = useMemo<{ byCurrency: CurrencyTotal[]; multiCurrency: boolean }>(() => {
    if (!scopedBoqSummary) return { byCurrency: [], multiCurrency: false };
    const extra = scopedBoqSummary as unknown as BoqCurrencyBreakdown;
    if (extra.by_currency && extra.by_currency.length > 0) {
      return {
        byCurrency: extra.by_currency,
        multiCurrency: extra.multi_currency ?? extra.by_currency.length > 1,
      };
    }
    // Fallback: group the per-project rows by their own currency.
    const sums = new Map<string, number>();
    for (const row of scopedBoqSummary.by_project) {
      const cur = row.currency || 'EUR';
      sums.set(cur, (sums.get(cur) ?? 0) + (Number(row.total_value) || 0));
    }
    const byCurrency: CurrencyTotal[] = Array.from(sums.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([currency, total]) => ({ currency, total_value: fmtFixed(total, 2) }));
    return { byCurrency, multiCurrency: byCurrency.length > 1 };
  }, [scopedBoqSummary]);

  // Fetch contacts count for NextSteps suggestions.
  //
  // This asked for a bare array, got the `{items, total, offset, limit}`
  // envelope the endpoint has been returning, and read `.length` off the
  // object - `undefined`, so the count was zero for every user with any
  // number of contacts, and NextSteps kept suggesting the first one. Reads
  // `total` now, and asks for one row rather than fifty, since the count is
  // the only thing wanted here.
  const { data: contactsPage } = useQuery({
    queryKey: ['dashboard-contacts-count'],
    queryFn: () =>
      apiGet<Page<{ id: string }>>('/v1/contacts/?limit=1').catch(
        () => ({ items: [], total: 0, offset: 0, limit: 1 }) as Page<{ id: string }>,
      ),
    retry: false,
    staleTime: 60_000,
  });
  const contactsCount = contactsPage?.total ?? 0;

  // Most-recently updated BOQ for "Continue your work" - sourced from the
  // rollup's pre-computed ``boq_summary.last_boq`` so we don't need to
  // fan out a ``/v1/boq/boqs/?project_id=…`` per project just to sort by
  // ``updated_at`` client-side.
  //
  // Read from the SCOPED rollup (#412). The tile prints the estimate's
  // project name, so on the unscoped read it put one project's name
  // directly under the project the top bar had selected - the "some
  // panels followed the selection, some did not" the report describes.
  // The backend picks ``last_boq`` from the projects the filter left in
  // scope, so this really does become "the selected project's most recent
  // estimate"; with nothing selected the scoped read is the workspace one
  // and the tile keeps its portfolio-wide behaviour.
  const lastBoq = useMemo(() => {
    const lb = scopedBoqSummary?.last_boq;
    if (!lb) return null;
    return {
      id: lb.id,
      name: lb.name,
      status: lb.status ?? '',
      projectName: lb.project_name,
      positionCount: lb.position_count,
      grandTotal: Number(lb.grand_total) || 0,
      currency: lb.currency,
      updatedAt: lb.updated_at,
    };
  }, [scopedBoqSummary]);

  // ── Widget node map - keyed by registry id. The dashboard renders these
  //    in the user's saved order (`resolvedWidgets`), skipping hidden ones.
  //    Conditional widgets resolve to `null` (and contribute nothing) just
  //    as they did when they were inline. */
  // Shared marker list for the map + the sites/weather side panel (built
  // once so both columns show the same projects). Capped at 30 to keep the
  // map readable and the per-site weather fan-out bounded.
  const mapPins: ProjectPin[] = (projects ?? []).slice(0, 30).map((p) => ({
    id: p.id,
    name: p.name,
    region: p.region,
    lat: p.address?.lat ?? null,
    lng: p.address?.lng ?? null,
    address: p.address?.street ?? null,
    city: p.address?.city ?? null,
    country: p.address?.country ?? null,
  }));

  const widgetNodes: Record<string, ReactNode> = {
    cases_learn: <DashboardCasesCard />,
    continue_work: lastBoq ? (
      <button
        type="button"
        onClick={() => navigate(`/boq/${lastBoq.id}`)}
        className="group flex w-full items-center gap-3 rounded-lg border border-border-light bg-surface-primary px-4 py-3 text-left transition-all duration-normal ease-oe hover:border-oe-blue/40 hover:bg-oe-blue-subtle/20 hover:shadow-sm animate-card-in focus:outline-none focus:ring-2 focus:ring-oe-blue/30"
        style={{ animationDelay: '60ms' }}
        title={t('dashboard.continue_work', { defaultValue: 'Continue your work' })}
      >
        <span className="relative flex h-2 w-2 shrink-0">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-oe-blue/40 opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-oe-blue" />
        </span>
        <span className="text-2xs uppercase tracking-wider font-semibold text-oe-blue shrink-0">
          {t('dashboard.continue_work', { defaultValue: 'Resume' })}
        </span>
        <span className="text-sm font-semibold text-content-primary truncate min-w-0">
          {lastBoq.name}
        </span>
        {lastBoq.projectName && (
          <>
            <span aria-hidden className="text-content-quaternary shrink-0">·</span>
            <span className="text-xs text-content-tertiary truncate min-w-0 hidden sm:inline">
              {lastBoq.projectName}
            </span>
          </>
        )}
        <span className="ml-auto flex items-center gap-3 shrink-0">
          {lastBoq.positionCount > 0 && (
            <span className="text-xs text-content-secondary tabular-nums hidden md:inline">
              <strong className="text-content-primary">{lastBoq.positionCount}</strong>{' '}
              {t('boq.positions', { defaultValue: 'positions' })}
            </span>
          )}
          {lastBoq.grandTotal > 0 && (
            <span className="text-xs font-semibold text-content-primary tabular-nums">
              {lastBoq.currency} {lastBoq.grandTotal.toLocaleString(getNumberLocale(), { maximumFractionDigits: 0 })}
            </span>
          )}
          <ArrowRight size={16} className="text-content-tertiary group-hover:text-oe-blue group-hover:translate-x-0.5 transition-all" />
        </span>
      </button>
    ) : null,

    today: <TodaySnapshot cards={projectCards} />,

    inbox: <InboxPanel limit={8} />,

    // Every tile in the ribbon answers for the project the top bar has
    // selected, so all four read the SCOPED rollup (#412). With no project
    // selected the scoped read resolves to the workspace figures it always
    // showed.
    kpi: (
      <KpiRibbon
        loaded={Boolean(scopedBoqSummary)}
        activeEstimates={scopedBoqSummary?.active_boqs ?? 0}
        scheduleCount={scopedScheduleCritical?.total_schedules ?? 0}
        projects={projects}
        byCurrency={boqCurrency.byCurrency}
        multiCurrency={boqCurrency.multiCurrency}
        positionCounts={
          scopedBoqSummary
            ? {
                position_count: scopedBoqSummary.position_count,
                positions_zero_price: scopedBoqSummary.positions_zero_price,
              }
            : undefined
        }
      />
    ),

    finance_summary: <FinanceSummaryCard />,

    estimate_resources: <EstimateResourceCard />,

    projects: (
      <>
        <ProjectMetricCards cards={projectCards} loading={cardsLoading} />
        {/* FA-0005: only fall back to the recent-projects list once the
            cards query has SETTLED empty - while it is pending the metric
            cards above already render a skeleton grid, and rendering this
            block too would flash the first-project welcome state. */}
        {!cardsLoading && (projectCards?.length ?? 0) === 0 && (
          <div className="animate-card-in" style={{ animationDelay: '150ms' }}>
            <Card padding="none">
              <div className="p-6 pb-0">
                <CardHeader
                  title={t('dashboard.recent_projects')}
                  action={
                    <Button variant="ghost" size="sm" icon={<ArrowRight size={14} />} iconPosition="right" onClick={() => navigate('/projects')}>
                      {t('projects.title')}
                    </Button>
                  }
                />
              </div>
              <CardContent className="!mt-0">
                <ProjectsList projects={projects} />
              </CardContent>
            </Card>
          </div>
        )}
      </>
    ),

    portfolio:
      projects && projects.length > 1 ? (
        <PortfolioOverview />
      ) : null,

    // Workspace-wide on purpose, like the portfolio overview above: it lists
    // every project the reader can open and marks the selected one. Never in
    // WIDGET_NULL_FALLBACK, it renders its own loading, error and empty states.
    validation_portfolio: <ValidationPortfolioCard />,

    // Hides itself without a connection; the status read is workspace-wide.
    accounting_sync: <AccountingSyncCard />,

    map:
      projects && projects.length > 0 ? (
        <div className="animate-card-in" style={{ animationDelay: '220ms' }}>
          <div className="rounded-xl border border-border-light bg-surface-primary/70 p-3">
            <div className="mb-2.5 flex items-center gap-2">
              <MapPin size={16} className="text-oe-blue" />
              <h3 className="text-sm font-semibold text-content-primary">
                {t('dashboard.map_section_title', {
                  defaultValue: 'Project locations & weather',
                })}
              </h3>
            </div>
            {/* Map (left) and sites list (right) share one fixed-height row on
                desktop so the two columns always line up; both children fill it
                (map via h-full, panel via its own h-full + internal scroll). */}
            <div className="grid grid-cols-1 gap-3 lg:h-[19rem] lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
              <DashboardProjectsMap className="lg:h-full" projects={mapPins} />
              <DashboardSitesPanel projects={mapPins} />
            </div>
          </div>
        </div>
      ) : null,

    bim_coverage: <BIMCoverageCard />,

    quick_upload: <QuickUploadCard projects={projects} />,

    onboarding: (
      <OnboardingSteps projects={projects} regionStats={regionStats} boqs={allBoqs} vectorCount={vectorCount} />
    ),

    next_steps: (
      <NextSteps
        projects={projects}
        boqs={allBoqs}
        schedules={allSchedules}
        allContacts={contactsCount}
      />
    ),

    analytics:
      projects && projects.length > 0 ? (
        <div className="animate-card-in" style={{ animationDelay: '180ms' }}>
          <div className="mb-4 flex items-center gap-2">
            <BarChart3 size={20} className="text-content-tertiary" strokeWidth={1.75} />
            <h2 className="text-lg font-semibold text-content-primary">
              {t('dashboard.analytics', { defaultValue: 'Analytics' })}
            </h2>
          </div>
          <AnalyticsSection projects={projects} />
        </div>
      ) : null,

    activity: (
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {projects && projects.length > 0 && (
          <div className="lg:col-span-2 animate-card-in" style={{ animationDelay: '200ms' }}>
            <Card className="h-full">
              <CardHeader
                title={t('dashboard.activity', { defaultValue: 'Recent Activity' })}
                action={
                  <Button variant="ghost" size="sm" icon={<ArrowRight size={14} />} iconPosition="right" onClick={() => setShowAllActivity((prev) => !prev)}>
                    {showAllActivity ? t('common.show_less', { defaultValue: 'Show less' }) : t('common.show_more', { defaultValue: 'Show more' })}
                  </Button>
                }
              />
              <CardContent>
                {/* The feed takes a `project_id` filter and carries it in
                    its query key, so passing the selection is all it needs
                    to stop listing every project's events beside widgets
                    that answer for one (#412). Undefined with nothing
                    selected, which is the workspace-wide feed it showed
                    before. */}
                <CrossModuleActivityFeed
                  limit={showAllActivity ? 25 : 6}
                  projectId={activeProjectId ?? undefined}
                />
              </CardContent>
            </Card>
          </div>
        )}
        <div className={`${projects && projects.length > 0 ? 'lg:col-start-3' : ''} animate-card-in`} style={{ animationDelay: '220ms' }}>
          <Card className="h-full">
            <CardHeader title={t('dashboard.system_status')} />
            <CardContent>
              <SystemStatus />
            </CardContent>
          </Card>
        </div>
      </div>
    ),

    // ── Wave 2 operations widgets (2026-05-23) - consolidated 2026-05-25
    //    into a single OperationsSnapshotCard. The 9 individual widgets
    //    still exist in NewWidgets.tsx (importable for projects that
    //    want to embed them elsewhere) but no longer have IDs in the
    //    registry, so the dashboard never renders them inline.
    operations_snapshot: <OperationsSnapshotCard projects={projects} />,

    // ── Delivery & quality (2026-07-05) - each card self-hides when its
    //    module has no data for the active project, so they never show as
    //    empty cards on a fresh install.
    upcoming_milestones: <UpcomingMilestonesCard />,
    rfi_turnaround: <RfiTurnaroundCard />,
    submittals_pending: <SubmittalsPendingCard />,
    inspections_quality: <InspectionsQualityCard />,
    punch_quality: <PunchListQualityCard />,
    guarantees_summary: <GuaranteesSummaryCard />,
    carbon_budget: <CarbonBudgetCard />,
    on_site_now: <OnSiteNowCard />,
    wip_summary: <WipSummaryCard />,
    fleet_utilisation: <FleetUtilisationCard />,
    sensor_alerts: <SensorAlertsCard />,

    // Never in WIDGET_NULL_FALLBACK: unlike the delivery cards above, this one
    // always resolves to something. A deployment with no pack applied is the
    // case it most needs to speak up in, so a self-hiding version would go
    // silent exactly where it is needed.
    regional_pack: <RegionalPackCard />,
    watch_share: (
      <Suspense fallback={null}>
        <PromoVideos />
      </Suspense>
    ),
    // Same rule: never in WIDGET_NULL_FALLBACK. It waits for the pack answer
    // so the market it leads with is decided once, and the grid's skeleton
    // stands in meanwhile rather than a card that flips.
    // Wrapped in a collapsible shell with localStorage persistence so users
    // can fold the card when it takes too much vertical space on the dashboard.
    cases_market: (
      <div className="rounded-xl border border-border-light bg-surface-primary/70 overflow-hidden">
        <button
          type="button"
          onClick={() => {
            setMarketCasesExpanded((prev) => {
              const next = !prev;
              try {
                localStorage.setItem('oe_dashboard_cases_collapsed', next ? 'false' : 'true');
              } catch { /* storage unavailable */ }
              return next;
            });
          }}
          className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-surface-secondary/50 transition-colors"
        >
          <MapPin size={16} className="text-oe-blue shrink-0" />
          <span className="text-sm font-semibold text-content-primary">
            {t('dashboard.market_cases.title', { defaultValue: 'Cases for your market' })}
          </span>
          <ChevronDown
            size={16}
            className={`ml-auto text-content-tertiary transition-transform duration-200 ${marketCasesExpanded ? '' : '-rotate-90'}`}
          />
        </button>
        {marketCasesExpanded && <DashboardMarketCasesCard />}
      </div>
    ),

    weather_site: <WeatherSiteWidget projects={projects} />,
    labour_cost: <LabourCostWidget />,
    latest_photos: <LatestSitePhotosCard />,
  };

  return (
    // Scoped provider: every widget rendered in the grid below - Finance
    // summary, the operations tiles - describes the project the top bar has
    // selected (#412). `AnalyticsSection` is the deliberate exception and
    // takes its own unscoped read, because it is the portfolio panel.
    <DashboardRollupProvider projectIds={scopeProjectIds}>
    <div className="space-y-5 animate-fade-in">
      {/* Partner co-brand strip - only renders when a partner pack is
          active (env OE_PARTNER_PACK or first installed). Dismissable
          per session; reappears on next browser launch. */}
      <PartnerLogoBadge variant="dashboard" />
      {/* "What's new in vX.Y.Z" release-notes card. Self-gates on a
          localStorage `oe_whats_new_seen_<version>` flag so it only
          appears once per release per browser. Sits above the hero so
          the user sees release highlights before the dashboard hero. */}
      <WhatsNewCard />
      {/* First start: the demo projects are still installing in the
          background, so an empty project list here is temporary. */}
      <DemoSeedingHint />
      {/* ─── 1. Hero · row A - greeting + primary actions ────────────────
          Compressed from the previous 6-row hero (audit 2026-05-11): the
          greeting and the 3 CTAs share a single line on desktop; row B
          below merges DDC attribution + OSS badge + status pills into a
          thin meta-strip. Saves ~180px above the fold. */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between animate-card-in">
        <h1 className="text-lg font-semibold tracking-tight text-content-primary">
          {(() => {
            const h = new Date().getHours();
            const key =
              h < 5  ? 'dashboard.greet_night'
            : h < 12 ? 'dashboard.greet_morning'
            : h < 18 ? 'dashboard.greet_afternoon'
            :          'dashboard.greet_evening';
            const fallback =
              h < 5  ? 'Welcome back'
            : h < 12 ? 'Good morning'
            : h < 18 ? 'Good afternoon'
            :          'Good evening';
            const greeting = t(key, { defaultValue: fallback });
            // Append the user's name as ", Name" so the greeting i18n keys
            // stay reusable across languages without a name-aware template.
            return `${greeting}${greetingName ? `, ${greetingName}` : ''}`;
          })()}
        </h1>
        <div
          className="flex items-center gap-2 flex-wrap animate-stagger-in"
          style={{ animationDelay: '100ms' }}
          data-testid="dashboard-tour-hero-actions"
        >
          <Button
            variant="primary"
            size="md"
            icon={<FolderPlus size={16} />}
            onClick={() => navigate('/projects/new')}
          >
            {t('projects.new_project')}
          </Button>
          <Button
            variant="secondary"
            size="md"
            icon={<FileSpreadsheet size={16} />}
            onClick={() => {
              // The project in the top-bar switcher is the one the reader is
              // working in; the first project in the list is only a fallback.
              const target =
                (activeProjectId && projects?.find((p) => p.id === activeProjectId)) || projects?.[0];
              if (target) {
                navigate(`/projects/${target.id}/boq/new`);
              } else {
                navigate('/projects/new');
              }
            }}
            title={t('dashboard.new_estimate_hint', { defaultValue: 'Start a new Bill of Quantities for an existing project' })}
          >
            {t('dashboard.new_estimate', { defaultValue: 'New Estimate' })}
          </Button>
          <Button
            variant="secondary"
            size="md"
            icon={<Sparkles size={16} />}
            onClick={() => {
              if (lastBoq) { navigate(`/boq/${lastBoq.id}`); return; }
              const firstProject = projects?.[0];
              if (firstProject) navigate(`/projects/${firstProject.id}/boq/new`);
              else navigate('/projects/new');
            }}
            title={
              lastBoq
                ? t('dashboard.quick_start_resume_hint', { defaultValue: 'Continue your most recent estimate: {{name}}', name: lastBoq.name })
                : t('dashboard.quick_start_hint', { defaultValue: 'Jump into an estimate - resumes the latest or starts a new one' })
            }
          >
            {lastBoq
              ? t('dashboard.quick_resume', { defaultValue: 'Resume last estimate' })
              : t('dashboard.quick_start', { defaultValue: 'Quick Start' })}
          </Button>
          <Button
            variant={customizing ? 'primary' : 'secondary'}
            size="md"
            icon={<LayoutGrid size={16} />}
            onClick={() => setCustomizing((v) => !v)}
            aria-pressed={customizing}
            title={t('dashboard.layout.customize_hint', {
              defaultValue: 'Reorder, show or hide dashboard sections',
            })}
            data-testid="dashboard-tour-customize-button"
          >
            {customizing
              ? t('dashboard.layout.done', { defaultValue: 'Done' })
              : t('dashboard.layout.customize', { defaultValue: 'Customize' })}
          </Button>
          {/* Per-module Tour CTA - launches the Dashboard guided tour. */}
          <ModuleHelpButton tourId="dashboard" />
          {/* "How it works" guide - concept walkthrough; CTA starts a new estimate. */}
          <ModuleGuideButton
            content={dashboardGuide}
            onCta={() => {
              const firstProject = projects?.[0];
              if (firstProject) {
                navigate(`/projects/${firstProject.id}/boq/new`);
              } else {
                navigate('/projects/new');
              }
            }}
          />
        </div>
      </div>

      {/* ─── 2. Hero · row B - thin meta-strip ───────────────────────── */}
      <div className="flex items-center flex-wrap gap-x-4 gap-y-2 animate-stagger-in" style={{ animationDelay: '140ms' }}>
        {/* DDC attribution - slim inline link with tiny logo */}
        <a
          href="https://datadrivenconstruction.io/?utm_source=erp"
          target="_blank"
          rel="noopener noreferrer"
          className="group/ddc inline-flex items-center gap-1.5 text-2xs text-content-tertiary hover:text-content-secondary transition-colors"
        >
          <img
            src={publicAsset('/brand/ddc-logo.webp')}
            alt="DataDrivenConstruction"
            className="h-3.5 w-auto opacity-60 group-hover/ddc:opacity-100 transition-opacity"
          />
          <span className="hidden sm:inline">
            {t('dashboard.developed_by_short', { defaultValue: 'by DataDrivenConstruction' })}
          </span>
        </a>

        <span aria-hidden className="h-3 w-px bg-border-light" />

        {/* Open-source pill - slimmer (was a heavy gradient card) */}
        <a
          href="https://github.com/datadrivenconstruction/OpenConstructionERP"
          target="_blank"
          rel="noopener noreferrer"
          className="group/oss inline-flex items-center gap-2 text-xs font-medium text-content-secondary hover:text-content-primary transition-colors"
        >
          <span className="relative flex h-2 w-2 shrink-0">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-semantic-success opacity-75" />
            <span className="relative inline-flex rounded-full h-2 w-2 bg-semantic-success" />
          </span>
          <span>{t('dashboard.open_source_badge', { defaultValue: 'Open-source construction ERP' })}</span>
          <ExternalLink size={12} className="text-content-quaternary group-hover/oss:text-oe-blue transition-colors" />
        </a>

        <span aria-hidden className="h-3 w-px bg-border-light" />

        {/* System status pills */}
        <SystemStatusSummary
          projects={projects}
          boqCount={boqSummary?.active_boqs}
          boqsLoading={rollup.isLoading}
        />
      </div>

      {/* Start here: Cases (learn by example) is now a registry widget
          (id 'cases_learn') rendered inside the grid loop below, so it can be
          hidden or narrowed from Customize like every other card. */}

      {/* ─── Customize panel (collapsible) - same manager as Settings ─── */}
      {customizing && (
        <Card className="animate-card-in border-oe-blue/30">
          <CardHeader
            title={t('dashboard.layout.title', { defaultValue: 'Customize dashboard' })}
            subtitle={t('dashboard.layout.subtitle', {
              defaultValue:
                'Reorder, show or hide the sections below. Your layout is saved to this browser.',
            })}
          />
          <CardContent>
            <DashboardLayoutManager onClose={() => setCustomizing(false)} />
          </CardContent>
        </Card>
      )}

      <NextStepStrip
        progress={{
          hasDatabase: Boolean(regionStats && regionStats.length > 0),
          hasVectors: vectorCount > 0,
          aiConfigured: (() => {
            try {
              return Boolean(localStorage.getItem('oe_ai_provider'));
            } catch {
              return false;
            }
          })(),
          hasProjects: Boolean(projects && projects.length > 0),
          hasBoqs: Boolean(allBoqs && allBoqs.length > 0),
          hasQuantities: Boolean(allBoqs && allBoqs.some((b) => b.hasPricedPositions)),
        }}
      />

      {/* Rollup-failure banner. The shared ``/v1/dashboard/rollup/`` feeds
          the KPI ribbon and most widgets below; when it fails they render
          empty/zero, which looks identical to a fresh workspace. Surface the
          failure explicitly with a Retry CTA without blanking the page - the
          non-rollup widgets (projects, documents, system status) still work. */}
      {rollup.error != null && (
        <div
          role="status"
          className="flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-2 animate-card-in"
        >
          <AlertTriangle
            size={16}
            className="text-semantic-warning shrink-0 mt-0.5"
          />
          <div className="flex-1 min-w-0">
            <p className="text-sm text-semantic-warning">
              {t('dashboard.rollup_error', {
                defaultValue:
                  'Could not load dashboard metrics. Some widgets below may show no data.',
              })}
            </p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => retryRollup()}
            disabled={rollup.isLoading}
          >
            {rollup.isLoading
              ? t('common.loading', { defaultValue: 'Loading...' })
              : t('common.retry', { defaultValue: 'Retry' })}
          </Button>
        </div>
      )}

      {/* ─── Widgets - rendered in the user's saved order, hidden ones
          skipped. Conditional widgets resolve to null and contribute
          nothing (same behaviour as when they were inline). ──────────── */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-6 lg:grid-flow-row-dense">
        {resolvedWidgets.map((id) => {
          if (widgetHidden.includes(id)) return null;
          const node = widgetNodes[id];
          if (!node) return null;
          const span = widgetSpans[id] ?? DASHBOARD_WIDGET_BY_ID[id]?.defaultSpan ?? 6;
          return (
            <div
              key={id}
              className={`${WIDGET_NO_STRETCH.has(id) ? 'self-start' : 'h-full [&>*]:h-full'} ${DASH_SPAN_CLASS[span] ?? 'lg:col-span-6'}`}
            >
              <Suspense fallback={WIDGET_NULL_FALLBACK.has(id) ? null : <WidgetSkeleton />}>
                {node}
              </Suspense>
            </div>
          );
        })}
      </div>
    </div>

      {/* Update welcome dialog — shown when the app version has changed
          since the user last completed onboarding. Offers to re-run the
          setup wizard or just continue with the new version. */}
      {showUpdateWelcome && (
        <div
          className="fixed inset-0 z-modal flex items-center justify-center bg-black/40 backdrop-blur-sm animate-fade-in"
          role="dialog"
          aria-modal="true"
          aria-labelledby="update-welcome-title"
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              try {
                localStorage.setItem('oe_onboarding_completed_version', APP_VERSION);
              } catch { /* ignore */ }
              setShowUpdateWelcome(false);
            }
          }}
        >
          <div className="relative w-full max-w-lg mx-4 rounded-2xl bg-surface-primary shadow-2xl border border-border-light overflow-hidden">
            <div className="absolute inset-0 bg-gradient-to-br from-oe-blue/5 via-transparent to-purple-500/5 pointer-events-none" />
            <div className="relative px-8 py-8 text-center">
              <div className="flex justify-center mb-4">
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-oe-blue-subtle">
                  <Sparkles size={28} className="text-oe-blue" />
                </div>
              </div>
              <h2 id="update-welcome-title" className="oe-section-title">
                {t('dashboard.update_welcome_title', {
                  defaultValue: 'Welcome to v{{version}}',
                  version: APP_VERSION,
                })}
              </h2>
              <p className="mt-2 text-sm text-content-secondary leading-relaxed max-w-sm mx-auto">
                {t('dashboard.update_welcome_body', {
                  defaultValue: 'The platform has been updated with new features and improvements. You can re-run the setup wizard to configure new options, or continue working right away.',
                })}
              </p>
              <div className="mt-6 flex flex-col sm:flex-row gap-3 justify-center">
                <Button
                  variant="secondary"
                  onClick={() => {
                    try {
                      localStorage.removeItem('oe_onboarding_completed');
                      localStorage.removeItem('oe_onboarding_completed_version');
                      localStorage.removeItem('oe_lang_explicit');
                    } catch { /* ignore */ }
                    // Clear the server flag first: it, not this browser, decides whether the wizard shows.
                    void apiDelete('/v1/users/me/onboarding/complete/').catch(() => {}).finally(() => {
                      navigate('/onboarding', { replace: true });
                    });
                  }}
                >
                  {t('dashboard.update_rerun_setup', { defaultValue: 'Re-run setup' })}
                </Button>
                <Button
                  variant="primary"
                  autoFocus
                  onClick={() => {
                    try {
                      localStorage.setItem('oe_onboarding_completed_version', APP_VERSION);
                    } catch { /* ignore */ }
                    setShowUpdateWelcome(false);
                  }}
                >
                  {t('dashboard.update_continue', { defaultValue: 'Continue' })}
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </DashboardRollupProvider>
  );
}

/* ── Projects List ────────────────────────────────────────────────────── */

function ProjectsList({ projects }: { projects?: ProjectSummary[] }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // BUG-UI01: install-demo mutation removed alongside the 3-tile empty
  // state. Demo installation now lives under Settings → Demo data.

  // FA-0005: `projects === undefined` means the query is still PENDING (the
  // queryFn settles errors to []). Render placeholder rows instead of
  // flashing the first-project welcome block at users whose projects simply
  // have not arrived yet - the welcome CTA is reserved for a SETTLED empty
  // result below.
  if (!projects) {
    return (
      <div
        className="divide-y divide-border-light"
        aria-busy="true"
        data-testid="dashboard-projects-loading"
      >
        {[0, 1, 2].map((i) => (
          <div key={i} className="flex w-full items-center gap-4 px-6 py-3.5">
            <Skeleton width={36} height={36} rounded="md" />
            <div className="min-w-0 flex-1 space-y-2">
              <Skeleton height={14} className="w-1/3" />
              <Skeleton height={12} className="w-1/2" />
            </div>
            <Skeleton width={64} height={12} />
          </div>
        ))}
      </div>
    );
  }

  if (projects.length === 0) {
    // BUG-UI01: clean centered empty-state for fresh tenants. The earlier
    // 3-tile grid felt like a chooser; the user just wants a clear
    // "create your first project" CTA with the demo path as a secondary hint.
    return (
      <div className="flex h-full min-h-[60vh] items-center justify-center px-6 py-8">
        <EmptyState
          icon={<FolderPlus size={28} strokeWidth={1.5} />}
          title={t('dashboard.empty.title', {
            defaultValue: "Welcome - let's start with your first project",
          })}
          description={t('dashboard.empty.desc', {
            defaultValue: 'Projects organise your BOQs, schedules, and reports.',
          })}
          action={
            <div className="flex flex-col items-center gap-3">
              <Button onClick={() => navigate('/projects/new')}>
                <FolderPlus size={16} strokeWidth={1.75} />
                {t('dashboard.empty.cta_create', { defaultValue: 'Create project' })}
              </Button>
              <p className="text-xs text-content-tertiary">
                {t('dashboard.empty.demo_hint', {
                  defaultValue: 'Or load a demo project from Settings → Demo data',
                })}
              </p>
            </div>
          }
        />
      </div>
    );
  }

  // Deduplicate by ID, then pin `en` + `de` projects to the top so the
  // US and German demos anchor the dashboard's "recent projects" tile.
  // Same priority rule as ProjectsPage; keep them in sync if you change it.
  const seen = new Set<string>();
  const localePriority = (loc?: string) => (loc === 'en' ? 0 : loc === 'de' ? 1 : 2);
  const unique = projects
    .filter((p) => {
      if (seen.has(p.id)) return false;
      seen.add(p.id);
      return true;
    })
    .sort((a, b) => localePriority(a.locale) - localePriority(b.locale))
    .slice(0, 6);

  return (
    <div className="divide-y divide-border-light">
      {unique.map((p, index) => (
        <button
          key={p.id}
          onClick={() => navigate(`/projects/${p.id}`)}
          className="flex w-full items-center gap-4 px-6 py-3.5 text-left transition-all duration-normal ease-oe hover:bg-surface-secondary animate-stagger-in"
          style={{ animationDelay: `${300 + index * 60}ms` }}
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-oe-blue-subtle text-oe-blue-text text-xs font-semibold">
            {p.name.charAt(0).toUpperCase()}
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium text-content-primary truncate">{p.name}</div>
            <div className="text-xs text-content-tertiary truncate">
              {p.description || `${p.classification_standard.toUpperCase()} · ${p.currency}`}
            </div>
          </div>
          <div className="text-xs text-content-tertiary">
            <DateDisplay value={p.created_at} />
          </div>
          <ArrowRight size={14} className="text-content-tertiary" />
        </button>
      ))}
    </div>
  );
}

/* ── Analytics Section ────────────────────────────────────────────────── */

function AnalyticsSection({ projects }: { projects: ProjectSummary[] }) {
  const { t } = useTranslation();

  // Source aggregates from the dashboard rollup - eliminates the per-project
  // ``/v1/boq/boqs/?project_id=…`` fan-out this component used to do (v4.6.2
  // N+1 nuke 2026-05-24).
  //
  // Deliberately NOT the surrounding context: this panel is titled "Project
  // Overview" and counts Total Projects / Total BOQs / per-project bars, so
  // it is a portfolio reading by definition. The enclosing provider is now
  // scoped to the active project (#412) and would have collapsed this panel
  // to a single row. An unscoped read here shares its query key with the
  // page-level unscoped rollup, so it costs no extra request.
  const { byWidget } = useDashboardRollup();
  const boqSummary = byWidget('boq_summary');

  const stats = useMemo(() => {
    if (!boqSummary) return null;

    const totalBoqs = boqSummary.total_boqs;

    // Per-currency value subtotals - never a blended scalar. Prefer the
    // backend's ``by_currency``; fall back to grouping the per-project rows
    // by their own currency on an older backend.
    const extra = boqSummary as unknown as BoqCurrencyBreakdown;
    let byCurrency: CurrencyTotal[];
    if (extra.by_currency && extra.by_currency.length > 0) {
      byCurrency = extra.by_currency;
    } else {
      const sums = new Map<string, number>();
      for (const row of boqSummary.by_project) {
        const cur = row.currency || 'EUR';
        sums.set(cur, (sums.get(cur) ?? 0) + (Number(row.total_value) || 0));
      }
      byCurrency = Array.from(sums.entries())
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([currency, total]) => ({ currency, total_value: fmtFixed(total, 2) }));
    }
    const multiCurrency = extra.multi_currency ?? byCurrency.length > 1;

    // Per-project total values come directly from the rollup. Dedup by
    // display name so two same-named projects merge (legacy behaviour the
    // analytics chart relied on). Keep each project's currency so the bar
    // labels stay correct in mixed-currency portfolios.
    const valueByName = new Map<string, { value: number; currency: string }>();
    for (const row of boqSummary.by_project) {
      const v = Number(row.total_value) || 0;
      const prev = valueByName.get(row.project_name);
      valueByName.set(row.project_name, {
        value: (prev?.value ?? 0) + v,
        currency: prev?.currency ?? row.currency ?? 'EUR',
      });
    }
    const projectValues: { name: string; value: number; currency: string }[] = Array.from(
      valueByName.entries(),
    )
      .map(([name, { value, currency }]) => ({ name, value, currency }))
      .sort((a, b) => b.value - a.value);

    // We no longer have per-BOQ status (we'd need a BOQ list call for
    // that) - present a binary active vs inactive split derived from
    // the active-count the rollup exposes. The donut chart consumer just
    // wants ratio-shaped buckets, so this preserves the visual.
    const inactive = Math.max(0, totalBoqs - (boqSummary.active_boqs ?? totalBoqs));
    const statusCounts: Record<string, number> = {};
    if (boqSummary.active_boqs > 0) statusCounts.active = boqSummary.active_boqs;
    if (inactive > 0) statusCounts.archived = inactive;

    return {
      totalProjects: projects.length,
      totalBoqs,
      byCurrency,
      multiCurrency,
      projectValues,
      statusCounts,
    };
  }, [boqSummary, projects.length]);

  if (!stats) {
    return (
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Skeleton height={280} className="w-full" rounded="lg" />
        <Skeleton height={280} className="w-full" rounded="lg" />
      </div>
    );
  }

  const maxValue = Math.max(...stats.projectValues.map((p) => p.value), 1);

  // Compact money with the ISO code always attached (e.g. "1.2M EUR").
  // Used for the per-currency Total Value subtotals and the per-project
  // bar labels so no figure is ever shown without its currency.
  const fmtCompact = (value: number, code: string): string => {
    const safe = Number.isFinite(value) ? value : 0;
    const num =
      safe >= 1_000_000
        ? `${fmtFixed(safe / 1_000_000, 1)}M`
        : safe >= 1_000
          ? `${fmtFixed(safe / 1_000, 0)}K`
          : safe.toLocaleString(getNumberLocale(), {
              minimumFractionDigits: 0,
              maximumFractionDigits: 0,
            });
    return `${num} ${code}`;
  };

  // Status donut segments

  return (
    <Card>
      <CardHeader title={t('dashboard.project_overview', { defaultValue: 'Project Overview' })} />
      <CardContent>
        {/* Aggregate Stats */}
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 mb-6">
          <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
            <div className="oe-overline">
              {t('dashboard.total_projects', { defaultValue: 'Total Projects' })}
            </div>
            <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
              {stats.totalProjects}
            </div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm">
            <div className="oe-overline">
              {t('dashboard.total_boqs', { defaultValue: 'Total BOQs' })}
            </div>
            <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
              {stats.totalBoqs}
            </div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-elevated/90 p-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm sm:col-span-2">
            <div className="oe-overline flex items-center gap-1.5">
              {t('dashboard.total_value', { defaultValue: 'Total Value' })}
              {stats.multiCurrency && (
                <span className="rounded bg-surface-tertiary px-1.5 py-0.5 text-2xs font-medium normal-case tracking-normal text-content-tertiary">
                  {t('dashboard.kpi_multi_currency', { defaultValue: 'multi-currency' })}
                </span>
              )}
            </div>
            {stats.byCurrency.length === 0 ? (
              <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
                {fmtCompact(0, projects[0]?.currency ?? 'EUR')}
              </div>
            ) : stats.multiCurrency ? (
              <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
                {stats.byCurrency.map((ct) => (
                  <span
                    key={ct.currency}
                    className="text-base font-semibold tabular-nums text-content-primary"
                  >
                    {fmtCompact(Number(ct.total_value) || 0, ct.currency)}
                  </span>
                ))}
              </div>
            ) : (
              <div className="mt-1 text-xl font-semibold tabular-nums text-content-primary">
                {fmtCompact(
                  Number(stats.byCurrency[0]?.total_value) || 0,
                  stats.byCurrency[0]?.currency ?? 'EUR',
                )}
              </div>
            )}
          </div>
        </div>

        {/* Cleaned per audit 2026-05-11: removed the BOQ-status donut
            (vanity metric - nobody asks "how many of my BOQs are drafts?").
            Bars now span full-width with slimmer height (h-2 vs h-6) and
            use the oe-blue brand color instead of a 10-colour rainbow. */}
        <div className="oe-overline mb-3">
          {t('dashboard.value_by_project', 'Value by Project')}
        </div>
        <div className="space-y-3">
          {stats.projectValues.filter((pv) => pv.value > 0).slice(0, 10).map((pv, i) => {
            const barWidth = maxValue > 0 ? (pv.value / maxValue) * 100 : 0;
            const formattedValue = fmtCompact(pv.value, pv.currency);
            const shareLabel = `${Math.round(barWidth)}%`;
            return (
              <div key={`${pv.name}-${i}`}>
                <div className="flex items-baseline justify-between gap-3 mb-1">
                  <span className="text-xs font-medium text-content-primary truncate">
                    {pv.name}
                  </span>
                  <span className="flex items-baseline gap-2 shrink-0">
                    <span className="text-2xs text-content-tertiary tabular-nums">{shareLabel}</span>
                    <span className="text-xs font-semibold tabular-nums text-content-primary">
                      {formattedValue}
                    </span>
                  </span>
                </div>
                <div className="h-2 w-full bg-surface-secondary rounded-full overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-oe-blue to-oe-blue-hover transition-all duration-500 ease-out"
                    style={{ width: `${Math.max(barWidth, 2)}%` }}
                  />
                </div>
              </div>
            );
          })}
          {stats.projectValues.length === 0 && (
            <p className="text-xs text-content-tertiary text-center py-4">
              {t('dashboard.no_boq_data', 'No BOQ data available')}
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/* ── System Status ────────────────────────────────────────────────────── */

/** A coloured health dot that also says its state, so colour is not the only cue. */
export function StatusDot({ status }: { status: 'connected' | 'healthy' | 'offline' | 'error' | string }) {
  const { t } = useTranslation();
  const color =
    status === 'connected' || status === 'healthy'
      ? 'bg-semantic-success'
      : status === 'offline'
        ? 'bg-content-quaternary'
        : 'bg-semantic-error';
  const pulse = status === 'connected' || status === 'healthy';
  const label = pulse
    ? t('dashboard.service_online', { defaultValue: 'Online' })
    : status === 'offline'
      ? t('dashboard.service_offline', { defaultValue: 'Offline' })
      : t('common.error', { defaultValue: 'Error' });
  return (
    <span className="relative flex h-2 w-2" role="img" aria-label={label} title={label}>
      {pulse && <span className={`absolute inset-0 rounded-full ${color} opacity-50 animate-ping`} />}
      <span className={`relative inline-flex h-2 w-2 rounded-full ${color}`} />
    </span>
  );
}

function SystemStatus() {
  const { t } = useTranslation();

  const { data: status } = useQuery({
    queryKey: ['system-status'],
    queryFn: () => apiGet<SystemStatusData>('/system/status'),
    retry: false,
    // The vector-DB probe behind this endpoint is comparatively expensive
    // (it pings LanceDB/Qdrant). Keep both ``['system-status']`` observers
    // on the same cheap cadence - 60s staleTime, no aggressive polling -
    // so they share one cached response instead of stampeding the backend.
    staleTime: 60_000,
    refetchInterval: 60_000,
  });

  // Shared with the sidebar, see the module count above for why there is no
  // catch in the queryFn.
  const { data: modules, isError: modulesFailed } = useQuery({
    queryKey: ['system-modules'],
    queryFn: () => apiGet<unknown[]>('/v1/modules/'),
    retry: false,
  });

  const { data: rules } = useQuery({
    queryKey: ['validation-rules'],
    queryFn: () =>
      apiGet<{ rule_sets: unknown[]; rules: unknown[] }>('/system/validation-rules').catch(() => ({
        rule_sets: [],
        rules: [],
      })),
    retry: false,
  });

  // Check user AI keys from localStorage
  const hasUserAiKey = typeof window !== 'undefined' && (
    !!localStorage.getItem('oe_ai_provider') ||
    !!localStorage.getItem('oe_openai_key') ||
    !!localStorage.getItem('oe_anthropic_key')
  );

  const apiStatus = status?.api?.status ?? 'offline';
  const dbStatus = status?.database?.status ?? 'offline';
  const vectorStatus = status?.vector_db?.status ?? 'offline';
  const vectorVectors = status?.vector_db?.vectors ?? 0;
  // The vector row carries two facts that arrive independently: which engine is
  // answering, and how much it is holding. A configured engine reports a name
  // before it has indexed anything, and a count can arrive with no name behind
  // it, so each half is written on its own and the separator only appears when
  // there are in fact two things to separate.
  const vectorEngine = status?.vector_db?.engine ?? '';
  const vectorHeld =
    vectorVectors > 0
      ? t('dashboard.status_vectors_count', {
          defaultValue: '{{n}} vectors',
          n: vectorVectors.toLocaleString(getNumberLocale()),
        })
      : '';
  const vectorDetail = vectorEngine && vectorHeld ? `${vectorEngine} · ${vectorHeld}` : vectorEngine || vectorHeld;
  const aiConfigured = status?.ai?.configured || hasUserAiKey;

  const services = [
    {
      name: t('dashboard.api_server', { defaultValue: 'API Server' }),
      status: apiStatus,
      detail: status?.api?.version ? `v${status.api.version}` : '',
      icon: <Zap size={14} />,
      delay: 400,
    },
    {
      name: t('dashboard.database', { defaultValue: 'Database' }),
      status: dbStatus,
      detail: status?.database?.engine === 'sqlite' ? 'SQLite' : status?.database?.engine ?? '',
      icon: <Layers size={14} />,
      delay: 460,
    },
    {
      name: t('dashboard.vector_db', { defaultValue: 'Vector DB' }),
      status: vectorStatus,
      detail: vectorDetail,
      icon: <Globe size={14} />,
      delay: 520,
    },
    {
      name: t('dashboard.ai_providers', { defaultValue: 'AI Providers' }),
      status: aiConfigured ? 'connected' : 'offline',
      detail:
        fmtList(status?.ai?.providers?.map((p) => p.name) ?? []) ||
        (hasUserAiKey
          ? t('dashboard.status_user_keys', { defaultValue: 'User keys' })
          : t('dashboard.not_configured', { defaultValue: 'Not configured' })),
      icon: <ShieldCheck size={14} />,
      delay: 580,
    },
  ];

  return (
    <div className="space-y-3">
      {/* Service indicators */}
      {services.map((svc, si) => (
        <div
          key={`${svc.name}-${si}`}
          className="flex items-center justify-between animate-stagger-in"
          style={{ animationDelay: `${svc.delay}ms` }}
        >
          <span className="flex items-center gap-2 text-sm text-content-secondary">
            {svc.icon}
            {svc.name}
          </span>
          <div className="flex items-center gap-2">
            {svc.detail && (
              <span className="text-2xs text-content-quaternary">{svc.detail}</span>
            )}
            <StatusDot status={svc.status} />
          </div>
        </div>
      ))}

      {/* Divider */}
      <div className="h-px bg-border-light" />

      {/* Modules & Rules */}
      <div
        className="flex items-center justify-between animate-stagger-in"
        style={{ animationDelay: '180ms' }}
      >
        <span className="text-sm text-content-secondary">{t('dashboard.modules_loaded')}</span>
        <span className="text-sm font-semibold text-content-primary tabular-nums">
          {Array.isArray(modules) ? modules.length : modulesFailed ? 0 : '\u2014'}
        </span>
      </div>
      <div
        className="flex items-center justify-between animate-stagger-in"
        style={{ animationDelay: '200ms' }}
      >
        <span className="text-sm text-content-secondary">{t('dashboard.validation_rules')}</span>
        <span className="text-sm font-semibold text-content-primary tabular-nums">
          {rules?.rules?.length ?? '\u2014'}
        </span>
      </div>
      <div
        className="flex items-center justify-between animate-stagger-in"
        style={{ animationDelay: '220ms' }}
      >
        <span className="text-sm text-content-secondary">{t('dashboard.languages')}</span>
        <span className="text-sm font-semibold text-content-primary tabular-nums">{SUPPORTED_LANGUAGES.length}</span>
      </div>
    </div>
  );
}

/* ── Activity Feed ───────────────────────────────────────────────────── */

/* ActivityFeed is now provided by @/shared/ui/ActivityFeed (cross-module, audit-log-based) */
