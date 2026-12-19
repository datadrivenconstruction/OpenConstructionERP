// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import React, { useState, useMemo, useCallback, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  ListChecks,
  Search,
  Plus,
  Filter,
  LayoutList,
  Columns3,
  Calendar,
  Camera,
  Trash2,
  Play,
  CheckCircle2,
  ShieldCheck,
  XCircle,
  AlertTriangle,
  Clock,
  MapPin,
  CircleDot,
  Flame,
  Timer,
  UserCheck,
  FileDown,
  Loader2,
  Globe2,
} from 'lucide-react';
import {
  Button,
  Card,
  Badge,
  EmptyState,
  Breadcrumb,
  RecoveryCard,
  ConfirmDialog,
  WideModal,
  WideModalSection,
  WideModalField,
  SkeletonTable,
  IntroRichText,
  KpiBand,
  ModuleGuideButton,
} from '@/shared/ui';
import type { KpiBandItem } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { SyncStatusPill } from '@/features/field/SyncStatusPill';
import { SavedOnDeviceBadge } from '@/features/field/OfflineRecordBits';
import { createOrQueue } from '@/features/field/offlineWrite';
import { LocationPicker } from '@/features/locations/LocationPicker';
import { overlayRecords } from '@/shared/lib/offline/recordSync';
import { useOfflineRecords } from '@/shared/lib/offline/useOfflineSync';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import { InsightsPanel, InsightsToggleButton, useModuleInsights } from '@/features/insights';
import { buildPunchlistInsights } from './punchlistInsights';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { SectionIntro } from '@/features/validation';
import { fetchProjectList } from '@/shared/lib/projectList';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import {
  fetchPunchItems,
  fetchPunchSummary,
  fetchTeamMembers,
  fetchPunchDrawings,
  createPunchItem,
  deletePunchItem,
  transitionPunchStatus,
  bulkClose,
  downloadPunchListPdf,
} from './api';
import type {
  PunchItem,
  PunchPriority,
  PunchStatus,
  PunchCategory,
  PunchSummary,
  TeamMember,
  CreatePunchPayload,
  PunchDrawing,
} from './api';
import { punchlistGuide } from './punchlistGuide';
import { PunchDetailDrawer } from './PunchDetailDrawer';
import { needsReopenReason } from './punchlistFsm';
import { AssigneeLabel } from './assignee';
import { formatReworkCost, parseReworkCostInput, projectCurrencyCode } from './reworkCost';
import { VoiceEntry, getField } from '@/features/voice';
import { fmtDate } from '@/shared/lib/formatters';
import { PunchContractField } from './PunchContractField';
import {
  PunchAreaField,
  PunchAssetField,
  locationOptions,
  type PunchAssetLink,
} from './PunchLocationFields';
import { PunchBcfButtons } from './PunchBcfButtons';
import { hasValidPin, type MapPin as FieldMapPin } from '@/shared/lib/photoEvidence';

const FieldItemsMap = React.lazy(() =>
  import('@/shared/ui/FieldItemsMap').then((m) => ({ default: m.FieldItemsMap })),
);

function punchPinTone(item: PunchItem): FieldMapPin['tone'] {
  if (item.status === 'closed' || item.status === 'verified') return 'done';
  if (item.priority === 'critical') return 'critical';
  if (item.status === 'in_progress' || item.status === 'resolved') return 'progress';
  return 'open';
}
import { isDateOnlyPast } from '@/shared/lib/dates';
import { IssueHubLink } from '@/features/issues/IssueHubLink';
import { IssueNoticeButton } from '@/features/site-notices/IssueNoticeButton';
import { VideoHint } from '@/features/videos/VideoHint';

// The pin board pulls in the PDF renderer (pdfjs-dist), which is heavy. Keep it
// off the punchlist page's initial chunk so users who only use the list and
// kanban views never pay for it; it loads the first time the pins view opens.
const PunchPinBoard = React.lazy(() =>
  import('./PunchPinBoard').then((m) => ({ default: m.PunchPinBoard })),
);

/* ── Constants ─────────────────────────────────────────────────────────── */

interface Project {
  id: string;
  name: string;
  currency: string;
}

const PRIORITIES: PunchPriority[] = ['low', 'medium', 'high', 'critical'];
const STATUSES: PunchStatus[] = ['open', 'assigned', 'in_progress', 'resolved', 'verified', 'closed'];
const CATEGORIES: PunchCategory[] = [
  'structural',
  'mechanical',
  'electrical',
  'architectural',
  'plumbing',
  'finishing',
  'fire_safety',
  'hvac',
  'exterior',
  'landscaping',
  'general',
];

const KANBAN_COLUMNS: PunchStatus[] = [
  'open',
  'assigned',
  'in_progress',
  'resolved',
  'verified',
  'closed',
];

const PRIORITY_BADGE_VARIANT: Record<PunchPriority, 'neutral' | 'blue' | 'warning' | 'error'> = {
  low: 'neutral',
  medium: 'warning',
  high: 'error',
  critical: 'error',
};

/** Extra CSS applied to priority badges to differentiate medium (yellow) from high (orange). */
const PRIORITY_BADGE_CLS: Record<PunchPriority, string> = {
  low: '',
  medium: 'bg-semantic-warning-bg text-semantic-warning',
  high: 'bg-orange-100 text-orange-800 dark:bg-orange-900/30 dark:text-orange-300',
  critical: '',
};

/** Left-edge stripe colors for Kanban cards, keyed by priority. */
const PRIORITY_STRIPE_CLS: Record<PunchPriority, string> = {
  low: 'border-l-gray-300 dark:border-l-gray-600',
  medium: 'border-l-yellow-400 dark:border-l-yellow-500',
  high: 'border-l-orange-500 dark:border-l-orange-400',
  critical: 'border-l-red-500 dark:border-l-red-400',
};

const STATUS_BADGE_VARIANT: Record<PunchStatus, 'error' | 'warning' | 'blue' | 'success' | 'neutral'> = {
  open: 'error',
  assigned: 'blue',
  in_progress: 'warning',
  resolved: 'blue',
  verified: 'success',
  closed: 'neutral',
};

const STATUS_TRANSITION: Record<PunchStatus, { next: PunchStatus; labelKey: string; defaultLabel: string; icon: React.ElementType }[]> = {
  open: [
    { next: 'assigned', labelKey: 'punch.action_assign', defaultLabel: 'Assign', icon: UserCheck },
    { next: 'in_progress', labelKey: 'punch.action_start', defaultLabel: 'Start Work', icon: Play },
  ],
  // Owned but not started yet. Reopen/unassign back to "open" mirrors the
  // backend FSM (assigned -> open is legal).
  assigned: [
    { next: 'in_progress', labelKey: 'punch.action_start', defaultLabel: 'Start Work', icon: Play },
    { next: 'open', labelKey: 'punch.action_unassign', defaultLabel: 'Unassign', icon: XCircle },
  ],
  in_progress: [
    { next: 'resolved', labelKey: 'punch.action_resolve', defaultLabel: 'Mark Resolved', icon: CheckCircle2 },
  ],
  // Reopen targets must mirror the backend FSM (punchlist/service.py
  // VALID_TRANSITIONS): resolved/verified/closed may all go back to "open".
  // "in_progress" is NOT a legal reopen target and the API rejects it.
  resolved: [
    { next: 'verified', labelKey: 'punch.action_verify', defaultLabel: 'Verify', icon: ShieldCheck },
    { next: 'open', labelKey: 'punch.action_reopen', defaultLabel: 'Reopen', icon: XCircle },
  ],
  verified: [
    { next: 'closed', labelKey: 'punch.action_close', defaultLabel: 'Close', icon: CheckCircle2 },
    { next: 'open', labelKey: 'punch.action_reopen', defaultLabel: 'Reopen', icon: XCircle },
  ],
  closed: [
    { next: 'open', labelKey: 'punch.action_reopen', defaultLabel: 'Reopen', icon: XCircle },
  ],
};

/* ── Styling helpers ──────────────────────────────────────────────────── */

const inputCls =
  'oe-select oe-input-lg';
const textareaCls =
  'oe-textarea resize-none';

type ViewMode = 'list' | 'kanban' | 'pins' | 'map';

/* ── Source provenance badge ──────────────────────────────────────────── */

/**
 * Resolve the deep-link target for a punch item raised automatically from
 * another module. Reads the source ids the backend stamps into `metadata_`:
 *   - clash: `run_id` (-> the clash run that produced it) / `result_id`
 *   - inspection: `inspection_id` (-> the originating inspection, highlighted)
 *   - ncr: `ncr_id` when present (-> the NCR, highlighted), else the register
 * Returns null for an unknown / source-less item so the caller renders nothing.
 */
function resolvePunchSourceLink(item: PunchItem): { source: string; to: string } | null {
  const md = item.metadata ?? {};
  const source = typeof md.source === 'string' ? md.source : '';
  if (source === 'clash') {
    const runId = typeof md.run_id === 'string' ? md.run_id : '';
    return { source, to: runId ? `/clash?run=${runId}` : '/clash' };
  }
  if (source === 'inspection') {
    const inspectionId = typeof md.inspection_id === 'string' ? md.inspection_id : '';
    return {
      source,
      to: inspectionId
        ? `/projects/${item.project_id}/inspections?highlight=${inspectionId}`
        : '/inspections',
    };
  }
  if (source === 'ncr') {
    // Backend does not yet stamp an ncr id onto punch metadata; fall back to
    // the register and highlight the NCR when an id is available.
    const ncrId =
      typeof md.ncr_id === 'string'
        ? md.ncr_id
        : typeof md.source_ncr_id === 'string'
        ? md.source_ncr_id
        : '';
    return { source, to: ncrId ? `/ncr?highlight=${ncrId}` : '/ncr' };
  }
  return null;
}

function PunchSourceBadge({
  item,
  className,
}: {
  item: PunchItem;
  className?: string;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const link = resolvePunchSourceLink(item);
  if (!link) return null;

  const config: Record<string, { variant: 'error' | 'blue' | 'warning'; label: string }> = {
    clash: { variant: 'error', label: t('punch.source_clash', { defaultValue: 'From clash' }) },
    inspection: {
      variant: 'blue',
      label: t('punch.source_inspection', { defaultValue: 'From Inspection' }),
    },
    ncr: { variant: 'warning', label: t('punch.source_ncr', { defaultValue: 'From NCR' }) },
  };
  const cfg = config[link.source];
  if (!cfg) return null;

  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        navigate(link.to);
      }}
      className={clsx(
        'rounded-md transition-opacity hover:opacity-80 focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
        className,
      )}
      title={t('punch.source_open_hint', {
        defaultValue: 'Open the record this item was raised from',
      })}
    >
      <Badge variant={cfg.variant} size="sm">
        {cfg.label}
      </Badge>
    </button>
  );
}

/* ── KPI band ──────────────────────────────────────────────────────────

   The role-home KPI strip the founder picked as the reference pattern
   (issue #70). Built on the shared <KpiBand> + StatCard so it reads the
   same on every page that copies it. Every tile comes from the server
   summary, which counts the whole project.

   Three of them used to be counted here in the browser, over whatever rows
   the list endpoint had returned. That is one page - fifty items by default
   - so on any project bigger than a page the urgent count, the closed-this-
   week count and the average open age were all quietly measuring the page
   instead of the project, and got further from the truth the more work the
   project had. They are server aggregates now. Tiles stay clickable where a
   sensible drill-down exists, filtering the list below to the matching
   slice. */

/** Stable empty list, so an absent page does not re-run every memo below. */
const EMPTY_ITEMS: PunchItem[] = [];

/** Rows the pin board asks for. 100 is the server's hard cap on this route. */
const PIN_BOARD_LIMIT = 100;

interface PunchKpiActions {
  /** Show only the given statuses in the list below. */
  onFilterStatus: (status: PunchStatus | '') => void;
  /** Show only the given priority in the list below. */
  onFilterPriority: (priority: PunchPriority | '') => void;
}

function PunchKpiBand({
  summary,
  actions,
}: {
  summary: PunchSummary | undefined;
  actions: PunchKpiActions;
}) {
  const { t } = useTranslation();

  const metrics = useMemo(() => {
    const byStatus = summary?.by_status ?? {};

    // "Open" = the live workload still to be worked (open + in progress).
    // The server counts urgent_open over those same two states, so this
    // tile and the urgent one can never contradict each other.
    return {
      open: (byStatus['open'] ?? 0) + (byStatus['in_progress'] ?? 0),
      resolved: byStatus['resolved'] ?? 0,
      overdue: summary?.overdue ?? 0,
      urgentOpen: summary?.urgent_open ?? 0,
      closedThisWeek: summary?.closed_last_7_days ?? 0,
      // Null when nothing is open, so the tile renders a dash, not "0d".
      avgOpenAgeDays: summary?.avg_open_age_days ?? null,
      avgClose: summary?.avg_days_to_close,
    };
  }, [summary]);

  // Whole days on the tile. The server rounds the average to one decimal;
  // the strip has always read in days and a fractional count also makes
  // i18next pick plural forms off a non-integer.
  const dashOrDays = (n: number | null | undefined) =>
    n != null ? t('punch.kpi_days', { defaultValue: '{{count}}d', count: Math.round(n) }) : '-';

  const kpiItems: KpiBandItem[] = [
    {
      key: 'open',
      label: t('punch.kpi_open', { defaultValue: 'Open' }),
      value: metrics.open,
      sub: t('punch.kpi_open_sub', { defaultValue: 'still to action' }),
      icon: CircleDot,
      tone: metrics.open > 0 ? 'danger' : 'success',
      tintValue: metrics.open > 0,
      onClick: () => actions.onFilterStatus('open'),
      ariaLabel: t('punch.kpi_open_aria', {
        defaultValue: 'Filter to open items ({{count}})',
        count: metrics.open,
      }),
    },
    {
      key: 'overdue',
      label: t('punch.kpi_overdue', { defaultValue: 'Overdue' }),
      value: metrics.overdue,
      sub: t('punch.kpi_overdue_sub', { defaultValue: 'past due date' }),
      icon: AlertTriangle,
      tone: metrics.overdue > 0 ? 'danger' : 'default',
      tintValue: metrics.overdue > 0,
    },
    {
      key: 'urgent',
      label: t('punch.kpi_urgent', { defaultValue: 'Critical / High' }),
      value: metrics.urgentOpen,
      sub: t('punch.kpi_urgent_sub', { defaultValue: 'urgent and open' }),
      icon: Flame,
      tone: metrics.urgentOpen > 0 ? 'warning' : 'default',
      tintValue: metrics.urgentOpen > 0,
      onClick: () => actions.onFilterPriority('critical'),
      ariaLabel: t('punch.kpi_urgent_aria', {
        defaultValue: 'Filter to critical priority items',
      }),
    },
    {
      key: 'resolved',
      label: t('punch.kpi_resolved', { defaultValue: 'Resolved' }),
      value: metrics.resolved,
      sub: t('punch.kpi_resolved_sub', { defaultValue: 'awaiting verify' }),
      icon: CheckCircle2,
      tone: 'blue',
      tintValue: metrics.resolved > 0,
      onClick: () => actions.onFilterStatus('resolved'),
      ariaLabel: t('punch.kpi_resolved_aria', {
        defaultValue: 'Filter to resolved items ({{count}})',
        count: metrics.resolved,
      }),
    },
    {
      key: 'closed_week',
      label: t('punch.kpi_closed_week', { defaultValue: 'Closed this week' }),
      value: metrics.closedThisWeek,
      sub: t('punch.kpi_closed_week_sub', { defaultValue: 'last 7 days' }),
      icon: ShieldCheck,
      tone: 'success',
      tintValue: metrics.closedThisWeek > 0,
    },
    {
      key: 'age',
      label: t('punch.kpi_avg_age', { defaultValue: 'Avg open age' }),
      value: dashOrDays(metrics.avgOpenAgeDays),
      sub:
        metrics.avgClose != null
          ? t('punch.kpi_avg_close_sub', {
              defaultValue: '{{count}}d avg to close',
              count: metrics.avgClose,
            })
          : t('punch.kpi_avg_age_sub', { defaultValue: 'open items' }),
      icon: Timer,
      tone: 'default',
    },
  ];

  return <KpiBand items={kpiItems} columns={6} />;
}

/* ── Add Punch Item Modal ─────────────────────────────────────────────── */

interface PunchFormData {
  contract_id: string;
  title: string;
  description: string;
  priority: PunchPriority;
  category: PunchCategory;
  assigned_to: string;
  due_date: string;
  document_id: string;
  /** Zone, floor or room; sent as `area`. */
  location: string;
  asset: PunchAssetLink | null;
  location_id: string | null;
  /** Sheet page the pin sits on (1-based). Empty string when no pin. */
  page: string;
  /** Normalised pin coordinates on the sheet (0..1), as entered text. */
  location_x: string;
  location_y: string;
  /** Rework cost as typed, in the project's currency. Empty = not priced. */
  rework_cost: string;
}

const EMPTY_FORM: PunchFormData = {
  contract_id: '',
  title: '',
  description: '',
  priority: 'medium',
  category: 'general',
  assigned_to: '',
  due_date: '',
  document_id: '',
  location: '',
  asset: null,
  location_id: null,
  page: '',
  location_x: '',
  location_y: '',
  rework_cost: '',
};

/** Minimal drawing/document option for the punch-pin picker. */
interface PunchDrawingOption {
  id: string;
  filename: string;
}

/**
 * Build the markups deep-link that reopens the drawing a punch pin sits on.
 * Mirrors the file-manager consumer in MarkupsPage (`?openDoc=<id>&page=<n>`).
 * Returns null when there is no document to open.
 */
function punchDrawingLink(item: {
  document_id: string | null;
  page: number | null;
}): string | null {
  if (!item.document_id) return null;
  const params = new URLSearchParams({ openDoc: item.document_id });
  if (item.page != null) params.set('page', String(item.page));
  return `/markups?${params.toString()}`;
}

const PRIORITY_RADIO_COLORS: Record<PunchPriority, string> = {
  low: 'bg-surface-secondary text-content-secondary border-border peer-checked:bg-surface-tertiary peer-checked:border-border',
  medium: 'bg-blue-50 text-blue-700 border-blue-200 peer-checked:bg-blue-100 peer-checked:border-blue-500 dark:bg-blue-900/30 dark:text-blue-300 dark:border-blue-700',
  high: 'bg-semantic-warning-bg text-semantic-warning border-semantic-warning/30 peer-checked:bg-semantic-warning-bg peer-checked:border-semantic-warning',
  critical: 'bg-semantic-error-bg text-semantic-error border-semantic-error/30 peer-checked:bg-semantic-error-bg peer-checked:border-semantic-error',
};

function AddPunchModal({
  projectId,
  onClose,
  onSubmit,
  isPending,
  teamMembers,
  drawings,
  currency,
  areaSuggestions,
}: {
  projectId: string;
  onClose: () => void;
  onSubmit: (data: PunchFormData) => void;
  isPending: boolean;
  teamMembers: TeamMember[];
  drawings: PunchDrawingOption[];
  /** The project's ISO currency, '' when the project has none set. */
  currency: string;
  /** Areas already used on the project's items. */
  areaSuggestions: string[];
}) {
  const { t } = useTranslation();
  const [form, setForm] = useState<PunchFormData>(EMPTY_FORM);
  const [touched, setTouched] = useState(false);

  const set = <K extends keyof PunchFormData>(key: K, value: PunchFormData[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const titleError = touched && form.title.trim().length === 0;
  // A normalised pin coordinate must sit in the 0..1 range the backend accepts.
  const coordError = (v: string) => {
    if (!v.trim()) return false;
    const n = Number(v);
    return !Number.isFinite(n) || n < 0 || n > 1;
  };
  const xError = touched && coordError(form.location_x);
  const yError = touched && coordError(form.location_y);
  const reworkInvalid = !parseReworkCostInput(form.rework_cost).ok;
  const reworkError = touched && reworkInvalid;
  const canSubmit =
    form.title.trim().length > 0 &&
    !coordError(form.location_x) &&
    !coordError(form.location_y) &&
    !reworkInvalid;

  // The roster leads and the rest of the workspace follows it. The grouping
  // only appears once there is a roster: over a plain workspace list, a lone
  // group header says nothing.
  const rosterPeople = teamMembers.filter((m) => m.on_roster);
  const otherPeople = teamMembers.filter((m) => !m.on_roster);
  const assigneeOption = (m: TeamMember) => (
    <option key={m.id} value={m.id} disabled={m.assignable === false}>
      {m.assignable === false
        ? `${m.name} — ${t('punch.assignee_no_login', { defaultValue: 'no login' })}`
        : m.detail
          ? `${m.name} — ${m.detail}`
          : m.name}
    </option>
  );

  const handleSubmit = () => {
    setTouched(true);
    if (canSubmit) {
      onSubmit(form);
    }
  };

  return (
    <WideModal
      open
      onClose={onClose}
      busy={isPending}
      size="xl"
      title={t('punch.add_item', { defaultValue: 'Add Punch Item' })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={isPending}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" onClick={handleSubmit} disabled={isPending}>
            {isPending ? (
              <div className="h-4 w-4 animate-spin rounded-full border-2 border-white border-t-transparent mr-2 shrink-0" />
            ) : (
              <Plus size={16} className="mr-1.5 shrink-0" />
            )}
            <span>{t('punch.create_item', { defaultValue: 'Create Item' })}</span>
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField
          label={t('punch.field_title', { defaultValue: 'Title' })}
          required
          error={titleError ? t('punch.title_required', { defaultValue: 'Title is required' }) : undefined}
          span={2}
          htmlFor="punch-title"
        >
          <input
            id="punch-title"
            value={form.title}
            onChange={(e) => { set('title', e.target.value); setTouched(true); }}
            placeholder={t('punch.title_placeholder', {
              defaultValue: 'e.g. Missing fire seal on Level 3 penetration',
            })}
            className="oe-input oe-input-lg" aria-invalid={!!titleError}
            autoFocus
          />
        </WideModalField>

        <WideModalField
          label={t('punch.field_description', { defaultValue: 'Description' })}
          span={2}
          htmlFor="punch-description"
        >
          <textarea
            id="punch-description"
            value={form.description}
            onChange={(e) => set('description', e.target.value)}
            rows={2}
            className={textareaCls}
            placeholder={t('punch.description_placeholder', {
              defaultValue: 'Provide details about the issue...',
            })}
          />
        </WideModalField>

        <WideModalField
          label={t('punch.field_priority', { defaultValue: 'Priority' })}
          span={2}
        >
          <div className="flex items-center gap-2 flex-wrap">
            {PRIORITIES.map((p) => (
              <label key={p} className="relative cursor-pointer">
                <input
                  type="radio"
                  name="priority"
                  value={p}
                  checked={form.priority === p}
                  onChange={() => set('priority', p)}
                  className="peer sr-only"
                />
                <div
                  className={clsx(
                    'rounded-lg border px-3 py-1.5 text-center text-sm font-medium transition-all',
                    PRIORITY_RADIO_COLORS[p],
                  )}
                >
                  {t(`punch.priority_${p}`, {
                    defaultValue: p.charAt(0).toUpperCase() + p.slice(1),
                  })}
                </div>
              </label>
            ))}
          </div>
        </WideModalField>

        <WideModalField
          label={t('punch.field_category', { defaultValue: 'Category' })}
          htmlFor="punch-category"
        >
          <select
            id="punch-category"
            value={form.category}
            onChange={(e) => set('category', e.target.value as PunchCategory)}
            className={inputCls}
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {t(`punch.category_${c}`, {
                  defaultValue: c
                    .split('_')
                    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                    .join(' '),
                })}
              </option>
            ))}
          </select>
        </WideModalField>

        <WideModalField
          label={t('punch.field_assigned_to', { defaultValue: 'Assigned To' })}
          htmlFor="punch-assigned-to"
        >
          <select
            id="punch-assigned-to"
            value={form.assigned_to}
            onChange={(e) => set('assigned_to', e.target.value)}
            className={inputCls}
          >
            <option value="">
              {t('punch.unassigned', { defaultValue: 'Unassigned' })}
            </option>
            {/* People on the roster with no account are listed and disabled.
                Dropping them would send whoever is looking for the foreman off
                to create a duplicate user for him. Accounts nobody wrote down
                follow, so a snag assigned before anybody filled the roster in
                still shows the name it is assigned to. */}
            {rosterPeople.length === 0 ? (
              teamMembers.map(assigneeOption)
            ) : (
              <>
                <optgroup
                  label={t('people.group_on_project', { defaultValue: 'People on this project' })}
                >
                  {rosterPeople.map(assigneeOption)}
                </optgroup>
                {otherPeople.length > 0 ? (
                  <optgroup
                    label={t('people.group_workspace', {
                      defaultValue: 'Everyone in this workspace',
                    })}
                  >
                    {otherPeople.map(assigneeOption)}
                  </optgroup>
                ) : null}
              </>
            )}
          </select>
        </WideModalField>

        <WideModalField
          label={t('punch.field_due_date', { defaultValue: 'Due Date' })}
          htmlFor="punch-due-date"
        >
          <input
            id="punch-due-date"
            type="date"
            value={form.due_date}
            onChange={(e) => set('due_date', e.target.value)}
            className="oe-input oe-input-lg"
          />
        </WideModalField>

        <PunchAreaField
          label={t('punch.field_area', { defaultValue: 'Area or room' })}
          value={form.location}
          onChange={(value) => set('location', value)}
          suggestions={areaSuggestions}
          disabled={isPending}
          placeholder={t('punch.location_placeholder', {
            defaultValue: 'e.g. Building A, Level 3, Room 305',
          })}
        />
        <WideModalField
          label={t('locations.field_location', { defaultValue: 'Location' })}
          htmlFor="punch-location-id"
        >
          <LocationPicker id="punch-location-id" projectId={projectId} value={form.location_id}
            onChange={(id) => set('location_id', id)} disabled={isPending} />
        </WideModalField>
        <PunchAssetField projectId={projectId} value={form.asset}
          onChange={(value) => set('asset', value)} disabled={isPending} />

        {/* Without a project currency there is nothing honest to record the
            amount in: the API would stamp USD on it. */}
        <PunchContractField projectId={projectId} value={form.contract_id || null}
          onChange={value => set('contract_id', value ?? '')} disabled={isPending} />
        <WideModalField
          label={t('punch.field_rework_cost', { defaultValue: 'Rework cost' })}
          htmlFor="punch-rework-cost"
          error={
            reworkError
              ? t('punch.rework_cost_invalid', { defaultValue: 'Enter an amount of zero or more' })
              : undefined
          }
          hint={
            currency
              ? t('punch.rework_cost_hint', {
                  defaultValue: 'In {{currency}}. What it will cost to put this right. Leave empty until it is priced.',
                  currency,
                })
              : t('punch.rework_cost_no_currency', {
                  defaultValue: "Set the project's currency before pricing items.",
                })
          }
        >
          <input
            id="punch-rework-cost"
            type="text"
            inputMode="decimal"
            autoComplete="off"
            value={form.rework_cost}
            onChange={(e) => set('rework_cost', e.target.value)}
            disabled={!currency}
            placeholder="0.00"
            className={clsx('oe-input oe-input-lg', 'tabular-nums')}
          />
        </WideModalField>

        {/* ── Pin on drawing ──────────────────────────────────────────────
            Tie the snag to a sheet and an optional normalised pin so it can
            be reopened on the drawing. The document picker reuses the project
            documents list (no raw UUID input). */}
        <WideModalField
          label={t('punch.field_drawing', { defaultValue: 'Pin on drawing (optional)' })}
          htmlFor="punch-drawing"
          span={2}
        >
          <select
            id="punch-drawing"
            value={form.document_id}
            onChange={(e) => set('document_id', e.target.value)}
            className={inputCls}
          >
            <option value="">
              {t('punch.no_drawing', { defaultValue: 'No drawing' })}
            </option>
            {drawings.map((d) => (
              <option key={d.id} value={d.id}>
                {d.filename || d.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </WideModalField>

        {form.document_id && (
          <>
            <WideModalField
              label={t('punch.field_page', { defaultValue: 'Sheet page' })}
              htmlFor="punch-page"
            >
              <input
                id="punch-page"
                type="number"
                min={1}
                step={1}
                value={form.page}
                onChange={(e) => set('page', e.target.value)}
                placeholder="1"
                className="oe-input oe-input-lg"
              />
            </WideModalField>
            <WideModalField
              label={t('punch.field_pin', { defaultValue: 'Pin X / Y (0-1)' })}
              error={
                xError || yError
                  ? t('punch.pin_range_error', {
                      defaultValue: 'Coordinates must be between 0 and 1',
                    })
                  : undefined
              }
            >
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  min={0}
                  max={1}
                  step="0.001"
                  value={form.location_x}
                  onChange={(e) => set('location_x', e.target.value)}
                  placeholder="0.50"
                  aria-label={t('punch.field_pin_x', { defaultValue: 'Pin X (0-1)' })}
                  className="oe-input oe-input-lg" aria-invalid={!!xError}
                />
                <input
                  type="number"
                  min={0}
                  max={1}
                  step="0.001"
                  value={form.location_y}
                  onChange={(e) => set('location_y', e.target.value)}
                  placeholder="0.50"
                  aria-label={t('punch.field_pin_y', { defaultValue: 'Pin Y (0-1)' })}
                  className="oe-input oe-input-lg" aria-invalid={!!yError}
                />
              </div>
            </WideModalField>
          </>
        )}
      </WideModalSection>
    </WideModal>
  );
}

/* ── Kanban Card ──────────────────────────────────────────────────────── */

const PunchKanbanCard = React.memo(function PunchKanbanCard({
  item,
  onTransition,
  onOpen,
  onDelete: _onDelete,
}: {
  item: PunchItem;
  onTransition: (id: string, status: PunchStatus) => void;
  onOpen: (item: PunchItem) => void;
  onDelete: (id: string) => void;
}) {
  const { t } = useTranslation();
  const transitions = STATUS_TRANSITION[item.status] ?? [];

  const isOverdue =
    item.due_date &&
    item.status !== 'closed' &&
    item.status !== 'verified' &&
    isDateOnlyPast(item.due_date);

  return (
    <Card
      role="button"
      tabIndex={0}
      onClick={() => onOpen(item)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onOpen(item);
        }
      }}
      className={clsx(
        'p-3 mb-2 hover:shadow-md transition-shadow border-l-4 cursor-pointer',
        'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
        PRIORITY_STRIPE_CLS[item.priority],
        isOverdue && 'bg-semantic-error/10',
      )}
    >
      {/* Title: bold, clamped to 2 lines */}
      <h4 className={clsx(
        'text-sm font-semibold line-clamp-2',
        isOverdue ? 'text-semantic-error' : 'text-content-primary',
      )}>
        {item.title}
      </h4>
      <SavedOnDeviceBadge flag={(item as { _offline?: 'new' | 'edited' })._offline} />

      {/* Description: truncated single line */}
      {item.description && (
        <p className="text-xs text-content-tertiary mt-1 line-clamp-1">
          {item.description}
        </p>
      )}

      {/* Source provenance: a button that deep-links back to the clash,
          inspection or NCR this item was raised from. */}
      {resolvePunchSourceLink(item) && (
        <div className="mt-1">
          <PunchSourceBadge item={item} />
        </div>
      )}

      {/* Bottom row: avatar + due date */}
      <div className="flex items-center justify-between mt-3 text-xs text-content-tertiary">
        {/* Assignee avatar */}
        <div className="flex items-center gap-1.5">
          <AssigneeLabel raw={item.assigned_to} name={item.assigned_to_name} variant="card" />
        </div>

        {/* Due date + overdue + photos */}
        <div className="flex items-center gap-2">
          {(item.photos || []).length > 0 && (
            <div className="flex items-center gap-0.5">
              <Camera size={12} />
              <span>{(item.photos || []).length}</span>
            </div>
          )}
          {item.due_date && (
            <div
              className={clsx(
                'flex items-center gap-1',
                isOverdue && 'text-semantic-error font-medium',
              )}
            >
              {isOverdue ? <AlertTriangle size={12} /> : <Calendar size={12} />}
              <span>
                {fmtDate(item.due_date, { month: 'short', day: 'numeric' })}
              </span>
            </div>
          )}
        </div>
      </div>

      {/* Transition buttons */}
      {transitions.length > 0 && (
        <div className="flex items-center gap-1 mt-2.5 pt-2 border-t border-border-light">
          {transitions.map((tr) => {
            const Icon = tr.icon;
            return (
              <Button
                key={tr.next}
                variant="ghost"
                size="sm"
                onClick={(e) => {
                  e.stopPropagation();
                  onTransition(item.id, tr.next);
                }}
                className="text-xs shrink-0 whitespace-nowrap"
              >
                <Icon size={12} className="mr-1 shrink-0" />
                <span className="whitespace-nowrap">{t(tr.labelKey, { defaultValue: tr.defaultLabel })}</span>
              </Button>
            );
          })}
        </div>
      )}
    </Card>
  );
});

/* ── Kanban View ──────────────────────────────────────────────────────── */

function KanbanView({
  items,
  onTransition,
  onOpen,
  onDelete,
}: {
  items: PunchItem[];
  onTransition: (id: string, status: PunchStatus) => void;
  onOpen: (item: PunchItem) => void;
  onDelete: (id: string) => void;
}) {
  const { t } = useTranslation();

  const columns = useMemo(() => {
    const map = new Map<PunchStatus, PunchItem[]>();
    for (const st of KANBAN_COLUMNS) map.set(st, []);
    for (const item of items) {
      const col = map.get(item.status);
      if (col) col.push(item);
    }
    return map;
  }, [items]);

  const COLUMN_HEADER_CLS: Record<PunchStatus, string> = {
    open: 'bg-semantic-error-bg text-semantic-error',
    assigned: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900/30 dark:text-indigo-400',
    in_progress: 'bg-semantic-warning-bg text-semantic-warning',
    resolved: 'bg-blue-100 text-blue-800 dark:bg-blue-900/30 dark:text-blue-400',
    verified: 'bg-semantic-success-bg text-semantic-success',
    closed: 'bg-surface-secondary text-content-primary',
  };

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-3 lg:grid-cols-6">
      {KANBAN_COLUMNS.map((status) => {
        const colItems = columns.get(status) ?? [];
        return (
          <div key={status} className="flex flex-col">
            {/* Column header */}
            <div
              className={clsx(
                'rounded-lg px-3 py-2 mb-3 flex items-center justify-between',
                COLUMN_HEADER_CLS[status],
              )}
            >
              <span className="text-sm font-semibold">
                {t(`punch.status_${status}`, {
                  defaultValue: status
                    .split('_')
                    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                    .join(' '),
                })}
              </span>
              <span className="text-xs font-semibold rounded-full px-2 py-0.5 bg-white/30">
                {colItems.length}
              </span>
            </div>

            {/* Column items */}
            <div className="flex-1 min-h-[100px]">
              {colItems.length === 0 ? (
                <div className="flex items-center justify-center py-8 text-xs text-content-quaternary">
                  {t('punch.kanban_empty', { defaultValue: 'No items' })}
                </div>
              ) : (
                colItems.map((item) => (
                  <PunchKanbanCard
                    key={item.id}
                    item={item}
                    onTransition={onTransition}
                    onOpen={onOpen}
                    onDelete={onDelete}
                  />
                ))
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/* ── Main Page ─────────────────────────────────────────────────────────── */

export function PunchListPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);

  // Deep-link target (e.g. from an inspection's "Open punch item" toast). The
  // matching row scrolls into view and flashes once the data has loaded.
  const highlightId = searchParams.get('highlight');

  // State
  const [viewMode, setViewMode] = useState<ViewMode>('list');
  const [showAddModal, setShowAddModal] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterPriority, setFilterPriority] = useState<PunchPriority | ''>('');
  const [filterStatus, setFilterStatus] = useState<PunchStatus | ''>('');
  const [filterCategory, setFilterCategory] = useState<PunchCategory | ''>('');
  const [filterAssignee, setFilterAssignee] = useState('');
  const [filterArea, setFilterArea] = useState('');
  const [filterAsset, setFilterAsset] = useState('');
  const [filterLocation, setFilterLocation] = useState<string | null>(null);
  const [showFilters, setShowFilters] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  // Item detail drawer (opened from a list row, a kanban card, or a pin).
  const [detailItem, setDetailItem] = useState<PunchItem | null>(null);
  // Pin board focus when jumping in from "open on pin board" in the drawer.
  const [pinFocus, setPinFocus] = useState<{ docId: string | null; page: number | null }>({
    docId: null,
    page: null,
  });

  // Data queries
  const { data: projects = [] } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  const projectId = activeProjectId || projects[0]?.id || '';
  // Breadcrumb only links a project when one is explicitly in the global
  // context (never the projects[0] fallback), matching the rest of the cluster.
  const breadcrumbProjectName = activeProjectId
    ? projects.find((p) => p.id === activeProjectId)?.name
    : undefined;
  // Rework costs are entered in the project's currency and shown in the one
  // each was recorded in.
  const projectCurrency = projectCurrencyCode(projects.find((p) => p.id === projectId)?.currency);

  const { data: punchPage, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['punchlist', projectId, filterPriority, filterStatus, filterCategory, filterAssignee, filterArea, filterAsset, filterLocation],
    queryFn: () =>
      fetchPunchItems(projectId, {
        priority: filterPriority || undefined,
        status: filterStatus || undefined,
        category: filterCategory || undefined,
        assigned_to: filterAssignee || undefined,
        area: filterArea || undefined,
        asset_ref: filterAsset || undefined,
        location_id: filterLocation,
      }),
    enabled: !!projectId,
    refetchOnWindowFocus: true,
  });
  const punchRecords = useOfflineRecords('punch');
  const punchItems = useMemo(
    () => (punchPage ? overlayRecords(punchPage.items, punchRecords, { projectId }) : EMPTY_ITEMS),
    [punchPage, punchRecords, projectId],
  );

  const { data: summary } = useQuery({
    queryKey: ['punchlist-summary', projectId],
    queryFn: () => fetchPunchSummary(projectId),
    enabled: !!projectId,
  });

  // Unfiltered rows for the pin board, which draws every pinned item over
  // its drawing sheet and so cannot work from the filtered list. The KPI
  // band no longer reads this - it reads the server summary - but the pin
  // board still needs actual rows, and one page of them is all it gets.
  // Hence the notice above the board: past a page, pins are missing from
  // the sheet and nothing else on screen would say so.
  const { data: pinPage } = useQuery({
    queryKey: ['punchlist-pins', projectId],
    queryFn: () => fetchPunchItems(projectId, { limit: PIN_BOARD_LIMIT }),
    // Only when the board is on screen. Everything it feeds - the board, its
    // truncation notice - lives inside the pins branch, so on the register
    // view this was a second hundred-row fetch of the same endpoint nobody
    // read. Gated the same way the drawings query beside it already is.
    enabled: !!projectId && viewMode === 'pins',
    staleTime: 30_000,
  });
  const pinItems = pinPage?.items ?? EMPTY_ITEMS;

  const { data: teamMembers = [] } = useQuery({
    queryKey: ['team-members', projectId],
    queryFn: () => fetchTeamMembers(projectId),
    enabled: !!projectId,
  });

  // Project documents, used to pin a punch item to a drawing sheet (CONN-57)
  // and to render the visual pin board. Loaded when the add modal or the pin
  // board actually needs the list.
  const { data: drawings = [] } = useQuery<PunchDrawing[]>({
    queryKey: ['punchlist-drawings', projectId],
    queryFn: () => fetchPunchDrawings(projectId),
    enabled: !!projectId && (showAddModal || viewMode === 'pins'),
    staleTime: 60_000,
  });

  // Whether the register is currently showing rows, as opposed to the
  // loading skeleton, an error card, the empty state or the pin board.
  const showListTruncation =
    !!projectId && !isLoading && !isError && viewMode !== 'pins' && punchItems.length > 0;

  // Areas and assets to offer: those on the project's items, plus whatever is
  // filtered on now so the control never shows a value it cannot list.
  // A filtered page only holds its own matches, so the options are accumulated
  // per project: narrowing by one area must not make the others unselectable.
  const seenLocations = useRef<{ projectId: string; items: Map<string, PunchItem> }>({ projectId, items: new Map() });
  const filterOptions = useMemo(() => {
    if (seenLocations.current.projectId !== projectId) seenLocations.current = { projectId, items: new Map() };
    for (const it of [...(pinPage?.items ?? []), ...punchItems]) seenLocations.current.items.set(it.id, it);
    return locationOptions([...seenLocations.current.items.values()], filterArea, filterAsset);
  }, [projectId, pinPage, punchItems, filterArea, filterAsset]);

  // Client-side search
  const filteredItems = useMemo(() => {
    if (!searchQuery.trim()) return punchItems;
    const q = searchQuery.toLowerCase();
    return punchItems.filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        item.description.toLowerCase().includes(q) ||
        // Search the owner by the name that is on the screen, not only by the
        // id underneath it - typing the name you can see must find the row.
        (item.assigned_to_name && item.assigned_to_name.toLowerCase().includes(q)) ||
        (item.area && item.area.toLowerCase().includes(q)) ||
        (item.asset_label && item.asset_label.toLowerCase().includes(q)) ||
        (item.assigned_to && item.assigned_to.toLowerCase().includes(q)),
    );
  }, [punchItems, searchQuery]);

  // Insights read the full register, never the search-narrowed list: a KPI
  // that moves while you type is not a KPI.
  const insights = useModuleInsights('punchlist');
  const { datasets: insightDatasets, builtins: insightBuiltins } = useMemo(
    () => buildPunchlistInsights(punchItems, t),
    [punchItems, t],
  );

  // Clear stale selection whenever the project switches
  useEffect(() => {
    setSelectedIds(new Set());
  }, [projectId]);

  // A deep-link highlight only renders in the list view (the table row carries
  // the flash); switch to it so the targeted item is actually visible.
  useEffect(() => {
    if (highlightId) setViewMode('list');
  }, [highlightId]);

  // Once the highlighted item is present, let the row flash then drop the
  // ?highlight param (replace, preserving other params) so a refresh or
  // back-navigation does not re-trigger the highlight.
  useEffect(() => {
    if (!highlightId) return;
    if (!punchItems.some((it) => it.id === highlightId)) return;
    const timer = window.setTimeout(() => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.delete('highlight');
          return next;
        },
        { replace: true },
      );
    }, 2600);
    return () => window.clearTimeout(timer);
  }, [highlightId, punchItems, setSearchParams]);

  // Invalidation
  const invalidateAll = useCallback(
    () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ['punchlist'] }),
        qc.invalidateQueries({ queryKey: ['punchlist-summary'] }),
      ]),
    [qc],
  );

  // The pin board renders over the project-wide (unfiltered) `punchlist-pins`
  // list, whose key is NOT matched by the ['punchlist'] invalidation above.
  // Placing a pin must refresh that list so the new pin appears at once.
  const invalidatePins = useCallback(() => {
    invalidateAll();
    qc.invalidateQueries({ queryKey: ['punchlist-pins'] });
  }, [invalidateAll, qc]);

  // Mutations
  const createMut = useMutation({
    mutationFn: (data: CreatePunchPayload) =>
      createOrQueue<PunchItem>({
        kind: 'punch',
        payload: data as unknown as Record<string, unknown>,
        projectId: data.project_id,
        send: (body) => createPunchItem(body as unknown as CreatePunchPayload),
        optimistic: (localId) => ({
          id: localId,
          project_id: data.project_id,
          contract_id: data.contract_id ?? null,
          title: data.title,
          description: data.description ?? '',
          priority: data.priority ?? 'medium',
          status: 'open',
          category: data.category ?? null,
          assigned_to: data.assigned_to ?? null,
          assigned_to_name: null,
          due_date: data.due_date ?? null,
          document_id: data.document_id ?? null,
          page: data.page ?? null,
          location_x: data.location_x ?? null,
          location_y: data.location_y ?? null,
          photos: [],
          trade: data.trade ?? null,
          resolution_notes: null,
          verified_by: null,
          verified_by_name: null,
          metadata: {},
          created_by: null,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          resolved_at: null,
          verified_at: null,
          rework_cost: data.rework_cost ?? null,
          rework_cost_currency: data.rework_cost_currency ?? 'USD',
        }),
      }),
    onSuccess: (created) => {
      invalidateAll();
      setShowAddModal(false);
      addToast({
        type: 'success',
        title: created._offline
          ? t('offline_sync.saved_on_device', { defaultValue: 'Saved on this device' })
          : t('punch.item_created', { defaultValue: 'Punch item created' }),
      });
    },
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: e.message,
      }),
  });

  const transitionMut = useMutation({
    mutationFn: ({ id, status }: { id: string; status: PunchStatus }) =>
      transitionPunchStatus(id, status),
    onSuccess: async (_data, vars) => {
      // Hold the toast (and the pending state) until the list has refetched,
      // so the row never announces a status its buttons do not show yet.
      await invalidateAll();
      addToast({
        type: 'success',
        title: t('punch.status_updated', {
          defaultValue: 'Status updated to {{status}}',
          status: t(`punch.status_${vars.status}`, {
            defaultValue: vars.status.replace('_', ' '),
          }),
        }),
      });
    },
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: e.message,
      }),
  });

  const delMut = useMutation({
    mutationFn: (id: string) => deletePunchItem(id),
    onSuccess: () => {
      invalidateAll();
      addToast({
        type: 'success',
        title: t('punch.item_deleted', { defaultValue: 'Punch item deleted' }),
      });
    },
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: e.message,
      }),
  });

  const bulkCloseMut = useMutation({
    mutationFn: (ids: string[]) => bulkClose(ids, projectId),
    onSuccess: (data) => {
      invalidateAll();
      setSelectedIds(new Set());
      // Only verified items are closed; the rest come back as `not_verified`
      // and keep their status, which is a lifecycle answer, not a failure.
      const notVerified = data.errors.filter((e) => e.error === 'not_verified').length;
      const failed = data.errors.length - notVerified;
      const details = [
        data.skipped || failed
          ? t('punch.bulk_close_detail', {
              defaultValue: '{{skipped}} skipped, {{errors}} error(s)',
              skipped: data.skipped,
              errors: failed,
            })
          : '',
        notVerified
          ? t('punch.bulk_close_not_verified', {
              defaultValue: 'Not verified yet, left as they were: {{n}}',
              n: notVerified,
            })
          : '',
      ].filter(Boolean);
      addToast({
        type: data.errors.length > 0 ? 'warning' : 'success',
        title: t('punch.bulk_close_done', {
          defaultValue: 'Closed {{closed}} item(s)',
          closed: data.closed,
        }),
        message: details.length ? details.join(' · ') : undefined,
      });
    },
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: e.message,
      }),
  });

  // The printable punch list for the project, on the company letterhead when
  // one is set. It covers every item of the project, not the filtered view.
  const pdfMut = useMutation({
    mutationFn: () => downloadPunchListPdf(projectId),
    onError: (e: Error) =>
      addToast({
        type: 'error',
        title: t('common.export_failed', { defaultValue: 'Export failed' }),
        message: e.message,
      }),
  });

  // Selection helpers
  const toggleSelect = useCallback((id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const clearSelection = useCallback(() => setSelectedIds(new Set()), []);

  const handleBulkClose = useCallback(async () => {
    if (selectedIds.size === 0) return;
    const ok = await confirm({
      title: t('punch.confirm_bulk_close_title', {
        defaultValue: 'Close selected items?',
      }),
      message: t('punch.confirm_bulk_close_message', {
        defaultValue:
          'Close {{count}} punch item(s)? Only verified items are closed. Items already closed are skipped and the rest keep their status.',
        count: selectedIds.size,
      }),
      confirmLabel: t('punch.action_close', { defaultValue: 'Close' }),
      variant: 'warning',
    });
    if (ok) bulkCloseMut.mutate(Array.from(selectedIds));
  }, [selectedIds, bulkCloseMut, confirm, t]);

  // Handlers
  const handleCreateSubmit = useCallback(
    (formData: PunchFormData) => {
      const pageNum = formData.page.trim() ? Number(formData.page) : undefined;
      const xNum = formData.location_x.trim() ? Number(formData.location_x) : undefined;
      const yNum = formData.location_y.trim() ? Number(formData.location_y) : undefined;
      const rework = parseReworkCostInput(formData.rework_cost);
      const reworkCost = rework.ok && rework.value !== null && projectCurrency ? rework.value : undefined;
      createMut.mutate({
        project_id: projectId,
        title: formData.title,
        contract_id: formData.contract_id || null,
        description: formData.description || undefined,
        priority: formData.priority,
        category: formData.category,
        assigned_to: formData.assigned_to || undefined,
        area: formData.location.trim() || undefined,
        location_id: formData.location_id,
        ...(formData.asset ?? {}),
        due_date: formData.due_date || undefined,
        document_id: formData.document_id || undefined,
        // Pin is only meaningful when tied to a drawing.
        page: formData.document_id && pageNum != null && Number.isFinite(pageNum) ? pageNum : undefined,
        location_x:
          formData.document_id && xNum != null && Number.isFinite(xNum) ? xNum : undefined,
        location_y:
          formData.document_id && yNum != null && Number.isFinite(yNum) ? yNum : undefined,
        rework_cost: reworkCost,
        // Sent even for an unpriced item, so a price added later from the
        // drawer is not the first place the row learns its currency.
        rework_cost_currency: projectCurrency || undefined,
      });
    },
    [createMut, projectId, projectCurrency],
  );

  const handleTransition = useCallback(
    (id: string, status: PunchStatus) => {
      const row = punchItems.find((it) => it.id === id);
      if (status === 'open' && row && needsReopenReason(row.status)) {
        // A reopen carries a reason; the drawer has the note field.
        setDetailItem(row);
        addToast({
          type: 'info',
          title: t('punch.reopen_reason_required', { defaultValue: 'Say why this item is being reopened' }),
        });
        return;
      }
      transitionMut.mutate({ id, status });
    },
    [transitionMut, punchItems, addToast, t],
  );

  const handleDelete = useCallback(
    async (id: string) => {
      const ok = await confirm({
        title: t('punch.confirm_delete_title', {
          defaultValue: 'Delete punch list item?',
        }),
        message: t('punchlist.confirm_delete', {
          defaultValue: 'Delete this punch list item? This cannot be undone.',
        }),
        confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
        variant: 'danger',
      });
      if (ok) delMut.mutate(id);
    },
    [delMut, confirm, t],
  );

  // Open the item detail drawer (from a list row, kanban card, or pin).
  const openDetail = useCallback((item: PunchItem) => setDetailItem(item), []);
  const mapPins = useMemo<FieldMapPin[]>(
    () =>
      filteredItems
        .filter((it) => hasValidPin(it.geo_lat, it.geo_lon))
        .map((it) => ({
          id: it.id,
          lat: it.geo_lat as number,
          lon: it.geo_lon as number,
          label: it.title,
          tone: punchPinTone(it),
        })),
    [filteredItems],
  );

  // Jump from the detail drawer to the pin board focused on the item's sheet.
  const handleOpenPinBoard = useCallback((item: PunchItem) => {
    setDetailItem(null);
    setPinFocus({ docId: item.document_id, page: item.page });
    setViewMode('pins');
  }, []);

  return (
    <div className="animate-fade-in space-y-5">
      {/* Breadcrumb: the Home icon already links to the dashboard, and a lone
          module label auto-hides (MODULE_STYLE_GUIDE section 2.1), so no
          literal "Dashboard" item. A project link is added once one is in
          context, matching the rest of the quality cluster. */}
      <Breadcrumb
        items={[
          ...(breadcrumbProjectName && activeProjectId
            ? [{ label: breadcrumbProjectName, to: `/projects/${activeProjectId}` }]
            : []),
          { label: t('punch.title', { defaultValue: 'Punch List' }) },
        ]}
      />

      {/* ── Header: subtitle + primary actions ─────────────────────────── */}
      {/* Module title and icon live in the global top app bar; project
          selection is handled by the global top bar and read here from the
          shared project context. */}
      <PageHeader
        srTitle={t('punch.title', { defaultValue: 'Punch List' })}
        subtitle={t('punch.header_subtitle', {
          defaultValue: 'Track snags and deficiencies through to close-out',
        })}
        actions={
          <>
            {/* Order is priority: PageHeader keeps the primary and the first four, the rest go to "...". */}
            <Button
              variant="primary"
              size="sm"
              onClick={() => setShowAddModal(true)}
              disabled={!projectId}
              icon={<Plus size={14} />}
            >
              {t('punch.new_item', { defaultValue: 'New Item' })}
            </Button>
            {projectId && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => pdfMut.mutate()}
                disabled={pdfMut.isPending}
                data-testid="punchlist-export-pdf"
                icon={
                  pdfMut.isPending ? (
                    <Loader2 size={14} className="animate-spin" />
                  ) : (
                    <FileDown size={14} />
                  )
                }
              >
                {t('rfi.export_pdf', { defaultValue: 'Export PDF' })}
              </Button>
            )}
            {projectId && <PunchBcfButtons projectId={projectId} selectedIds={Array.from(selectedIds)} />}
            {projectId && (
              <Button
                variant="secondary"
                size="sm"
                icon={<MapPin size={14} />}
                onClick={() => navigate(`/projects/${projectId}/geo`)}
                title={t('geo_hub.view_on_map', { defaultValue: 'View on map' })}
                data-testid="punchlist-view-on-map"
              >
                {t('geo_hub.view_on_map', { defaultValue: 'View on map' })}
              </Button>
            )}
            <VoiceEntry
              projectId={projectId}
              target="defect"
              triggerLabel={t('voice.trigger_defect', { defaultValue: 'Voice defect' })}
              onConfirm={async (d) => {
                const location = getField(d.fields, 'location').trim();
                const desc = getField(d.fields, 'description').trim();
                const description = location
                  ? `${desc ? `${desc}\n` : ''}${t('voice.location_line', { defaultValue: 'Location' })}: ${location}`
                  : desc;
                await createMut.mutateAsync({
                  project_id: projectId,
                  title: getField(d.fields, 'title'),
                  description: description || undefined,
                  priority: (getField(d.fields, 'priority') || 'medium') as PunchPriority,
                  category: (getField(d.fields, 'category') || 'general') as PunchCategory,
                  trade: getField(d.fields, 'trade') || undefined,
                });
              }}
            />
            <InsightsToggleButton open={insights.open} onClick={insights.toggle} />
            <ModuleGuideButton content={punchlistGuide} />
            <IssueHubLink />
            <IssueNoticeButton projectId={projectId} sourceType="punch_item" />
            <SyncStatusPill />
            <VideoHint topic="punch-list" className="self-center" />
          </>
        }
      />

      <InsightsPanel
        open={insights.open}
        title={t('punch.insights.title', { defaultValue: 'Punch list insights' })}
        datasets={insightDatasets}
        builtins={insightBuiltins}
        custom={insights.custom}
        onAdd={insights.addCustom}
        onUpdate={insights.updateCustom}
        onRemove={insights.removeCustom}
        onCollapse={() => insights.setOpen(false)}
      />

      <SectionIntro
        storageKey="punchlist"
        title={t('punch.intro_title', {
          defaultValue: 'Nothing slips through at handover',
        })}
        more={
          <IntroRichText
            text={t('punch.intro_more', {
              defaultValue:
                'Near the end of a job the small stuff piles up: a scuffed door, a missing fire seal, a tile that is not bedded right, a socket that does not work. These are not formal non-conformances, they are snags that just need someone to go and fix them and someone else to confirm they are done. The Punch List is the running register of that outstanding work, so handover is not held up by a hundred half-remembered items on a clipboard.\n\n**You put in:**\n- Punch items with a title, description and a photo or two of the problem\n- A priority (low to critical), a category (structural, MEP, finishing and so on) and a location\n- An assignee and a due date so each item has an owner and a deadline\n- Items raised automatically from a failed inspection, an NCR or a model clash, tagged with their source\n\n**You get out:**\n- A KPI strip showing total, open, in-progress, resolved, overdue and average days to close\n- A Kanban board to manage flow and a list view for bulk triage and close-out\n- A clear status lifecycle for every item, with overdue items flagged in red\n- Bulk close, per-item photos and a map view to see snags by location on site\n\n**How it works day to day:**\n1. Capture the snag during a walkthrough, set its priority and location, and assign it.\n2. The owner moves it Open to In Progress to Resolved as they work it.\n3. A checker verifies the fix and moves it Resolved to Verified to Closed.\n4. If the fix does not hold up on a re-check, reopen it straight back to Open from Resolved, Verified or Closed.\n5. Use the list view to multi-select and bulk close a batch once a zone is signed off.\n\nThe status flow is enforced by the backend, so only legal moves are offered, and reopen always goes back to Open rather than an invalid intermediate state. Items that came from a failed Inspection or an NCR keep a source badge so you can trace them to their origin, which keeps the inspect, defect and close-out loop honest right through to handover.',
            })}
          />
        }
        links={[
          {
            label: t('punch.intro_link_inspections', { defaultValue: 'Inspections' }),
            onClick: () => navigate('/inspections'),
          },
          {
            label: t('punch.intro_link_ncr', { defaultValue: 'NCRs' }),
            onClick: () => navigate('/ncr'),
          },
        ]}
      >
        {t('punch.intro_body', {
          defaultValue:
            'Punch list items capture outstanding work, snags and minor defects. Move each item Open to In Progress to Resolved to Verified to Closed, and reopen anything back to Open straight from Resolved, Verified or Closed when a fix does not hold up on a re-check. Items raised from a failed inspection or an NCR are tagged with their source so you can trace them back. Use the Kanban view to manage flow, the list view for bulk triage.',
        })}
      </SectionIntro>

      {/* KPI strip - the role-home reference band (issue #70). */}
      <PunchKpiBand
        summary={summary}
        actions={{
          onFilterStatus: (status) => {
            setFilterStatus(status);
            setShowFilters(true);
          },
          onFilterPriority: (priority) => {
            setFilterPriority(priority);
            setShowFilters(true);
          },
        }}
      />

      {/* Toolbar */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
        {/* Search */}
        <div className="relative flex-1 max-w-sm">
          <Search
            size={14}
            className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary"
          />
          <input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t('punch.search', {
              defaultValue: 'Search title, description, location...',
            })}
            aria-label={t('punch.search', { defaultValue: 'Search title, description, location...' })}
            className="oe-input pl-9"
          />
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setShowFilters(!showFilters)}
            className={clsx('shrink-0 whitespace-nowrap', showFilters && 'text-oe-blue')}
          >
            <Filter size={14} className="mr-1.5 shrink-0" />
            <span className="whitespace-nowrap">{t('common.filters', { defaultValue: 'Filters' })}</span>
          </Button>

          {/* View toggle */}
          <div className="inline-flex h-8 items-center rounded-lg border border-border bg-surface-primary p-0.5">
            <button
              onClick={() => setViewMode('list')}
              aria-label={t('punch.view_list', { defaultValue: 'List view' })}
              data-oe-segment
              aria-pressed={viewMode === 'list'}
              className={clsx(
                'flex h-full items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors',
                viewMode === 'list'
                  ? 'bg-surface-tertiary text-content-primary'
                  : 'text-content-secondary hover:text-content-primary',
              )}
              title={t('punch.view_list', { defaultValue: 'List view' })}
            >
              <LayoutList size={14} />
              <span className="hidden sm:inline">
                {t('punch.view_list', { defaultValue: 'List' })}
              </span>
            </button>
            <button
              onClick={() => setViewMode('kanban')}
              data-oe-segment
              aria-pressed={viewMode === 'kanban'}
              className={clsx(
                'flex h-full items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors',
                viewMode === 'kanban'
                  ? 'bg-surface-tertiary text-content-primary'
                  : 'text-content-secondary hover:text-content-primary',
              )}
              aria-label={t('punch.view_kanban', { defaultValue: 'Kanban view' })}
              title={t('punch.view_kanban', { defaultValue: 'Kanban view' })}
            >
              <Columns3 size={14} />
              <span className="hidden sm:inline">
                {t('punch.view_kanban', { defaultValue: 'Kanban' })}
              </span>
            </button>
            <button
              onClick={() => setViewMode('pins')}
              data-oe-segment
              aria-pressed={viewMode === 'pins'}
              className={clsx(
                'flex h-full items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors',
                viewMode === 'pins'
                  ? 'bg-surface-tertiary text-content-primary'
                  : 'text-content-secondary hover:text-content-primary',
              )}
              aria-label={t('punch.view_pins', { defaultValue: 'Pin board view' })}
              title={t('punch.view_pins', { defaultValue: 'Pin board view' })}
            >
              <MapPin size={14} />
              <span className="hidden sm:inline">
                {t('punch.view_pins', { defaultValue: 'Pins' })}
              </span>
            </button>
            <button
              onClick={() => setViewMode('map')}
              data-oe-segment
              aria-pressed={viewMode === 'map'}
              className={clsx(
                'flex h-full items-center gap-1.5 rounded-sm px-2.5 text-xs font-medium transition-colors',
                viewMode === 'map'
                  ? 'bg-surface-tertiary text-content-primary'
                  : 'text-content-secondary hover:text-content-primary',
              )}
              aria-label={t('punch.view_map', { defaultValue: 'Map view' })}
              title={t('punch.view_map', { defaultValue: 'Map view' })}
              data-testid="punchlist-view-map"
            >
              <Globe2 size={14} />
              <span className="hidden sm:inline">
                {t('punch.view_map_short', { defaultValue: 'Map' })}
              </span>
            </button>
          </div>
        </div>
      </div>

      {/* Collapsible filters */}
      {showFilters && (
        <div className="flex flex-wrap gap-2 animate-fade-in">
          <select
            value={filterPriority}
            onChange={(e) => setFilterPriority(e.target.value as PunchPriority | '')}
            aria-label={t('punch.all_priorities', { defaultValue: 'All Priorities' })}
            className={`oe-select max-w-[160px]`}
          >
            <option value="">
              {t('punch.all_priorities', { defaultValue: 'All Priorities' })}
            </option>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {t(`punch.priority_${p}`, {
                  defaultValue: p.charAt(0).toUpperCase() + p.slice(1),
                })}
              </option>
            ))}
          </select>

          <select
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value as PunchStatus | '')}
            aria-label={t('punch.all_statuses', { defaultValue: 'All Statuses' })}
            className={`oe-select max-w-[160px]`}
          >
            <option value="">
              {t('punch.all_statuses', { defaultValue: 'All Statuses' })}
            </option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`punch.status_${s}`, {
                  defaultValue: s
                    .split('_')
                    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                    .join(' '),
                })}
              </option>
            ))}
          </select>

          <select
            value={filterCategory}
            onChange={(e) => setFilterCategory(e.target.value as PunchCategory | '')}
            aria-label={t('punch.all_categories', { defaultValue: 'All Categories' })}
            className={`oe-select max-w-[160px]`}
          >
            <option value="">
              {t('punch.all_categories', { defaultValue: 'All Categories' })}
            </option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {t(`punch.category_${c}`, {
                  defaultValue: c
                    .split('_')
                    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                    .join(' '),
                })}
              </option>
            ))}
          </select>

          <select
            value={filterArea}
            onChange={(e) => setFilterArea(e.target.value)}
            aria-label={t('punch.all_areas', { defaultValue: 'All Areas' })}
            className={`oe-select max-w-[180px]`}
          >
            <option value="">{t('punch.all_areas', { defaultValue: 'All Areas' })}</option>
            {filterOptions.areas.map((area) => (
              <option key={area} value={area}>{area}</option>
            ))}
          </select>

          <div className="max-w-[180px]" aria-label={t('locations.filter_location', { defaultValue: 'Location' })}>
            <LocationPicker projectId={projectId} value={filterLocation} onChange={(id) => setFilterLocation(id)} />
          </div>

          <select
            value={filterAsset}
            onChange={(e) => setFilterAsset(e.target.value)}
            aria-label={t('punch.all_assets', { defaultValue: 'All Assets' })}
            className={`oe-select max-w-[180px]`}
          >
            <option value="">{t('punch.all_assets', { defaultValue: 'All Assets' })}</option>
            {filterOptions.assets.map((asset) => (
              <option key={asset.ref} value={asset.ref}>{asset.label}</option>
            ))}
          </select>

          <select
            value={filterAssignee}
            onChange={(e) => setFilterAssignee(e.target.value)}
            aria-label={t('punch.all_assignees', { defaultValue: 'All Assignees' })}
            className={`oe-select max-w-[180px]`}
          >
            <option value="">
              {t('punch.all_assignees', { defaultValue: 'All Assignees' })}
            </option>
            {/* The filter only offers people who can hold a snag: somebody
                with no account can never appear in `assigned_to`, so listing
                them here would only offer filters that match nothing. */}
            {teamMembers
              .filter((m) => m.assignable !== false)
              .map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
          </select>
        </div>
      )}

      {/* Content */}
      <div>
        {/* Shown whenever the server actually returned rows. The loading,
            error and no-project states are untouched, and the pin board
            carries its own notice for its own fetch. It does still sit above
            the "no matching items" state, deliberately and as the finance
            register already does: the search below is client-side, so a
            search that finds nothing is exactly when the reader has to be
            told only part of the register was searched. A project with no
            items at all is unaffected, because then total is 0 and the
            notice renders nothing. The page it describes is always the
            server's, never `filteredItems`: pairing a narrowed count with
            the server total would print a sentence true of neither. */}
        {showListTruncation && punchPage && (
          <TruncationNotice page={punchPage} className="mb-2" />
        )}
        {!projectId ? (
          <RequiresProject
            emptyHint={t('punch.no_project_desc', {
              defaultValue:
                'Select a project from the dropdown above to view and manage punch list items.',
            })}
          >{null}</RequiresProject>
        ) : isLoading ? (
          <SkeletonTable rows={6} columns={5} />
        ) : isError ? (
          <RecoveryCard error={error} onRetry={() => refetch()} />
        ) : viewMode === 'pins' ? (
          <React.Suspense fallback={<SkeletonTable rows={6} columns={5} />}>
            {pinPage && <TruncationNotice page={pinPage} className="mb-2" />}
            <PunchPinBoard
              items={pinItems}
              drawings={drawings}
              onOpenItem={openDetail}
              onPinned={invalidatePins}
              initialDocId={pinFocus.docId}
              initialPage={pinFocus.page}
            />
          </React.Suspense>
        ) : viewMode === 'map' ? (
          <React.Suspense fallback={<SkeletonTable rows={6} columns={5} />}>
            <FieldItemsMap
              pins={mapPins}
              total={filteredItems.length}
              onSelect={(id) => {
                const hit = filteredItems.find((it) => it.id === id);
                if (hit) openDetail(hit);
              }}
              selectedId={detailItem?.id ?? null}
            />
          </React.Suspense>
        ) : filteredItems.length === 0 ? (
          <EmptyState
            icon={<ListChecks size={28} strokeWidth={1.5} />}
            title={
              searchQuery || filterPriority || filterStatus || filterCategory || filterAssignee || filterArea || filterAsset || filterLocation
                ? t('punch.no_results_title', { defaultValue: 'No matching items' })
                : t('punch.empty_title', { defaultValue: 'No punch list items' })
            }
            description={
              searchQuery || filterPriority || filterStatus || filterCategory || filterAssignee || filterArea || filterAsset || filterLocation
                ? t('punch.no_results_desc', {
                    defaultValue: 'Try adjusting your search or filter criteria.',
                  })
                : t('punch.empty_desc', {
                    defaultValue:
                      'Create punch list items to track deficiencies, snags, and outstanding work.',
                  })
            }
            action={
              !(searchQuery || filterPriority || filterStatus || filterCategory || filterAssignee || filterArea || filterAsset || filterLocation)
                ? {
                    label: t('punch.new_item', { defaultValue: 'New Item' }),
                    onClick: () => setShowAddModal(true),
                  }
                : undefined
            }
          />
        ) : viewMode === 'kanban' ? (
          <KanbanView
            items={filteredItems}
            onTransition={handleTransition}
            onOpen={openDetail}
            onDelete={handleDelete}
          />
        ) : (
          <Card className="overflow-hidden">
            {/* Bulk-action bar: visible only when items are selected. */}
            {selectedIds.size > 0 && (
              <div className="flex items-center justify-between gap-3 px-4 py-2 border-b border-border-light bg-oe-blue/5">
                <span className="text-sm text-content-secondary">
                  {t('punch.selection_count', {
                    defaultValue: '{{count}} selected',
                    count: selectedIds.size,
                  })}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={clearSelection}
                    disabled={bulkCloseMut.isPending}
                  >
                    {t('common.cancel', { defaultValue: 'Cancel' })}
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={handleBulkClose}
                    disabled={bulkCloseMut.isPending}
                    icon={<CheckCircle2 size={14} />}
                  >
                    {bulkCloseMut.isPending
                      ? t('punch.bulk_closing', { defaultValue: 'Closing...' })
                      : t('punch.bulk_close', {
                          defaultValue: 'Close selected ({{count}})',
                          count: selectedIds.size,
                        })}
                  </Button>
                </div>
              </div>
            )}
            <div className="overflow-x-auto">
              <table className="oe-table">
                <thead>
                  <tr className="bg-surface-secondary/50">
                    <th className="w-8">
                      <input
                        type="checkbox"
                        aria-label={t('punch.select_all', { defaultValue: 'Select all' })}
                        checked={
                          filteredItems.length > 0 &&
                          filteredItems.every((it) => selectedIds.has(it.id))
                        }
                        onChange={(e) => {
                          if (e.target.checked) {
                            setSelectedIds(new Set(filteredItems.map((it) => it.id)));
                          } else {
                            setSelectedIds(new Set());
                          }
                        }}
                        className="h-4 w-4 rounded border-border accent-oe-blue cursor-pointer"
                      />
                    </th>
                    <th>
                      {t('punch.col_title', { defaultValue: 'Title' })}
                    </th>
                    <th>
                      {t('punch.col_priority', { defaultValue: 'Priority' })}
                    </th>
                    <th>
                      {t('punch.col_status', { defaultValue: 'Status' })}
                    </th>
                    <th>
                      {t('punch.col_category', { defaultValue: 'Category' })}
                    </th>
                    <th>
                      {t('punch.col_assigned_to', { defaultValue: 'Assigned To' })}
                    </th>
                    <th>
                      {t('punch.col_due_date', { defaultValue: 'Due Date' })}
                    </th>
                    <th>
                      {t('punch.col_photos', { defaultValue: 'Photos' })}
                    </th>
                    <th className="text-right">
                      {t('punch.col_rework_cost', { defaultValue: 'Rework cost' })}
                    </th>
                    <th className="text-right">
                      {t('common.actions', { defaultValue: 'Actions' })}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredItems.map((item) => (
                    <PunchTableRow
                      key={item.id}
                      item={item}
                      onTransition={handleTransition}
                      onOpen={openDetail}
                      onDelete={handleDelete}
                      selected={selectedIds.has(item.id)}
                      onToggleSelect={toggleSelect}
                      highlight={highlightId === item.id}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </div>

      {/* Add modal */}
      {showAddModal && (
        <AddPunchModal
          projectId={projectId}
          onClose={() => setShowAddModal(false)}
          onSubmit={handleCreateSubmit}
          isPending={createMut.isPending}
          teamMembers={teamMembers}
          drawings={drawings}
          currency={projectCurrency}
          areaSuggestions={filterOptions.areas}
        />
      )}

      {/* Item detail drawer - photo gallery, closure stepper, sheet pin. */}
      {detailItem && (
        <PunchDetailDrawer
          itemId={detailItem.id}
          projectId={projectId}
          initialItem={detailItem}
          projectCurrency={projectCurrency}
          onClose={() => setDetailItem(null)}
          onOpenPinBoard={handleOpenPinBoard}
        />
      )}

      <ConfirmDialog {...confirmProps} />

      {/* Mobile PWA, Slice 1. Bottom-anchored quick-action FAB visible
          only on small viewports, with a comfortable tap target. */}
      <button
        type="button"
        onClick={() => setShowAddModal(true)}
        disabled={!projectId}
        aria-label={t('punch.new_item', { defaultValue: 'New Item' })}
        className="fixed bottom-5 right-5 z-40 inline-flex h-14 w-14 min-h-[44px] min-w-[44px] items-center justify-center rounded-full bg-oe-blue text-white shadow-lg ring-1 ring-black/5 transition-transform hover:scale-105 active:scale-95 disabled:opacity-50 disabled:hover:scale-100 sm:hidden"
      >
        <Plus size={22} />
      </button>
    </div>
  );
}

/* ── Table Row ─────────────────────────────────────────────────────────── */

const PunchTableRow = React.memo(function PunchTableRow({
  item,
  onTransition,
  onOpen,
  onDelete,
  selected,
  onToggleSelect,
  highlight,
}: {
  item: PunchItem;
  onTransition: (id: string, status: PunchStatus) => void;
  onOpen: (item: PunchItem) => void;
  onDelete: (id: string) => void;
  selected: boolean;
  onToggleSelect: (id: string) => void;
  /** When set (from a ?highlight deep-link) the row scrolls into view and
   *  flashes a highlight ring. */
  highlight?: boolean;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const transitions = STATUS_TRANSITION[item.status] ?? [];
  const rowRef = useRef<HTMLTableRowElement>(null);
  const [flash, setFlash] = useState(false);
  const drawingLink = punchDrawingLink(item);

  useEffect(() => {
    if (!highlight) return;
    setFlash(true);
    rowRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const timer = window.setTimeout(() => setFlash(false), 2400);
    return () => window.clearTimeout(timer);
  }, [highlight]);

  const isOverdue =
    item.due_date &&
    item.status !== 'closed' &&
    item.status !== 'verified' &&
    isDateOnlyPast(item.due_date);

  const formattedDueDate = useMemo(() => {
    if (!item.due_date) return '-';
    return fmtDate(item.due_date);
  }, [item.due_date]);
  const reworkCost = formatReworkCost(item);

  return (
    <tr
      ref={rowRef}
      className={clsx(
        'transition-colors scroll-mt-24',
        flash && 'ring-2 ring-inset ring-oe-blue/50',
        flash
          ? 'bg-oe-blue/10'
          : selected
          ? 'bg-oe-blue/5 hover:bg-oe-blue/10'
          : isOverdue
          ? 'bg-semantic-error/10 hover:bg-semantic-error/10'
          : 'hover:bg-surface-secondary/50',
      )}
    >
      <td className="px-3 py-3 w-8">
        <input
          type="checkbox"
          aria-label={t('punch.select_row', { defaultValue: 'Select row' })}
          checked={selected}
          onChange={() => onToggleSelect(item.id)}
          className="h-4 w-4 rounded border-border accent-oe-blue cursor-pointer"
        />
      </td>
      <td className="px-4 py-3">
        <div className="flex items-center gap-2">
          {isOverdue && (
            <AlertTriangle size={14} className="text-semantic-error shrink-0" />
          )}
          <button
            type="button"
            onClick={() => onOpen(item)}
            title={t('punch.open_detail', { defaultValue: 'Open item details' })}
            className="max-w-[250px] truncate rounded text-left text-sm font-medium text-content-primary hover:text-oe-blue hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
          >
            {item.title}
          </button>
          <SavedOnDeviceBadge flag={(item as { _offline?: 'new' | 'edited' })._offline} />
        </div>
        {(item.area || item.asset_label) && (
          <div className="mt-0.5 flex max-w-[250px] items-center gap-1 truncate text-xs text-content-tertiary">
            <MapPin size={12} className="shrink-0" />
            <span className="truncate">{[item.area, item.asset_label].filter(Boolean).join(' · ')}</span>
          </div>
        )}
        {/* The pin's normalised sheet coordinates used to print here as raw
            floats. They are how the pin is stored, not something a foreman
            standing at the defect can act on, and the button below already
            offers the one useful thing: open the drawing at that pin. */}
        {/* Reopen the pinned drawing in the markups viewer (CONN-57). */}
        {drawingLink && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              navigate(drawingLink);
            }}
            className="mt-0.5 inline-flex items-center gap-1 rounded-md text-xs text-oe-blue hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
            title={t('punch.open_drawing_hint', {
              defaultValue: 'Open the drawing this item is pinned to',
            })}
          >
            <MapPin size={12} className="shrink-0" />
            {t('punch.open_drawing', { defaultValue: 'Open drawing' })}
          </button>
        )}
        <PunchSourceBadge item={item} className="mt-0.5 inline-block" />
      </td>
      <td className="px-4 py-3">
        <Badge variant={PRIORITY_BADGE_VARIANT[item.priority]} size="sm" className={PRIORITY_BADGE_CLS[item.priority]}>
          {t(`punch.priority_${item.priority}`, {
            defaultValue: item.priority.charAt(0).toUpperCase() + item.priority.slice(1),
          })}
        </Badge>
      </td>
      <td className="px-4 py-3">
        <Badge variant={STATUS_BADGE_VARIANT[item.status]} size="sm">
          {t(`punch.status_${item.status}`, {
            defaultValue: item.status
              .split('_')
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(' '),
          })}
        </Badge>
      </td>
      <td className="px-4 py-3 text-sm text-content-secondary">
        {item.category
          ? t(`punch.category_${item.category}`, {
              defaultValue: item.category
                .split('_')
                .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
                .join(' '),
            })
          : '-'}
      </td>
      <td className="px-4 py-3">
        <div className="flex items-center gap-2">
          <AssigneeLabel raw={item.assigned_to} name={item.assigned_to_name} variant="row" />
        </div>
      </td>
      <td className="px-4 py-3">
        <span
          className={clsx(
            'text-sm tabular-nums',
            isOverdue ? 'text-semantic-error font-medium' : 'text-content-secondary',
          )}
        >
          {formattedDueDate}
        </span>
        {isOverdue && (
          <div className="flex items-center gap-1 text-2xs text-semantic-error mt-0.5">
            <Clock size={10} />
            {t('punch.overdue', { defaultValue: 'Overdue' })}
          </div>
        )}
      </td>
      <td className="px-4 py-3 text-sm text-content-secondary tabular-nums">
        {(item.photos || []).length > 0 ? (
          <div className="flex items-center gap-1">
            <Camera size={14} className="text-content-tertiary" />
            {(item.photos || []).length}
          </div>
        ) : (
          '-'
        )}
      </td>
      <td className="px-4 py-3 text-right text-sm text-content-secondary tabular-nums whitespace-nowrap">
        {reworkCost ?? '-'}
      </td>
      <td className="px-4 py-3 text-right">
        <div className="flex items-center justify-end gap-1 flex-nowrap">
          {transitions.map((tr) => {
            const Icon = tr.icon;
            return (
              <button
                key={tr.next}
                onClick={() => onTransition(item.id, tr.next)}
                aria-label={t(tr.labelKey, { defaultValue: tr.defaultLabel })}
                title={t(tr.labelKey, { defaultValue: tr.defaultLabel })}
                className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-xs text-content-secondary hover:text-content-primary hover:bg-surface-secondary transition-colors"
              >
                <Icon size={12} className="shrink-0" />
                <span className="hidden xl:inline">
                  {t(tr.labelKey, { defaultValue: tr.defaultLabel })}
                </span>
              </button>
            );
          })}
          <button
            onClick={() => onDelete(item.id)}
            className="inline-flex items-center rounded-md p-1 text-content-quaternary hover:text-semantic-error hover:bg-semantic-error-bg transition-colors"
            aria-label={t('common.delete', { defaultValue: 'Delete' })}
            title={t('common.delete', { defaultValue: 'Delete' })}
          >
            <Trash2 size={14} />
          </button>
        </div>
      </td>
    </tr>
  );
});
