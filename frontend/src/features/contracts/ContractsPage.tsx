// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useMemo, useEffect, Fragment } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import type { QueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  FileSignature,
  FileCheck2,
  Receipt,
  Archive,
  Plus,
  Search,
  X,
  Loader2,
  PenLine,
  PauseCircle,
  PlayCircle,
  XCircle,
  CheckCircle2,
  Send,
  Banknote,
  Users,
  GitBranch,
  Copy,
  BookOpen,
  Network,
  ArrowRight,
  Trash2,
  Gavel,
  Table2,
} from 'lucide-react';
import { STATUS_ICON } from '@/shared/ui/icons/conceptIcons';
import {
  Button,
  Card,
  Badge,
  CollapsibleSection,
  ConfirmDialog,
  EmptyState,
  Breadcrumb,
  RecoveryCard,
  SkeletonTable,
  DismissibleInfo,
  IntroRichText,
  ModuleGuideButton,
  KpiBand,
} from '@/shared/ui';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import {
  WideModal,
  WideModalSection,
  WideModalField,
} from '@/shared/ui/WideModal';
import { SideDrawer } from '@/shared/ui/SideDrawer';
import { ContractSplitButton } from './ContractSplitButton';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { MultiCurrencyTotal } from '@/shared/ui/MultiCurrencyTotal';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { PageHeader } from '@/shared/ui/PageHeader';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import {
  ContractTemplatesPanel,
  TEMPLATE_CATALOGUE_KEY,
} from './ContractTemplatesPanel';
import { ContractStatusPipeline } from './ContractStatusPipeline';
import { SovLineLinkEditor, SovLineLinkSummary } from './SovLineLink';
import { AccountChooser, overrideReason } from '@/features/costmodel/AccountChooser';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { ContractCodeRename } from './ContractCodeRename';
import { ContractExpiryBadge } from './ContractExpiryBadge';
import { ComplianceGate } from './ComplianceGate';
import { ContractPartiesPanel } from './ContractPartiesPanel';
import { ContractSecuritiesPanel } from './ContractSecuritiesPanel';
import { ContractSealCard } from '@/features/estimate-archive/SealedEstimateEntry';
import {
  RetentionReleasePanel,
  retentionEventLabel,
} from './RetentionReleasePanel';
import { ContractAnalyticsPanels } from './ContractAnalyticsPanels';
import { ContractCompletionPanel } from './ContractCompletionPanel';
import { PaymentPlanPanel } from './PaymentPlanPanel';
import { SovReconcilePanel } from './SovReconcilePanel';
import { SovBreakdownPanel } from './SovBreakdownPanel';
import { contractsGuide } from './contractsGuide';
import { bidPackageDeepLink, boqDeepLink, contractSource, tenderPackageDeepLink } from '@/shared/lib/awardChainLinks';
import { useToastStore } from '@/stores/useToastStore';
import { useLayoutCustomizer } from '@/features/doc-templates';
import { RecordPdfButton } from '@/shared/ui/RegisterExport';
import { useActiveProjectId } from '@/shared/hooks/useActiveProjectId';
import { useAuthStore } from '@/stores/useAuthStore';
import { getErrorMessage } from '@/shared/lib/api';
import { projectsApi } from '@/features/projects/api';
import { listSubcontractors } from '@/features/subcontractors/api';
import { fetchContacts } from '@/features/contacts/api';
import { getRetentionLedger } from '@/features/finance/api';
import {
  listContracts,
  listProgressClaims,
  listContractLines,
  createContract,
  createContractLine,
  updateContractLine,
  deleteContractLine,
  sovLineRefusal,
  createProgressClaim,
  suspendContract,
  resumeContract,
  terminateContract,
  closeContract,
  cloneContract,
  deleteContract,
  downloadContractPdf,
  contractDeleteRefusal,
  listClauseTemplates,
  submitClaim,
  approveClaim,
  rejectClaim,
  markClaimPaid,
  getContractDashboard,
  type ContractItem,
  type ContractLine,
  type ContractLineUpdatePayload,
  type ProgressClaimItem,
  type ContractType,
  type ContractStatus,
  type ClaimStatus,
  type CounterpartyType,
  type ContractDashboard,
  type ContractCountryDefaults,
  type ContractCreatePayload,
  type CountryDefaultField,
  type ValuationInterval,
} from './api';
import { ContractPaymentTermsCard } from './ContractPaymentTermsEditor';
import { HakedisTermsCard } from './hakedis';
import { invalidateClaimAfterLineWrite } from './claimQueries';
import { useCertifyClaim } from './useCertifyClaim';
import {
  DefaultHint,
  RELEASE_SPLIT_PRESETS,
  VALUATION_INTERVALS,
  countryName,
  releaseSplitText,
  splitPresetId,
  useContractCountryDefaults,
  valuationIntervalLabel,
} from './ContractPaymentTerms';
import { InsightsPanel, InsightsToggleButton, useModuleInsights } from '@/features/insights';
import { buildContractsInsights } from './contractsInsights';
import { DEFAULT_CONTRACTS_TAB, isContractsTab, type ContractsTab } from './contractsTabs';
import { ClaimPeriod } from './ClaimPeriod';
import { fmtList, fmtPercent } from '@/shared/lib/formatters';
import { matchesSearch } from '@/shared/lib/highlightMatch';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { todayLocalISO } from '@/shared/lib/dates';
import { RunAgentButton } from '@/features/ai-agents/components/RunAgentButton';

// English fallbacks for the computed `contracts.type_*` keys. The default used to be
// the raw value, so until the key lands in a locale the screen shows the bare
// enum token to every reader, English included. Unknown values still fall
// through to the previous default.
const CONTRACTS_TYPE_LABELS: Record<string, string> = {
  lump_sum: 'Lump sum', gmp: 'GMP', cost_plus: 'Cost plus', tm: 'T&M', unit_price: 'Unit price',
  design_build: 'Design and build', combination: 'Combination', remeasurement: 'Remeasurement',
  framework: 'Framework agreement', call_off: 'Call-off order'
};


type Tab = ContractsTab;

const CONTRACT_TYPE_COLORS: Record<
  ContractType,
  { bg: string; ring: string; text: string }
> = {
  lump_sum: { bg: 'bg-blue-50 dark:bg-blue-950/40', ring: 'ring-blue-200 dark:ring-blue-800', text: 'text-blue-700 dark:text-blue-300' },
  gmp: { bg: 'bg-violet-50 dark:bg-violet-950/40', ring: 'ring-violet-200 dark:ring-violet-800', text: 'text-violet-700 dark:text-violet-300' },
  cost_plus: { bg: 'bg-semantic-warning-bg', ring: 'ring-semantic-warning/30', text: 'text-semantic-warning' },
  tm: { bg: 'bg-semantic-success-bg', ring: 'ring-semantic-success/30', text: 'text-semantic-success' },
  unit_price: { bg: 'bg-semantic-info-bg', ring: 'ring-semantic-info/30', text: 'text-semantic-info' },
  design_build: { bg: 'bg-fuchsia-50 dark:bg-fuchsia-950/40', ring: 'ring-fuchsia-200 dark:ring-fuchsia-800', text: 'text-fuchsia-700 dark:text-fuchsia-300' },
  combination: { bg: 'bg-surface-secondary', ring: 'ring-slate-200 dark:ring-slate-700', text: 'text-content-secondary' },
  remeasurement: { bg: 'bg-teal-50 dark:bg-teal-950/40', ring: 'ring-teal-200 dark:ring-teal-800', text: 'text-teal-700 dark:text-teal-300' },
  framework: { bg: 'bg-semantic-info-bg', ring: 'ring-semantic-info/30', text: 'text-semantic-info' },
  call_off: { bg: 'bg-surface-secondary', ring: 'ring-slate-200 dark:ring-slate-700', text: 'text-content-secondary' },
};

/** Neutral fallback so an unknown/missing contract type never crashes the chip. */
const CONTRACT_TYPE_FALLBACK = {
  bg: 'bg-surface-secondary',
  ring: 'ring-slate-200 dark:ring-slate-700',
  text: 'text-content-secondary',
};

const CONTRACT_STATUS_VARIANT: Record<
  ContractStatus,
  'neutral' | 'blue' | 'success' | 'warning' | 'error'
> = {
  draft: 'neutral',
  active: 'success',
  suspended: 'warning',
  completed: 'blue',
  terminated: 'error',
};

const CLAIM_STATUS_VARIANT: Record<
  ClaimStatus,
  'neutral' | 'blue' | 'success' | 'warning' | 'error'
> = {
  draft: 'neutral',
  submitted: 'blue',
  approved: 'success',
  certified: 'success',
  paid: 'success',
  rejected: 'error',
};

const CONTRACT_TYPES: ContractType[] = [
  'lump_sum',
  'gmp',
  'cost_plus',
  'tm',
  'unit_price',
  'design_build',
  'combination',
  'remeasurement',
];

// Framework agreements and their call-off orders are created in their own module; the
// register can still filter by them.
const CONTRACT_FILTER_TYPES: ContractType[] = [...CONTRACT_TYPES, 'framework', 'call_off'];

const CONTRACT_STATUSES: ContractStatus[] = [
  'draft',
  'active',
  'suspended',
  'completed',
  'terminated',
];

const CLAIM_STATUSES: ClaimStatus[] = [
  'draft',
  'submitted',
  'approved',
  'certified',
  'paid',
  'rejected',
];

/** Lifecycle statuses relevant to the Final Accounts tab (closed contracts). */
const FINAL_ACCOUNT_CONTRACT_STATUSES: ContractStatus[] = ['completed', 'terminated'];

/** Human-readable English fallbacks for raw enum tokens. */
const CONTRACT_STATUS_LABELS: Record<ContractStatus, string> = {
  draft: 'Draft',
  active: 'Active',
  suspended: 'Suspended',
  completed: 'Completed',
  terminated: 'Terminated',
};

const CLAIM_STATUS_LABELS: Record<ClaimStatus, string> = {
  draft: 'Draft',
  submitted: 'Submitted',
  approved: 'Approved',
  certified: 'Certified',
  paid: 'Paid',
  rejected: 'Rejected',
};

/**
 * Translate a contract status via the established `module.status_*` i18n
 * convention used across sibling modules (finance / changeorders / tendering).
 * Falls back to a humanised English label so non-English locales never see a
 * raw snake_case enum token.
 */
function contractStatusLabel(t: TFunction, status: ContractStatus): string {
  return t(`contracts.status_${status}`, {
    defaultValue: CONTRACT_STATUS_LABELS[status] ?? status,
  });
}

function claimStatusLabel(t: TFunction, status: ClaimStatus): string {
  return t(`contracts.claim_status_${status}`, {
    defaultValue: CLAIM_STATUS_LABELS[status] ?? status,
  });
}

/** Human label for a retention ledger direction (payable / receivable). */
function retentionDirectionLabel(t: TFunction, direction: string): string {
  if (direction === 'payable') {
    return t('contracts.retention_payable', { defaultValue: 'Payable' });
  }
  if (direction === 'receivable') {
    return t('contracts.retention_receivable', { defaultValue: 'Receivable' });
  }
  return direction;
}

const inputCls =
  'w-full';

function toNum(v: number | string | null | undefined): number {
  if (v === null || v === undefined) return 0;
  const n = typeof v === 'string' ? Number(v) : v;
  return Number.isFinite(n) ? n : 0;
}

/** The claims register of one contract: one key and one read for the list and for the new-claim dialog. */
function claimsListQuery(contractId: string) {
  return {
    queryKey: ['contracts', 'claims', contractId],
    queryFn: () => listProgressClaims({ contract_id: contractId, limit: 200 }),
  };
}

function ContractTypeChip({ type }: { type: ContractType }) {
  const { t } = useTranslation();
  const c = CONTRACT_TYPE_COLORS[type] ?? CONTRACT_TYPE_FALLBACK;
  const safeType = type || 'unknown';
  const label = t(`contracts.type_${safeType}`, {
    defaultValue: CONTRACTS_TYPE_LABELS[safeType] ?? (safeType === 'tm' ? 'T&M' : safeType.replace(/_/g, ' ')),
  });
  return (
    <span
      className={clsx(
        'inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset',
        c.bg,
        c.ring,
        c.text,
      )}
    >
      {label}
    </span>
  );
}

/**
 * Resolve a contract counterparty (a bare UUID on the wire that may point at a
 * subcontractor OR a contact, see contracts/models.py) to its firm name and a
 * deep link. Subcontractor counterparties open the Subcontractors register with
 * the row highlighted; client counterparties open the matching Contacts record.
 * Falls back to a plain type word when there is no id or no resolved name, so a
 * legacy contract with an unresolvable counterparty never shows a dead UUID.
 */
function CounterpartyLink({
  type,
  id,
}: {
  type: CounterpartyType;
  id: string | null;
}) {
  const { t } = useTranslation();

  const subsQ = useQuery({
    queryKey: ['contracts', 'counterparty-subs'],
    // 200 is the route ceiling. This asked for 500, which FastAPI rejects with
    // a 422 rather than trimming, so the counterparty name resolved to nothing
    // on every contract whose counterparty is a subcontractor.
    queryFn: () => listSubcontractors({ limit: 200 }),
    enabled: type === 'subcontractor' && !!id,
    staleTime: 5 * 60_000,
  });
  const contactsQ = useQuery({
    queryKey: ['contracts', 'counterparty-contacts'],
    queryFn: () => fetchContacts({ limit: 500 }),
    enabled: type === 'client' && !!id,
    staleTime: 5 * 60_000,
  });

  const typeWord =
    type === 'subcontractor'
      ? t('contracts.cp_subcontractor', { defaultValue: 'Subcontractor' })
      : t('contracts.cp_client', { defaultValue: 'Client' });

  if (!id) {
    return <span className="capitalize">{typeWord}</span>;
  }

  if (type === 'subcontractor') {
    const match = (subsQ.data?.items ?? []).find((s) => s.id === id);
    if (!match) {
      return <span className="capitalize">{typeWord}</span>;
    }
    return (
      <Link
        to={`/subcontractors?highlight=${id}`}
        className="text-oe-blue hover:underline"
      >
        {match.legal_name}
      </Link>
    );
  }

  // Known limit, deliberately left as it stands: this component renders once
  // per contract row, so one shared 500-row page is one request where a
  // per-id lookup would be one per distinct counterparty on screen. Past 500
  // contacts a client counterparty falls out of the page and the cell quietly
  // degrades to the type word instead of the firm name. The honest fix is a
  // by-ids batch route, which is backend scope, not a notice here - a link
  // cell has nowhere to say "showing 500 of 3500" that would mean anything.
  const contact = (contactsQ.data?.items ?? []).find((c) => c.id === id);
  const contactName =
    contact?.company_name ||
    contact?.legal_name ||
    [contact?.first_name, contact?.last_name].filter(Boolean).join(' ') ||
    null;
  if (!contactName) {
    return <span className="capitalize">{typeWord}</span>;
  }
  return (
    <Link to={`/contacts?contactId=${id}`} className="text-oe-blue hover:underline">
      {contactName}
    </Link>
  );
}

/* ─── How it works + connects ─── */

/** Compact inline link to a sibling module (keeps the flow copy readable). */
function ModLink({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link to={to} className="font-medium text-oe-blue-text hover:underline">
      {children}
    </Link>
  );
}

/**
 * One-glance map of the contract lifecycle and how it connects: a won CRM deal
 * or an awarded bid becomes a contract with a counterparty from Subcontractors,
 * variations adjust the sum mid-flight, and certified claims reconcile against
 * committed cost. Every connected module is a link.
 */
function HowContractsWork() {
  const { t } = useTranslation();

  const steps: { icon: React.ReactNode; title: string; desc: string }[] = [
    {
      icon: <FileSignature size={14} className="text-oe-blue" />,
      title: t('contracts.flow_1_title', { defaultValue: 'Set up' }),
      desc: t('contracts.flow_1_desc', {
        defaultValue: 'Create a type-aware contract with its schedule of values and retention.',
      }),
    },
    {
      icon: <PenLine size={14} className="text-oe-blue" />,
      title: t('contracts.flow_2_title', { defaultValue: 'Sign' }),
      desc: t('contracts.flow_2_desc', {
        defaultValue: 'Clear the compliance gate, then sign to make it active.',
      }),
    },
    {
      icon: <Receipt size={14} className="text-oe-blue" />,
      title: t('contracts.flow_3_title', { defaultValue: 'Bill' }),
      desc: t('contracts.flow_3_desc', {
        defaultValue: 'Raise progress claims against the schedule to bill completed work.',
      }),
    },
    {
      icon: <GitBranch size={14} className="text-oe-blue" />,
      title: t('contracts.flow_4_title', { defaultValue: 'Adjust' }),
      desc: t('contracts.flow_4_desc', {
        defaultValue: 'Variations change the contract sum as the scope moves.',
      }),
    },
    {
      icon: <FileCheck2 size={14} className="text-oe-blue" />,
      title: t('contracts.flow_5_title', { defaultValue: 'Settle' }),
      desc: t('contracts.flow_5_desc', {
        defaultValue: 'Close out in the final account when the work is done.',
      }),
    },
  ];

  return (
    <CollapsibleSection
      storageKey="contracts.how"
      icon={<Network size={16} className="text-oe-blue" />}
      title={t('contracts.flow_title', { defaultValue: 'How contracts fit together' })}
    >
      <p className="text-xs text-content-tertiary">
        {t('contracts.flow_intro', {
          defaultValue:
            'A won deal or an awarded bid becomes a contract with a counterparty, billed through progress claims and settled in a final account. Variations keep the sum honest, and certified amounts reconcile against committed cost.',
        })}
      </p>

      <ol className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 2xl:flex 2xl:flex-row 2xl:items-stretch">
        {steps.map((s, i) => (
          <Fragment key={s.title}>
            <li className="flex-1 rounded-lg border border-border-light bg-surface-secondary/40 p-3">
              <div className="flex items-center gap-2">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-oe-blue-subtle text-2xs font-semibold text-oe-blue-text">
                  {i + 1}
                </span>
                <span className="flex items-center gap-1 text-xs font-semibold text-content-primary">
                  {s.icon}
                  {s.title}
                </span>
              </div>
              <p className="mt-1.5 text-2xs leading-relaxed text-content-tertiary">{s.desc}</p>
            </li>
            {i < steps.length - 1 && (
              <li
                aria-hidden="true"
                className="hidden shrink-0 items-center self-center text-content-quaternary 2xl:flex"
              >
                <ArrowRight size={16} />
              </li>
            )}
          </Fragment>
        ))}
      </ol>

      <div className="mt-3 flex flex-col gap-1.5 border-t border-border-light pt-3 text-2xs text-content-tertiary sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-5 sm:gap-y-1">
        <span>
          <span className="font-medium text-content-secondary">
            {t('contracts.flow_pulls', { defaultValue: 'Pulls from:' })}
          </span>{' '}
          <ModLink to="/crm">{t('contracts.mod_crm', { defaultValue: 'CRM' })}</ModLink> ·{' '}
          <ModLink to="/subcontractors">
            {t('contracts.mod_subs', { defaultValue: 'Subcontractors' })}
          </ModLink>
        </span>
        <span>
          <span className="font-medium text-content-secondary">
            {t('contracts.flow_feeds', { defaultValue: 'Feeds:' })}
          </span>{' '}
          <ModLink to="/variations">
            {t('contracts.mod_variations', { defaultValue: 'Variations' })}
          </ModLink>{' '}
          ·{' '}
          <ModLink to="/reconciliation">
            {t('contracts.mod_reconciliation', { defaultValue: 'Reconciliation' })}
          </ModLink>
        </span>
      </div>
    </CollapsibleSection>
  );
}

/* ─── Page ─── */

export function ContractsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  // The active tab lives in ?tab= so a menu row, a guide step or a case can
  // open the register straight on Progress Claims (/contracts?tab=claims) and
  // a reload keeps it. The URL is the only source: a link followed while the
  // page is open switches the tab too. An unknown value falls back to the
  // Contracts tab. Switches replace the entry rather than push, so tabbing
  // around does not bury the page the user came from under history.
  const rawTab = searchParams.get('tab');
  const tab: Tab = isContractsTab(rawTab) ? rawTab : DEFAULT_CONTRACTS_TAB;
  const setTab = (next: Tab) =>
    setSearchParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        params.set('tab', next);
        return params;
      },
      { replace: true },
    );
  const activeProjectId = useActiveProjectId();

  // CONN-43 consumer: a subcontractor's "Subcontract agreement" pill deep-links
  // here with ?counterparty=<id> so the register opens scoped to that firm's
  // contracts. The filter is cleared via the dismiss chip below (replace, so
  // back-navigation does not re-apply it).
  const counterpartyFilter = searchParams.get('counterparty');
  const clearCounterpartyFilter = () =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('counterparty');
        return next;
      },
      { replace: true },
    );
  const [projectId, setProjectId] = useState<string>('');
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<ContractType | ''>('');
  // Which side of the business the register shows. Client contracts are income
  // and subcontracts are cost, so they are never listed or summed as one.
  const [sideFilter, setSideFilter] = useState<CounterpartyType | ''>('');
  const [deleteTarget, setDeleteTarget] = useState<ContractItem | null>(null);
  const pageQc = useQueryClient();
  const pageToast = useToastStore((s) => s.addToast);
  const deleteRowMut = useMutation({
    mutationFn: (id: string) => deleteContract(id),
    onSuccess: () => {
      setDeleteTarget(null);
      pageQc.invalidateQueries({ queryKey: ['contracts', 'list'] });
      pageToast({
        type: 'success',
        title: t('contracts.deleted_ok', { defaultValue: 'Draft contract deleted' }),
      });
    },
    onError: (err) => {
      setDeleteTarget(null);
      pageToast({ type: 'error', title: contractDeleteRefusalText(t, err) ?? getErrorMessage(err) });
    },
  });
  const [statusFilter, setStatusFilter] = useState<string>('');
  // A tab click clears the filters itself (below). A tab reached through the
  // URL, a menu row clicked while this page is open, has to clear them too:
  // the status values differ per tab, so a contract status carried over to
  // the claims list would hide every claim.
  useEffect(() => {
    setSearch('');
    setStatusFilter('');
  }, [tab]);
  // Deep-link consumer (Issue #435): a variation order's "Contract" pill and
  // a change order's "Applies to contract" pill land here as
  // /contracts?highlight=<id>, so the register opens on that contract's
  // drawer instead of on a list the reader then searches by hand. Read once,
  // on mount, the way ?counterparty= is above: a starting point, not a lock.
  // Closing the drawer drops the param so a later remount does not re-open
  // the contract the user just closed.
  const [selectedContractId, setSelectedContractId] = useState<string | null>(
    searchParams.get('highlight'),
  );
  const closeDetail = () => {
    setSelectedContractId(null);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('highlight');
        return next;
      },
      { replace: true },
    );
  };
  const [createOpen, setCreateOpen] = useState(false);
  const [newClaimOpen, setNewClaimOpen] = useState(false);

  const projectsQ = useQuery({
    queryKey: ['contracts', 'projects'],
    queryFn: () => projectsApi.list(),
  });

  // Project selection lives in the global top bar (useProjectContextStore).
  // Follow the active project when it changes; otherwise fall back to the
  // first project the user can see so the page is never blank for a
  // single-project tenant. No in-page project picker is rendered.
  useEffect(() => {
    const seed = activeProjectId || projectsQ.data?.[0]?.id;
    if (seed && seed !== projectId) setProjectId(seed);
  }, [activeProjectId, projectsQ.data, projectId]);

  const contractsQ = useQuery({
    queryKey: ['contracts', 'list', projectId],
    queryFn: () => listContracts({ project_id: projectId, limit: 200 }),
    enabled: !!projectId,
    refetchOnWindowFocus: true,
  });

  /* `.items` is the page and `.total` is how many rows matched. The
     register is asked for 200 at a time, so those two part company on
     any project past that, and everything below counts the page. */
  const contracts = contractsQ.data?.items ?? [];
  const selectedProject = useMemo(
    () => (projectsQ.data ?? []).find((p) => p.id === projectId),
    [projectsQ.data, projectId],
  );

  // Module Insights - reads the loaded contract register (charts, KPIs). Kept
  // among the top hooks, above every conditional render, so hook order is
  // stable no matter which tab or drawer is open.
  const insights = useModuleInsights('contracts');
  const { datasets: insightDatasets, builtins: insightBuiltins } = useMemo(
    () =>
      buildContractsInsights(
        contracts,
        selectedProject?.currency || contracts[0]?.currency || '',
        t,
      ),
    [contracts, selectedProject, t],
  );

  const [claimsContractId, setClaimsContractId] = useState<string>('');
  const effectiveClaimsContract = claimsContractId || contracts[0]?.id || '';

  const claimsQ = useQuery({
    ...claimsListQuery(effectiveClaimsContract),
    enabled: tab !== 'contracts' && !!effectiveClaimsContract,
  });

  const filteredContracts = useMemo(() => {
    return contracts.filter((c) => {
      if (counterpartyFilter && c.counterparty_id !== counterpartyFilter) {
        return false;
      }
      if (typeFilter && c.contract_type !== typeFilter) return false;
      if (sideFilter && c.counterparty_type !== sideFilter) return false;
      if (statusFilter && c.status !== statusFilter) return false;
      return matchesSearch(search, c.code, c.title);
    });
  }, [contracts, search, typeFilter, sideFilter, statusFilter, counterpartyFilter]);

  const filteredClaims = useMemo(() => {
    const items = claimsQ.data?.items ?? [];
    return items.filter((c) => {
      if (statusFilter && c.status !== statusFilter) return false;
      return matchesSearch(search, c.claim_number);
    });
  }, [claimsQ.data, search, statusFilter]);

  // Final accounts are opened for closed contracts (completed / terminated).
  // The status filter and search box both narrow this list so the dropdown is
  // a live control rather than dead UI.
  const finalAccountContracts = useMemo(() => {
    return contracts.filter((c) => {
      if (c.status !== 'completed' && c.status !== 'terminated') return false;
      if (statusFilter && c.status !== statusFilter) return false;
      return matchesSearch(search, c.code, c.title);
    });
  }, [contracts, search, statusFilter]);

  const isLoading =
    (tab === 'contracts' && contractsQ.isLoading) ||
    (tab !== 'contracts' && (contractsQ.isLoading || claimsQ.isLoading));

  // A failed query must NOT look like an empty success — surface it with a
  // retry, matching the established sibling error-state pattern.
  const loadError =
    tab === 'claims'
      ? contractsQ.error ?? claimsQ.error
      : contractsQ.error;
  const isError =
    tab === 'claims'
      ? contractsQ.isError || claimsQ.isError
      : contractsQ.isError;
  const retryLoad = () => {
    void contractsQ.refetch();
    if (tab === 'claims') void claimsQ.refetch();
  };

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          ...(selectedProject
            ? [{ label: selectedProject.name, to: `/projects/${selectedProject.id}` }]
            : []),
          { label: t('nav.contracts', { defaultValue: 'Contracts' }) },
        ]}
      />

      <PageHeader
        srTitle={t('nav.contracts', { defaultValue: 'Contracts' })}
        subtitle={t('contracts.subtitle', {
          defaultValue:
            'Type-aware contracts with schedule of values, retention, claims and final accounts.',
        })}
        actions={
          <>
            <InsightsToggleButton open={insights.open} onClick={insights.toggle} />
            <RunAgentButton agent="clause_reviewer" />
            <ModuleGuideButton content={contractsGuide} />
            <Button
              variant="primary"
              icon={<Plus size={14} />}
              onClick={() => {
                if (tab === 'claims') setNewClaimOpen(true);
                else setCreateOpen(true);
              }}
              disabled={!projectId}
            >
              {tab === 'claims'
                ? t('contracts.new_claim', { defaultValue: 'New Claim' })
                : t('contracts.new_contract', { defaultValue: 'New Contract' })}
            </Button>
          </>
        }
      />

      <InsightsPanel
        open={insights.open}
        title={t('contracts.insights.title', { defaultValue: 'Contract insights' })}
        datasets={insightDatasets}
        builtins={insightBuiltins}
        custom={insights.custom}
        onAdd={insights.addCustom}
        onUpdate={insights.updateCustom}
        onRemove={insights.removeCustom}
        onCollapse={() => insights.setOpen(false)}
      />

      <DismissibleInfo
        storageKey="contracts"
        title={t('contracts.intro_title', {
          defaultValue: 'Keep the contract sum honest end to end',
        })}
        more={
          t('contracts.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('contracts.intro_more')} />
            : undefined
        }
        links={[
          {
            label: t('nav.variations', { defaultValue: 'Variations' }),
            onClick: () => navigate('/variations'),
          },
          {
            label: t('nav.bid_management', { defaultValue: 'Bid Management' }),
            onClick: () => navigate('/bid-management'),
          },
          {
            label: t('nav.finance', { defaultValue: 'Finance' }),
            onClick: () => navigate('/finance'),
          },
        ]}
      >
        {t('contracts.intro_body', {
          defaultValue:
            'Set up each commercial agreement with its type-aware schedule of values, retention and lifecycle, then bill the work through progress claims and settle in the final account. Variations adjust the contract sum mid-flight and approved claims push their net due into Finance, so what you signed and what is billed never drift apart.',
        })}
      </DismissibleInfo>

      <HowContractsWork />

      {tab === 'contracts' && projectId && contracts.length > 0 && (
        <KpiBand
          columns={5}
          items={[
            {
              key: 'all',
              label: t('contracts.tab_contracts', { defaultValue: 'Contracts' }),
              value: contracts.length,
            },
            {
              key: 'active',
              label: contractStatusLabel(t, 'active'),
              value: contracts.filter((c) => c.status === 'active').length,
              tone: 'success',
            },
            {
              key: 'draft',
              label: contractStatusLabel(t, 'draft'),
              value: contracts.filter((c) => c.status === 'draft').length,
            },
            {
              key: 'value_client',
              label: t('contracts.side_client', { defaultValue: 'Client contracts' }),
              value: (
                <MultiCurrencyTotal
                  items={contracts
                    .filter((c) => c.counterparty_type === 'client')
                    .map((c) => ({ amount: c.total_value, currency: c.currency }))}
                  variant="inline"
                />
              ),
            },
            {
              key: 'value_sub',
              label: t('contracts.side_subcontract', { defaultValue: 'Subcontracts' }),
              value: (
                <MultiCurrencyTotal
                  items={contracts
                    .filter((c) => c.counterparty_type !== 'client')
                    .map((c) => ({ amount: c.total_value, currency: c.currency }))}
                  variant="inline"
                />
              ),
            },
          ]}
        />
      )}

      {/* Tabs */}
      <div className="border-b border-border-light">
        <nav className="flex gap-1 -mb-px overflow-x-auto whitespace-nowrap">
          {(
            [
              {
                id: 'contracts',
                label: t('contracts.tab_contracts', { defaultValue: 'Contracts' }),
                icon: FileSignature,
              },
              {
                id: 'claims',
                label: t('contracts.tab_claims', { defaultValue: 'Progress Claims' }),
                icon: Receipt,
              },
              {
                id: 'final_accounts',
                label: t('contracts.tab_final_accounts', { defaultValue: 'Final Accounts' }),
                icon: FileCheck2,
              },
              {
                id: 'templates',
                label: t('contracts.tab_templates', { defaultValue: 'Clause Templates' }),
                icon: BookOpen,
              },
            ] as { id: Tab; label: string; icon: React.ElementType }[]
          ).map((it) => {
            const Icon = it.icon;
            return (
              <button
                key={it.id}
                type="button"
                onClick={() => {
                  setTab(it.id);
                  setSearch('');
                  setStatusFilter('');
                }}
                className={clsx(
                  'flex items-center gap-2 px-4 py-2.5 text-sm font-medium border-b-2 transition-colors',
                  tab === it.id
                    ? 'border-oe-blue text-oe-blue'
                    : 'border-transparent text-content-secondary hover:text-content-primary',
                )}
              >
                <Icon size={14} />
                {it.label}
              </button>
            );
          })}
        </nav>
      </div>

      <ConfirmDialog
        open={deleteTarget !== null}
        onConfirm={() => deleteTarget && deleteRowMut.mutate(deleteTarget.id)}
        onCancel={() => setDeleteTarget(null)}
        title={t('contracts.delete_title', { defaultValue: 'Delete draft contract' })}
        message={t('contracts.delete_row_message', {
          defaultValue:
            'Delete draft contract {{code}}? This removes the draft and everything held under it, including its lines, variations, progress claims and retention. This action cannot be undone.',
          code: deleteTarget?.code ?? '',
        })}
        confirmLabel={t('contracts.delete', { defaultValue: 'Delete' })}
        cancelLabel={t('common.cancel', { defaultValue: 'Cancel' })}
        variant="danger"
        loading={deleteRowMut.isPending}
      />

      {tab === 'contracts' && projectId && contracts.length > 0 && (
        <div
          role="group"
          aria-label={t('contracts.counterparty', { defaultValue: 'Counterparty' })}
          data-testid="contracts-side-filter"
          className="inline-flex rounded-lg border border-border-light bg-surface-secondary p-0.5 text-sm"
        >
          {(
            [
              { id: '', label: t('common.all', { defaultValue: 'All' }), count: contracts.length },
              {
                id: 'client',
                label: t('contracts.side_client', { defaultValue: 'Client contracts' }),
                count: contracts.filter((c) => c.counterparty_type === 'client').length,
              },
              {
                id: 'subcontractor',
                label: t('contracts.side_subcontract', { defaultValue: 'Subcontracts' }),
                count: contracts.filter((c) => c.counterparty_type !== 'client').length,
              },
            ] as { id: CounterpartyType | ''; label: string; count: number }[]
          ).map((o) => (
            <button
              key={o.id || 'all'}
              type="button"
              aria-pressed={sideFilter === o.id}
              onClick={() => setSideFilter(o.id)}
              className={clsx(
                'rounded-md px-3 py-1.5 font-medium transition-colors',
                sideFilter === o.id
                  ? 'bg-surface-elevated text-content-primary shadow-sm'
                  : 'text-content-secondary hover:text-content-primary',
              )}
            >
              {o.label} <span className="text-content-tertiary">({o.count})</span>
            </button>
          ))}
        </div>
      )}

      {/* Filters — the project is chosen in the global top bar, so the
          previous in-page project select is gone; only entity-level filters
          (search / type / status) remain here. */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[200px] max-w-md">
          <Search
            size={14}
            className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary"
          />
          <input
            type="text"
            placeholder={t('common.search', { defaultValue: 'Search…' })}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className={clsx('oe-input', inputCls, 'pl-8')}
          />
        </div>

        {tab === 'contracts' && (
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as ContractType | '')}
            aria-label={t('a11y.contracts.type_filter', {
              defaultValue: 'Filter contracts by type',
            })}
            className={clsx('oe-select', inputCls, 'max-w-[200px]')}
          >
            <option value="">
              {t('contracts.all_types', { defaultValue: 'All types' })}
            </option>
            {CONTRACT_FILTER_TYPES.map((tp) => (
              <option key={tp} value={tp}>
                {t(`contracts.type_${tp}`, {
                  defaultValue: CONTRACTS_TYPE_LABELS[tp] ?? (tp === 'tm' ? 'T&M' : tp.replace(/_/g, ' ')),
                })}
              </option>
            ))}
          </select>
        )}

        {tab !== 'contracts' && tab !== 'templates' && contracts.length > 0 && (
          <select
            value={effectiveClaimsContract}
            onChange={(e) => setClaimsContractId(e.target.value)}
            aria-label={t('a11y.contracts.claims_contract_filter', {
              defaultValue: 'Filter by claims contract',
            })}
            className={clsx('oe-select', inputCls, 'max-w-[260px]')}
          >
            {contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.title || 'Untitled'}
              </option>
            ))}
          </select>
        )}

        {/* The template library filters itself by the search box alone: its
            rows are catalogue entries, not contracts, so a contract-status
            select over them would offer statuses none of them can hold. */}
        {tab !== 'templates' && (
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label={t('a11y.contracts.status_filter', {
              defaultValue: 'Filter contracts by status',
            })}
            className={clsx('oe-select', inputCls, 'max-w-[180px]')}
          >
            <option value="">
              {t('common.all_statuses', { defaultValue: 'All statuses' })}
            </option>
            {tab === 'contracts' &&
              CONTRACT_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {contractStatusLabel(t, s)}
                </option>
              ))}
            {tab === 'claims' &&
              CLAIM_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {claimStatusLabel(t, s)}
                </option>
              ))}
            {tab === 'final_accounts' &&
              FINAL_ACCOUNT_CONTRACT_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {contractStatusLabel(t, s)}
                </option>
              ))}
          </select>
        )}
      </div>

      {/* CONN-43: active counterparty deep-link filter, dismissible. */}
      {counterpartyFilter && (
        <div className="flex items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-oe-blue-subtle px-2.5 py-1 text-oe-blue-text">
            <Users size={12} />
            {t('contracts.filtered_to_counterparty', {
              defaultValue: 'Showing contracts for one counterparty',
            })}
            <button
              type="button"
              onClick={clearCounterpartyFilter}
              className="ml-0.5 rounded-full p-0.5 hover:bg-oe-blue/10"
              aria-label={t('common.clear', { defaultValue: 'Clear' })}
            >
              <X size={12} />
            </button>
          </span>
        </div>
      )}

      {/* Body */}
      <Card padding="none">
        {/* Templates are tenant-wide paper, not project data, so the library
            sits above the project gate. Requiring a project to look at a
            standard form would be a gate on nothing. */}
        {/* Whichever of the two registers the body is showing says how
            much of itself the reader has. Both are read at a limit, and
            the search and status boxes below narrow the rows in hand
            without reaching the ones the server withheld, so the notice
            is driven by the server page and not by the filtered list. */}
        {tab === 'contracts' && contractsQ.data && (
          <TruncationNotice page={contractsQ.data} className="px-4 pt-3" />
        )}
        {tab === 'claims' && claimsQ.data && (
          <TruncationNotice page={claimsQ.data} className="px-4 pt-3" />
        )}
        {tab === 'templates' ? (
          <ContractTemplatesPanel search={search} />
        ) : !projectId ? (
          <RequiresProject
            emptyHint={t('contracts.no_project_desc', {
              defaultValue: 'Pick a project above to view its contracts.',
            })}
          >{null}</RequiresProject>
        ) : isLoading ? (
          <div className="p-4">
            <SkeletonTable rows={8} columns={6} />
          </div>
        ) : isError ? (
          <RecoveryCard error={loadError} onRetry={retryLoad} />
        ) : tab === 'contracts' ? (
          <ContractTable
            rows={filteredContracts}
            onSelect={setSelectedContractId}
            onDelete={setDeleteTarget}
            emptyAction={() => setCreateOpen(true)}
          />
        ) : tab === 'claims' ? (
          <ClaimsTable
            rows={filteredClaims}
            onCreate={() => setNewClaimOpen(true)}
            hasContract={!!effectiveClaimsContract}
            projectId={projectId}
          />
        ) : (
          <FinalAccountsView
            contracts={finalAccountContracts}
            onSelect={setSelectedContractId}
          />
        )}
      </Card>

      {/* Detail drawer */}
      {selectedContractId && (
        <ContractDetailDrawer
          contractId={selectedContractId}
          contracts={contracts}
          onClose={closeDetail}
        />
      )}

      {/* Create contract modal */}
      {createOpen && (
        <CreateContractModal
          projectId={projectId}
          defaultCurrency={selectedProject?.currency || ''}
          onClose={() => setCreateOpen(false)}
        />
      )}

      {/* New claim modal */}
      {newClaimOpen && (
        <NewClaimModal
          contracts={contracts.filter((c) => c.status === 'active')}
          defaultContractId={effectiveClaimsContract}
          onClose={() => setNewClaimOpen(false)}
          onCreated={(contractId) => setClaimsContractId(contractId)}
        />
      )}
    </div>
  );
}

/* ─── Contract table ─── */

function ContractTable({
  rows,
  onSelect,
  onDelete,
  emptyAction,
}: {
  rows: ContractItem[];
  onSelect: (id: string) => void;
  onDelete: (row: ContractItem) => void;
  emptyAction: () => void;
}) {
  const { t } = useTranslation();
  // Pre-fetch clause templates for the empty-state hint chips. The
  // query is cheap (in-memory dict on the backend) and is shared with
  // the CreateContractModal via React Query's cache.
  const templatesQ = useQuery({
    queryKey: TEMPLATE_CATALOGUE_KEY,
    queryFn: listClauseTemplates,
    staleTime: 60 * 60 * 1000,
  });

  if (rows.length === 0) {
    // Only paper a contract can actually be drawn from. The catalogue now
    // carries the tenant's own templates too, and an unpublished draft is
    // refused at contract creation, so advertising its family here would
    // promise something the next screen takes away. A built-in reports
    // "published", so both halves pass through this one predicate.
    const families = Array.from(
      new Set(
        (templatesQ.data ?? [])
          .filter((tpl) => tpl.status === 'published')
          .map((tpl) => tpl.family.toUpperCase())
          .filter(Boolean),
      ),
    ).slice(0, 5);
    return (
      <div className="relative">
        <EmptyState
          icon={<FileSignature size={20} />}
          title={t('contracts.empty', { defaultValue: 'No contracts yet' })}
          description={t('contracts.empty_desc', {
            defaultValue:
              'Create your first contract, pick the contract type and the engine wires up the right schedule of values, fees and gainshare rules.',
          })}
          action={{
            label: t('contracts.new_contract', { defaultValue: 'New Contract' }),
            onClick: emptyAction,
          }}
        />
        {families.length > 0 && (
          <div
            data-testid="contracts-template-chips"
            className="mx-auto -mt-6 mb-12 flex max-w-md flex-wrap items-center justify-center gap-1.5 text-xs"
          >
            <BookOpen
              size={12}
              className="text-content-tertiary"
              aria-hidden
            />
            <span className="text-content-tertiary">
              {t('contracts.empty_templates_hint', {
                defaultValue: 'Clause templates available:',
              })}
            </span>
            {families.map((fam) => (
              <span
                key={fam}
                className="inline-flex items-center rounded-md bg-surface-secondary px-1.5 py-0.5 font-medium text-content-secondary ring-1 ring-inset ring-border-light"
              >
                {fam}
              </span>
            ))}
          </div>
        )}
      </div>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full">
        <thead>
          <tr>
            <th>
              {t('contracts.code', { defaultValue: 'Code' })}
            </th>
            <th>
              {t('contracts.title_col', { defaultValue: 'Title' })}
            </th>
            <th>
              {t('contracts.type', { defaultValue: 'Type' })}
            </th>
            <th>
              {t('contracts.counterparty', { defaultValue: 'Counterparty' })}
            </th>
            <th>
              {t('contracts.status', { defaultValue: 'Status' })}
            </th>
            <th className="text-right">
              {t('contracts.value', { defaultValue: 'Value' })}
            </th>
            <th className="w-10" />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.id}
              onClick={() => onSelect(r.id)}
              className="cursor-pointer"
            >
              <td className="font-mono text-content-secondary">
                {r.code}
              </td>
              <td
                className="font-medium truncate max-w-[320px]"
                title={r.title || undefined}
              >
                {r.title || '—'}
              </td>
              <td>
                <ContractTypeChip type={r.contract_type} />
              </td>
              {/* The register printed `counterparty_type` here, so the column
                  headed Counterparty answered "Client" or "Subcontractor" - the
                  role, never the firm. CounterpartyLink already resolves the id
                  to a firm name for the detail drawer and degrades to that same
                  type word when it cannot; the list uses it too rather than
                  keeping a second, worse answer. The click guard keeps the deep
                  link from also opening the row drawer underneath it. */}
              <td className="text-content-secondary">
                <span onClick={(e) => e.stopPropagation()}>
                  <CounterpartyLink type={r.counterparty_type} id={r.counterparty_id} />
                </span>
              </td>
              <td>
                <div className="flex items-center gap-2">
                  <Badge variant={CONTRACT_STATUS_VARIANT[r.status]} dot icon={STATUS_ICON[r.status]}>
                    {contractStatusLabel(t, r.status)}
                  </Badge>
                  <ContractStatusPipeline status={r.status} />
                  <ContractExpiryBadge endDate={r.end_date} status={r.status} />
                </div>
              </td>
              <td className="text-right">
                <MoneyDisplay
                  amount={toNum(r.total_value)}
                  currency={r.currency || undefined}
                />
              </td>
              {/* Only a draft can be deleted (the server enforces it too); a
                  signed contract shows the button disabled with the reason, so
                  nobody hunts for a delete that is not there. */}
              <td className="text-right" onClick={(e) => e.stopPropagation()}>
                <button
                  type="button"
                  data-testid={`contract-row-delete-${r.id}`}
                  disabled={r.status !== 'draft'}
                  onClick={() => onDelete(r)}
                  aria-label={t('contracts.delete_row', {
                    defaultValue: 'Delete contract {{code}}',
                    code: r.code,
                  })}
                  title={
                    r.status === 'draft'
                      ? t('contracts.delete', { defaultValue: 'Delete' })
                      : t('contracts.delete_only_draft', {
                          defaultValue:
                            'Only a draft can be deleted. Close or terminate a signed contract instead.',
                        })
                  }
                  className="rounded p-1.5 text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-content-tertiary"
                >
                  <Trash2 size={14} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
        {/* Honest cross-currency rollup — never silently sums mixed
            currencies into a single number (the previous footer would
            have done arithmetic on €+$ values without warning). */}
        <tfoot className="bg-surface-secondary/60">
          {/* One total per side. Client contracts are what the firm will bill,
              subcontracts what it will pay; adding them gave a number that
              meant neither. */}
          {(['client', 'subcontractor'] as const)
            .map((side) => ({
              side,
              list: rows.filter((r) =>
                side === 'client' ? r.counterparty_type === 'client' : r.counterparty_type !== 'client',
              ),
            }))
            .filter((g) => g.list.length > 0)
            .map((g) => (
              <tr key={g.side} data-testid={`contracts-total-${g.side}`}>
                <td colSpan={5} className="text-content-tertiary">
                  {g.side === 'client'
                    ? t('contracts.side_client', { defaultValue: 'Client contracts' })
                    : t('contracts.side_subcontract', { defaultValue: 'Subcontracts' })}
                  <span className="ml-2 normal-case text-content-secondary">
                    ({t('contracts.register_count', {
                      count: g.list.length,
                      defaultValue_one: '{{count}} contract',
                      defaultValue_other: '{{count}} contracts',
                    })})
                  </span>
                </td>
                <td className="text-right font-medium">
                  <MultiCurrencyTotal
                    items={g.list.map((r) => ({ amount: r.total_value, currency: r.currency }))}
                    variant="inline"
                  />
                </td>
                <td />
              </tr>
            ))}
        </tfoot>
      </table>
    </div>
  );
}

/* ─── Claims table ─── */

function ClaimsTable({
  rows,
  onCreate,
  hasContract,
  projectId,
}: {
  rows: ProgressClaimItem[];
  onCreate: () => void;
  hasContract: boolean;
  projectId: string;
}) {
  const { t } = useTranslation();
  if (!hasContract) {
    return (
      <EmptyState
        icon={<Receipt size={22} />}
        title={t('contracts.no_contract_for_claims', {
          defaultValue: 'No contract selected',
        })}
        description={t('contracts.no_contract_for_claims_desc', {
          defaultValue: 'Pick a contract above to view its progress claims.',
        })}
      />
    );
  }
  if (rows.length === 0) {
    return (
      <EmptyState
        icon={<Receipt size={22} />}
        title={t('contracts.empty_claims', { defaultValue: 'No claims yet' })}
        description={t('contracts.empty_claims_desc', {
          defaultValue:
            'Generate a progress claim from the schedule of values to bill completed work.',
        })}
        action={{
          label: t('contracts.new_claim', { defaultValue: 'New Claim' }),
          onClick: onCreate,
        }}
      />
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full">
        <thead>
          <tr>
            <th>
              {t('contracts.claim_number', { defaultValue: 'Claim #' })}
            </th>
            <th>
              {t('contracts.period', { defaultValue: 'Period' })}
            </th>
            <th className="text-right">
              {t('contracts.gross', { defaultValue: 'Gross' })}
            </th>
            <th className="text-right">
              {t('contracts.retention', { defaultValue: 'Retention' })}
            </th>
            <th className="text-right">
              {t('contracts.net_due', { defaultValue: 'Net due' })}
            </th>
            <th>
              {t('contracts.status', { defaultValue: 'Status' })}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <ClaimRow key={r.id} claim={r} projectId={projectId} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ClaimRow({
  claim,
  projectId,
}: {
  claim: ProgressClaimItem;
  projectId: string;
}) {
  const qc = useQueryClient();
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  // Certify and Mark-paid are MANAGER-gated on the backend
  // (contracts.certify_claim / contracts.mark_paid). Hide the affordances for
  // editors/viewers so they don't click a button that always 403s.
  const userRole = useAuthStore((s) => s.userRole);
  const canManageClaim = userRole === 'admin' || userRole === 'manager';

  // A status step changes the claim's own page and what its contract shows as held, paid and billed.
  const refresh = () => {
    invalidateClaimAfterLineWrite(qc, claim.id);
    qc.invalidateQueries({ queryKey: ['contracts', 'dashboard', claim.contract_id] });
    qc.invalidateQueries({ queryKey: ['contracts', 'claim-history', claim.contract_id] });
  };

  const mut = (fn: (id: string) => Promise<ProgressClaimItem>, okMsg: string) =>
    useMutation({
      mutationFn: () => fn(claim.id),
      onSuccess: () => {
        refresh();
        addToast({ type: 'success', title: okMsg });
      },
      onError: (err) =>
        addToast({ type: 'error', title: getErrorMessage(err) }),
    });

  const submit = mut(submitClaim, t('contracts.claim_submitted', { defaultValue: 'Claim submitted' }));
  const approve = mut(approveClaim, t('contracts.claim_approved', { defaultValue: 'Claim approved' }));
  const reject = mut(rejectClaim, t('contracts.claim_rejected', { defaultValue: 'Claim rejected' }));
  const certification = useCertifyClaim({
    claimId: claim.id,
    onCertified: () => {
      refresh();
      addToast({ type: 'success', title: t('contracts.claim_certified', { defaultValue: 'Claim certified' }) });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
    onReject: () => reject.mutate(),
  });
  const paid = mut(markClaimPaid, t('contracts.claim_paid', { defaultValue: 'Claim marked paid' }));

  return (
    <tr className="border-t border-border-light hover:bg-surface-secondary">
      <td className="px-4 py-2 font-mono text-xs">
        {projectId ? (
          <Link
            to={`/projects/${projectId}/contracts/claims/${claim.id}`}
            className="text-oe-blue hover:underline"
          >
            {claim.claim_number}
          </Link>
        ) : (
          <span className="text-content-secondary">{claim.claim_number}</span>
        )}
      </td>
      <td className="px-4 py-2 text-xs text-content-secondary">
        {/* The parsed dates, as the claim's own header shows them. The raw
            string alone read "—" or a different date than the detail page. */}
        <ClaimPeriod claim={claim} />
      </td>
      <td className="px-4 py-2 text-right">
        <MoneyDisplay
          amount={toNum(claim.gross_amount)}
          currency={claim.currency || undefined}
        />
      </td>
      <td className="px-4 py-2 text-right text-content-secondary">
        <MoneyDisplay
          amount={toNum(claim.retention_amount)}
          currency={claim.currency || undefined}
        />
      </td>
      <td className="px-4 py-2 text-right font-medium">
        <MoneyDisplay
          amount={toNum(claim.net_due)}
          currency={claim.currency || undefined}
        />
      </td>
      <td className="px-4 py-2">
        <div className="flex items-center gap-2">
          <Badge variant={CLAIM_STATUS_VARIANT[claim.status]} dot icon={STATUS_ICON[claim.status]}>
            {claimStatusLabel(t, claim.status)}
          </Badge>
          <div className="flex gap-1">
            {claim.status === 'draft' && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => submit.mutate()}
                loading={submit.isPending}
                icon={<Send size={12} />}
              >
                {t('contracts.submit', { defaultValue: 'Submit' })}
              </Button>
            )}
            {claim.status === 'submitted' && (
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => approve.mutate()}
                  loading={approve.isPending}
                  icon={<CheckCircle2 size={12} />}
                >
                  {t('contracts.approve', { defaultValue: 'Approve' })}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => reject.mutate()}
                  loading={reject.isPending}
                  icon={<XCircle size={12} />}
                >
                  {t('contracts.reject', { defaultValue: 'Reject' })}
                </Button>
              </>
            )}
            {claim.status === 'approved' && canManageClaim && (
              <Button
                size="sm"
                variant="ghost"
                onClick={certification.certify}
                loading={certification.isPending}
              >
                {t('contracts.certify', { defaultValue: 'Certify' })}
              </Button>
            )}
            {certification.dialog}
            {claim.status === 'certified' && canManageClaim && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => paid.mutate()}
                loading={paid.isPending}
                icon={<Banknote size={12} />}
              >
                {t('contracts.mark_paid', { defaultValue: 'Mark paid' })}
              </Button>
            )}
          </div>
        </div>
      </td>
    </tr>
  );
}

/* ─── Final accounts ─── */

function FinalAccountsView({
  contracts,
  onSelect,
}: {
  contracts: ContractItem[];
  onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  if (contracts.length === 0) {
    return (
      <EmptyState
        icon={<FileCheck2 size={20} />}
        title={t('contracts.empty_final_accounts', {
          defaultValue: 'No final accounts',
        })}
        description={t('contracts.empty_final_accounts_desc', {
          defaultValue:
            'Final accounts are opened when a contract is closed. Completed or terminated contracts will appear here.',
        })}
      />
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full">
        <thead>
          <tr>
            <th>
              {t('contracts.code', { defaultValue: 'Code' })}
            </th>
            <th>
              {t('contracts.title_col', { defaultValue: 'Title' })}
            </th>
            <th>
              {t('contracts.type', { defaultValue: 'Type' })}
            </th>
            <th>
              {t('contracts.status', { defaultValue: 'Status' })}
            </th>
            <th className="text-right">
              {t('contracts.value', { defaultValue: 'Value' })}
            </th>
          </tr>
        </thead>
        <tbody>
          {contracts.map((c) => (
            <tr
              key={c.id}
              onClick={() => onSelect(c.id)}
              className="cursor-pointer"
            >
              <td className="font-mono text-content-secondary">
                {c.code}
              </td>
              <td className="font-medium">{c.title || '—'}</td>
              <td>
                <ContractTypeChip type={c.contract_type} />
              </td>
              <td>
                <Badge variant={CONTRACT_STATUS_VARIANT[c.status]} dot icon={STATUS_ICON[c.status]}>
                  {contractStatusLabel(t, c.status)}
                </Badge>
              </td>
              <td className="text-right">
                <MoneyDisplay
                  amount={toNum(c.total_value)}
                  currency={c.currency || undefined}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ─── Schedule of values ─── */

/** What a write to a SoV line makes stale. */
function invalidateSoV(qc: QueryClient, contractId: string): void {
  qc.invalidateQueries({ queryKey: ['contracts', 'lines', contractId] });
  qc.invalidateQueries({ queryKey: ['contracts', 'sov-breakdown', contractId] });
  // The dashboard adds the lines up, and the compliance gate is computed from
  // them: a line given the unit it was missing has to change the answer the
  // gate gives, or the person fixes the line and still cannot sign.
  qc.invalidateQueries({ queryKey: ['contracts', 'dashboard', contractId] });
  qc.invalidateQueries({ queryKey: ['contracts', 'compliance-gate', contractId] });
}

/**
 * Why the lines of a signed contract cannot be changed here. Said under the
 * table, and again if the server refuses a write the screen still offered.
 */
function sovLockedText(t: TFunction): string {
  return t('contracts.sov_locked', {
    defaultValue:
      'A signed contract is billed on these lines, so they cannot be changed or removed here. Adjust the scope with a variation.',
  });
}

/** The same for a line a progress claim has billed on, signed contract or not. */
function sovBilledLockedText(t: TFunction): string {
  return t('contracts.sov_billed_locked', {
    defaultValue:
      'Lines a progress claim has billed on cannot be changed or removed here, because the claim is built on them. Adjust the scope with a variation.',
  });
}

/**
 * Why the server refused to delete a contract, in the reader's language, or
 * null when the refusal is not one of the three the delete gives.
 */
function contractDeleteRefusalText(t: TFunction, err: unknown): string | null {
  const refusal = contractDeleteRefusal(err);
  if (refusal === null) return null;
  if (refusal.code === 'contract_not_draft') {
    return t('contracts.delete_refused_not_draft', {
      defaultValue: 'Only a draft contract can be deleted. Terminate or complete this one instead.',
    });
  }
  if (refusal.code === 'contract_has_claims_past_draft') {
    return t('contracts.delete_refused_claims_past_draft', {
      defaultValue:
        'This contract has progress claims past draft ({{claims}}), so it cannot be deleted: they would be deleted with it. Terminate the contract instead.',
      claims: fmtList(refusal.claimNumbers),
    });
  }
  return t('contracts.delete_refused_billed', {
    defaultValue:
      "A progress claim has billed on this contract's schedule of values, so it cannot be deleted. If the claim is still a draft, take the lines off it first; otherwise terminate the contract.",
  });
}

const lineInputCls =
  'w-full rounded border border-border-light bg-surface-elevated px-2 py-1 text-sm';

/** The typed form of a line, as strings, because that is what inputs hold. */
function lineDraftOf(line: ContractLine) {
  return {
    code: line.code ?? '',
    description: line.description ?? '',
    quantity: String(toNum(line.quantity)),
    unit: line.unit ?? '',
    unit_rate: String(toNum(line.unit_rate)),
  };
}

/**
 * One line of the schedule of values, correctable in place.
 *
 * Correcting a line is the common case, not an edge one: it is how a typo in
 * a rate is fixed and how a line that the compliance gate refuses to sign
 * over gets its unit. So the controls sit on the row rather than behind a
 * drawer, and only the fields that changed are sent.
 *
 * `editable` says the contract is still a draft, which is when the table has
 * a column for the controls at all. A line a claim has billed on keeps that
 * cell empty: the server refuses to change or delete it, and a row without
 * its cell would slide its figures under the wrong headings.
 */
/** A contract whose schedule lines may still be linked to the bill: not yet closed. */
const SOV_LINKABLE_STATUSES: ContractStatus[] = ['draft', 'active', 'suspended'];

function SoVLineRow({
  line,
  contractId,
  projectId,
  currency,
  editable,
  linkable,
}: {
  line: ContractLine;
  contractId: string;
  projectId: string;
  currency: string | null;
  editable: boolean;
  /** The line's link to the bill may be set: any contract that is not closed. */
  linkable: boolean;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [linking, setLinking] = useState(false);
  const [draft, setDraft] = useState(() => lineDraftOf(line));
  const billed = line.billed === true;
  const canCost = useHasPermission('costmodel.write');
  const rawSource = line.metadata?.cost_line_source;
  const costLineSource = typeof rawSource === 'string' ? rawSource : null;

  // The listing this row was drawn from can be older than the server's
  // answer: a claim may have billed on the line since, or the contract been
  // signed. The refusal is then said in the reader's language, in the same
  // sentence the note under the table uses, and the lines are read again so
  // the row locks itself instead of offering the same write twice.
  const onWriteFailed = (err: unknown) => {
    const refusal = sovLineRefusal(err);
    if (refusal === null) {
      addToast({ type: 'error', title: getErrorMessage(err) });
      return;
    }
    addToast({
      type: 'error',
      title: refusal === 'contract_line_billed' ? sovBilledLockedText(t) : sovLockedText(t),
    });
    setEditing(false);
    invalidateSoV(qc, contractId);
    // Signed under this screen: the drawer reads the status off the list.
    if (refusal === 'contract_lines_frozen') {
      qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
    }
  };

  const saveMut = useMutation({
    mutationFn: () => {
      const was = lineDraftOf(line);
      const payload: ContractLineUpdatePayload = {};
      if (draft.code !== was.code) payload.code = draft.code;
      if (draft.description !== was.description) payload.description = draft.description;
      if (draft.unit !== was.unit) payload.unit = draft.unit;
      if (draft.quantity !== was.quantity) payload.quantity = parseFloat(draft.quantity) || 0;
      if (draft.unit_rate !== was.unit_rate) payload.unit_rate = parseFloat(draft.unit_rate) || 0;
      return updateContractLine(line.id, payload);
    },
    onSuccess: () => {
      invalidateSoV(qc, contractId);
      setEditing(false);
    },
    onError: onWriteFailed,
  });

  const deleteMut = useMutation({
    mutationFn: () => deleteContractLine(line.id),
    onSuccess: () => {
      invalidateSoV(qc, contractId);
      setConfirming(false);
    },
    onError: (err) => {
      setConfirming(false);
      onWriteFailed(err);
    },
  });

  const startEdit = () => {
    setDraft(lineDraftOf(line));
    setEditing(true);
  };

  if (editing) {
    // The total is the two numbers multiplied, so it follows what is typed
    // rather than showing the stored figure the edit is replacing.
    const total = (parseFloat(draft.quantity) || 0) * (parseFloat(draft.unit_rate) || 0);
    return (
      <tr className="border-t border-border-light" data-testid={`sov-row-${line.id}`}>
        <td className="py-1 pr-1">
          <input
            type="text"
            value={draft.code}
            onChange={(e) => setDraft((p) => ({ ...p, code: e.target.value }))}
            className="oe-input-sm w-full"
            aria-label={t('contracts.code', { defaultValue: 'Code' })}
          />
        </td>
        <td className="py-1 pr-1">
          <input
            type="text"
            value={draft.description}
            onChange={(e) => setDraft((p) => ({ ...p, description: e.target.value }))}
            className="oe-input-sm w-full"
            aria-label={t('contracts.description', { defaultValue: 'Description' })}
            autoFocus
          />
        </td>
        <td className="py-1 pr-1">
          <div className="flex gap-1">
            <input
              type="number"
              value={draft.quantity}
              onChange={(e) => setDraft((p) => ({ ...p, quantity: e.target.value }))}
              className={`${lineInputCls} w-20 text-right`}
              aria-label={t('contracts.qty', { defaultValue: 'Qty' })}
            />
            <input
              type="text"
              value={draft.unit}
              onChange={(e) => setDraft((p) => ({ ...p, unit: e.target.value }))}
              className={`${lineInputCls} w-16`}
              aria-label={t('boq.unit', { defaultValue: 'Unit' })}
            />
          </div>
        </td>
        <td className="py-1 pr-1">
          <input
            type="number"
            value={draft.unit_rate}
            onChange={(e) => setDraft((p) => ({ ...p, unit_rate: e.target.value }))}
            className={`${lineInputCls} w-24 text-right`}
            aria-label={t('contracts.unit_rate', { defaultValue: 'Rate' })}
          />
        </td>
        <td className="py-1 text-right font-medium">
          <MoneyDisplay amount={total} currency={currency || undefined} />
        </td>
        <td className="py-1 text-right">
          <div className="flex gap-1 justify-end">
            <Button size="sm" onClick={() => saveMut.mutate()} loading={saveMut.isPending}>
              {t('common.save', { defaultValue: 'Save' })}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
          </div>
        </td>
      </tr>
    );
  }

  return (
    <>
      <tr className="border-t border-border-light" data-testid={`sov-row-${line.id}`}>
        <td className="py-1 font-mono text-xs text-content-secondary">
          {line.code || '—'}
        </td>
        <td className="py-1 max-w-[260px]">
          <span className="block truncate">{line.description || '—'}</span>
          <SovLineLinkSummary line={line} canLink={linkable} onOpen={() => setLinking((v) => !v)} />
          <AccountChooser
            compact
            projectId={projectId}
            kind="contract_line"
            targetId={line.id}
            costLineId={line.cost_line_id}
            source={costLineSource}
            reason={overrideReason(line.metadata)}
            canEdit={canCost && linkable}
            onSaved={() => invalidateSoV(qc, contractId)}
          />
        </td>
        <td className="py-1 text-right text-content-secondary">
          {toNum(line.quantity).toLocaleString(getNumberLocale())} {line.unit || ''}
        </td>
        <td className="py-1 text-right text-content-secondary">
          <MoneyDisplay amount={toNum(line.unit_rate)} currency={currency || undefined} />
        </td>
        <td className="py-1 text-right font-medium">
          <MoneyDisplay amount={toNum(line.total_value)} currency={currency || undefined} />
        </td>
        {editable && billed && <td className="py-1" />}
        {editable && !billed && (
          <td className="py-1 text-right">
            <div className="flex gap-1 justify-end">
              <Button
                size="sm"
                variant="ghost"
                icon={<PenLine size={12} />}
                onClick={startEdit}
              >
                {t('common.edit', { defaultValue: 'Edit' })}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<Trash2 size={12} />}
                onClick={() => setConfirming(true)}
              >
                {t('common.delete', { defaultValue: 'Delete' })}
              </Button>
            </div>
            <ConfirmDialog
              open={confirming}
              onConfirm={() => deleteMut.mutate()}
              onCancel={() => setConfirming(false)}
              title={t('contracts.delete_line_title', { defaultValue: 'Remove this line' })}
              message={t('contracts.delete_line_message', {
                defaultValue:
                  'The line leaves the schedule of values and the contract total drops by its amount.',
              })}
              confirmLabel={t('common.delete', { defaultValue: 'Delete' })}
              variant="danger"
              loading={deleteMut.isPending}
            />
          </td>
        )}
      </tr>
      {linking && (
        <tr data-testid={`sov-link-row-${line.id}`}>
          <td colSpan={editable ? 6 : 5} className="pb-2">
            <SovLineLinkEditor
              line={line}
              contractId={contractId}
              projectId={projectId}
              onDone={() => setLinking(false)}
            />
          </td>
        </tr>
      )}
    </>
  );
}

/* ─── Detail drawer ───
   Exported for the delete-affordance test; the page itself renders it
   directly. */

export function ContractDetailDrawer({
  contractId,
  contracts,
  onClose,
}: {
  contractId: string;
  contracts: ContractItem[];
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const contractLayout = useLayoutCustomizer(
    'contracts.contract',
    t('contracts.tab_contracts', { defaultValue: 'Contracts' }),
  );
  const qc = useQueryClient();
  const canCostContract = useHasPermission('costmodel.write');
  const addToast = useToastStore((s) => s.addToast);
  const contract = contracts.find((c) => c.id === contractId);
  // Item #27 — signing goes through the compliance gate modal, which runs
  // the project's compliance rule packs against the SoV and only lets the
  // user sign once there are no blocking errors.
  const [gateOpen, setGateOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [addingLine, setAddingLine] = useState(false);
  const [newLine, setNewLine] = useState({ description: '', quantity: '', unit_rate: '', unit: '' });

  const addLineMut = useMutation({
    mutationFn: () =>
      createContractLine(contractId, {
        contract_id: contractId,
        description: newLine.description,
        quantity: parseFloat(newLine.quantity) || 0,
        unit_rate: parseFloat(newLine.unit_rate) || 0,
        unit: newLine.unit,
      }),
    onSuccess: () => {
      invalidateSoV(qc, contractId);
      setNewLine({ description: '', quantity: '', unit_rate: '', unit: '' });
      setAddingLine(false);
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const linesQ = useQuery({
    queryKey: ['contracts', 'lines', contractId],
    queryFn: () => listContractLines(contractId),
    refetchOnWindowFocus: true,
  });

  const claimsQ = useQuery({
    queryKey: ['contracts', 'claim-history', contractId],
    queryFn: () => listProgressClaims({ contract_id: contractId, limit: 50 }),
    refetchOnWindowFocus: true,
  });

  const dashQ = useQuery<ContractDashboard>({
    queryKey: ['contracts', 'dashboard', contractId],
    queryFn: () => getContractDashboard(contractId),
    retry: false,
  });

  // Real retention ledger for the whole project (per currency and direction),
  // replacing the former single-scalar placeholder. Scoped to the contract's
  // project since the finance ledger endpoint is project-wide.
  const retentionQ = useQuery({
    queryKey: ['finance', 'retention-ledger', contract?.project_id],
    queryFn: () => getRetentionLedger(contract!.project_id),
    enabled: !!contract?.project_id,
    retry: false,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
    qc.invalidateQueries({ queryKey: ['contracts', 'dashboard', contractId] });
  };

  const suspendMut = useMutation({
    mutationFn: () => suspendContract(contractId),
    onSuccess: () => {
      invalidate();
      addToast({
        type: 'success',
        title: t('contracts.suspended_ok', { defaultValue: 'Contract suspended' }),
      });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const resumeMut = useMutation({
    mutationFn: () => resumeContract(contractId),
    onSuccess: () => {
      invalidate();
      addToast({
        type: 'success',
        title: t('contracts.resumed_ok', { defaultValue: 'Contract resumed' }),
      });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const terminateMut = useMutation({
    mutationFn: () => terminateContract(contractId),
    onSuccess: () => {
      invalidate();
      addToast({
        type: 'success',
        title: t('contracts.terminated_ok', { defaultValue: 'Contract terminated' }),
      });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  // Close states no figures. Without a final account the server reads them
  // from the contract and its claims; with one, the figures on it stand. The
  // button used to restate the contract value, which overwrote a final account
  // agreed at a negotiated figure, and an agreed one now refuses that.
  const closeMut = useMutation({
    mutationFn: () =>
      closeContract(contractId, {
        contract_id: contractId,
        status: 'agreed',
      }),
    onSuccess: () => {
      invalidate();
      addToast({
        type: 'success',
        title: t('contracts.closed_ok', { defaultValue: 'Contract closed' }),
      });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  // Clone uses the existing R7-hardened POST /contracts/{id}/clone
  // endpoint. We default the new code to "<source.code>-COPY" so the
  // mandatory unique-code constraint is satisfied without a second
  // round-trip; in practice the user immediately renames via the detail
  // drawer of the clone. No subconfigs/lines toggle in the UI yet —
  // backend defaults (include_lines=true, copy_subconfigs=true) are
  // the only sensible "clone this contract template" semantics, and
  // the partial-clone variants are power-user / API-only.
  const cloneMut = useMutation({
    mutationFn: () =>
      cloneContract(contractId, {
        new_code: `${contract?.code || 'C'}-COPY`,
        new_title: contract?.title ? `${contract.title} (clone)` : undefined,
        include_lines: true,
        copy_subconfigs: true,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
      addToast({
        type: 'success',
        title: t('contracts.cloned_ok', { defaultValue: 'Contract cloned (draft)' }),
      });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  // Delete is offered on a draft and on nothing else, which is the same rule
  // the endpoint enforces. A contract that has been signed is the commercial
  // record of the job and leaves through its status, not through deletion.
  // The drawer has to close on success: its subject is looked up out of the
  // list by id, so once the row is gone the drawer would render nothing while
  // still counting as open.
  const deleteMut = useMutation({
    mutationFn: () => deleteContract(contractId),
    onSuccess: () => {
      setDeleteOpen(false);
      qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
      addToast({
        type: 'success',
        title: t('contracts.deleted_ok', { defaultValue: 'Draft contract deleted' }),
      });
      onClose();
    },
    onError: (err) => {
      setDeleteOpen(false);
      addToast({ type: 'error', title: contractDeleteRefusalText(t, err) ?? getErrorMessage(err) });
    },
  });

  if (!contract) return null;

  const lineTotal = (linesQ.data ?? []).reduce(
    (acc, l) => acc + toNum(l.total_value),
    0,
  );

  // A draft's schedule of values is still being written, and correcting it is
  // the ordinary thing to do: the compliance gate refuses to sign over a line
  // with no unit, and the person who typed the rate wrong has to be able to
  // fix it. Once the contract is signed the lines are what is billed on, so
  // the server refuses to change or delete them and the variation is the
  // instrument. The same holds line by line on a draft: nothing ties a claim
  // to the contract's status, so a draft can carry claims, and a line one has
  // billed on is refused too, because a claim line goes with its SoV line
  // (the foreign key cascades). The listing says which lines those are.
  const linesEditable = contract.status === 'draft';
  const someLineBilled = (linesQ.data ?? []).some((l) => l.billed === true);

  return (
    <SideDrawer
      open
      onClose={onClose}
      busy={gateOpen || deleteOpen}
      widthClass="max-w-2xl"
      aria-labelledby="contract-drawer-title"
      title={
        <>
          {contract.code} —{' '}
          {contract.title || t('contracts.untitled', { defaultValue: 'Untitled' })}
        </>
      }
      headerActions={<ContractCodeRename key={contract.code} contract={contract} />}
    >
      <div data-check-ref={contract.id}>
        <div className="flex flex-wrap items-center gap-2 border-b border-border-light px-5 py-2.5">
          <ContractTypeChip type={contract.contract_type} />
          <Badge variant={CONTRACT_STATUS_VARIANT[contract.status]} dot icon={STATUS_ICON[contract.status]}>
            {contractStatusLabel(t, contract.status)}
          </Badge>
          <ContractStatusPipeline status={contract.status} />
          <ContractExpiryBadge endDate={contract.end_date} status={contract.status} />
        </div>

        <div className="space-y-4 p-5">
          {/* Headline KPIs */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <KPI
              label={t('contracts.value', { defaultValue: 'Value' })}
              value={
                <MoneyDisplay
                  amount={toNum(contract.total_value)}
                  currency={contract.currency || undefined}
                />
              }
            />
            <KPI
              label={t('contracts.paid_to_date', { defaultValue: 'Paid to date' })}
              value={
                <MoneyDisplay
                  amount={toNum(dashQ.data?.paid_to_date)}
                  currency={contract.currency || undefined}
                />
              }
            />
            <KPI
              label={t('contracts.retention_held', { defaultValue: 'Retention held' })}
              value={
                <MoneyDisplay
                  amount={toNum(dashQ.data?.retention_held)}
                  currency={contract.currency || undefined}
                />
              }
            />
            <KPI
              label={t('contracts.outstanding', { defaultValue: 'Outstanding' })}
              value={
                <MoneyDisplay
                  amount={toNum(dashQ.data?.outstanding)}
                  currency={contract.currency || undefined}
                />
              }
            />
          </div>

          {/* Commercial breakdown (PR-14/PR-15 of #435) */}
          {dashQ.data && contract.status !== 'draft' && (
            <div className="grid grid-cols-2 gap-x-6 gap-y-1 rounded-lg border border-border-light bg-surface-secondary p-3 text-xs sm:grid-cols-5">
              <div>
                <div className="text-content-tertiary">{t('contracts.original_value', { defaultValue: 'Original value' })}</div>
                <div className="font-semibold text-content-primary">
                  <MoneyDisplay amount={toNum(dashQ.data.original_contract_value)} currency={contract.currency || undefined} />
                </div>
              </div>
              <div>
                <div className="text-content-tertiary">{t('contracts.agreed_variations', { defaultValue: 'Agreed variations' })}</div>
                <div className="font-semibold text-content-primary">
                  <MoneyDisplay amount={toNum(dashQ.data.agreed_variations)} currency={contract.currency || undefined} />
                </div>
              </div>
              <div>
                <div className="text-content-tertiary">{t('contracts.current_value', { defaultValue: 'Current value' })}</div>
                <div className="font-semibold text-content-primary">
                  <MoneyDisplay amount={toNum(dashQ.data.current_contract_value)} currency={contract.currency || undefined} />
                </div>
              </div>
              <div>
                <div className="text-content-tertiary">{t('contracts.pending_variations', { defaultValue: 'Pending variations' })}</div>
                <div className="font-semibold text-content-primary text-semantic-warning">
                  <MoneyDisplay amount={toNum(dashQ.data.pending_variations)} currency={contract.currency || undefined} />
                </div>
              </div>
              <div>
                <div className="text-content-tertiary">{t('contracts.forecast_value', { defaultValue: 'Forecast value' })}</div>
                <div className="font-semibold text-content-primary">
                  <MoneyDisplay amount={toNum(dashQ.data.forecast_contract_value)} currency={contract.currency || undefined} />
                </div>
              </div>
            </div>
          )}

          {/* Workflow buttons */}
          <div className="flex flex-wrap gap-2 pt-1">
            <RecordPdfButton
              download={(locale) => downloadContractPdf(contract.id, locale, contract.code)}
              testId="contract-pdf"
              onCustomize={contractLayout.open({ recordId: contract.id, projectId: contract.project_id })}
            />
            {contract.status === 'draft' && (
              <>
                <Button
                  variant="primary"
                  icon={<PenLine size={14} />}
                  onClick={() => setGateOpen(true)}
                >
                  {t('contracts.sign', { defaultValue: 'Sign' })}
                </Button>
                <Button
                  variant="ghost"
                  icon={<Trash2 size={14} />}
                  onClick={() => setDeleteOpen(true)}
                  loading={deleteMut.isPending}
                >
                  {t('contracts.delete', { defaultValue: 'Delete' })}
                </Button>
              </>
            )}
            {contract.status === 'active' && (
              <Button
                variant="secondary"
                icon={<PauseCircle size={14} />}
                onClick={() => suspendMut.mutate()}
                loading={suspendMut.isPending}
              >
                {t('contracts.suspend', { defaultValue: 'Suspend' })}
              </Button>
            )}
            {contract.status === 'suspended' && (
              <Button
                variant="primary"
                icon={<PlayCircle size={14} />}
                onClick={() => resumeMut.mutate()}
                loading={resumeMut.isPending}
              >
                {t('contracts.resume', { defaultValue: 'Resume' })}
              </Button>
            )}
            {(contract.status === 'active' || contract.status === 'suspended') && (
              <>
                <Button
                  variant="secondary"
                  icon={<Archive size={14} />}
                  onClick={() => closeMut.mutate()}
                  loading={closeMut.isPending}
                  data-testid="contract-close"
                >
                  {t('contracts.close', { defaultValue: 'Close' })}
                </Button>
                <Button
                  variant="ghost"
                  icon={<XCircle size={14} />}
                  onClick={() => terminateMut.mutate()}
                  loading={terminateMut.isPending}
                >
                  {t('contracts.terminate', { defaultValue: 'Terminate' })}
                </Button>
              </>
            )}
            {/* Clone is always available — it always produces a draft,
                so cloning a terminated contract to start a renewal is
                a legitimate, common pattern. The backend enforces
                contracts.clone (Role.MANAGER) + cross-tenant IDOR
                checks; the UI just surfaces the action. */}
            <Button
              variant="ghost"
              icon={<Copy size={14} />}
              onClick={() => cloneMut.mutate()}
              loading={cloneMut.isPending}
            >
              {t('contracts.clone', { defaultValue: 'Clone' })}
            </Button>
            <ContractSplitButton
              contract={contract}
              lines={linesQ.data ?? []}
              onDone={() => qc.invalidateQueries({ queryKey: ['contracts', 'list'] })}
            />
          </div>

          {/* Cross-module pipeline links */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-content-tertiary">
              {t('contracts.related', { defaultValue: 'Related:' })}
            </span>
            {contract.counterparty_type === 'subcontractor' && (
              <Link
                to={
                  contract.counterparty_id
                    ? `/subcontractors?highlight=${contract.counterparty_id}`
                    : '/subcontractors'
                }
                className="inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-content-secondary hover:text-oe-blue hover:border-oe-blue transition-colors"
              >
                <Users size={12} />
                {t('contracts.view_subcontractor', {
                  defaultValue: 'Subcontractor',
                })}
              </Link>
            )}
            <Link
              to="/variations"
              className="inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-content-secondary hover:text-oe-blue hover:border-oe-blue transition-colors"
            >
              <GitBranch size={12} />
              {t('contracts.raise_variation', {
                defaultValue: 'Variations on this contract',
              })}
            </Link>
            {/* Where an awarded contract came from. The award that drafted it
                stamped the tender package, the bid package and the bill on
                its metadata; a contract written by hand carries none, and
                then none of these is drawn. */}
            {(() => {
              const source = contractSource(contract.metadata);
              const chip =
                'inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-content-secondary hover:text-oe-blue hover:border-oe-blue transition-colors';
              return (
                <>
                  {source.tenderPackageId && (
                    <Link
                      to={tenderPackageDeepLink(source.tenderPackageId)}
                      className={chip}
                      title={t('contracts.from_tender_hint', {
                        defaultValue: 'Open the tender package this contract was awarded from',
                      })}
                    >
                      <Gavel size={12} />
                      {t('contracts.from_tender', { defaultValue: 'From tender' })}
                    </Link>
                  )}
                  {source.bidPackageId && (
                    <Link
                      to={bidPackageDeepLink(source.bidPackageId)}
                      className={chip}
                      title={t('contracts.from_bid_package_hint', {
                        defaultValue: 'Open the bid package this contract was awarded from',
                      })}
                    >
                      <Gavel size={12} />
                      {t('contracts.from_bid_package', { defaultValue: 'From bid package' })}
                    </Link>
                  )}
                  {source.boqId && (
                    <Link
                      to={boqDeepLink(source.boqId)}
                      className={chip}
                      title={t('contracts.source_boq_hint', {
                        defaultValue: 'Open the bill of quantities the awarded scope was priced in',
                      })}
                    >
                      <Table2 size={12} />
                      {t('contracts.source_boq', { defaultValue: 'Source BOQ' })}
                    </Link>
                  )}
                </>
              );
            })()}
          </div>

          {/* Header fields */}
          <Card padding="sm">
            <p className="oe-overline mb-2">
              {t('contracts.section_header', { defaultValue: 'Header' })}
            </p>
            <div className="grid grid-cols-2 gap-3 text-sm">
              <Field
                label={t('contracts.counterparty', { defaultValue: 'Counterparty' })}
                value={
                  <CounterpartyLink
                    type={contract.counterparty_type}
                    id={contract.counterparty_id}
                  />
                }
              />
              <Field
                label={t('contracts.currency', { defaultValue: 'Currency' })}
                value={contract.currency || '—'}
              />
              <Field
                label={t('contracts.start_date', { defaultValue: 'Start' })}
                value={
                  contract.start_date ? (
                    <DateDisplay value={contract.start_date} />
                  ) : (
                    '—'
                  )
                }
              />
              <Field
                label={t('contracts.end_date', { defaultValue: 'End' })}
                value={
                  contract.end_date ? (
                    <DateDisplay value={contract.end_date} />
                  ) : (
                    '—'
                  )
                }
              />
              <Field
                label={t('contracts.retention_pct', {
                  defaultValue: 'Retention %',
                })}
                value={fmtPercent(toNum(contract.retention_percent), 2)}
              />
              <Field
                label={t('contracts.release_event', {
                  defaultValue: 'Retention release',
                })}
                value={retentionEventLabel(t, contract.retention_release_event)}
              />
              {/* The pin, shown only when there is one. Version 0 is a built-in
                  standard form, which has no versions of its own, so printing
                  "v0" would invite the reader to look for a v1 that cannot
                  exist. */}
              {contract.template_code && (
                <Field
                  label={t('contracts.tpl_drawn_from', {
                    defaultValue: 'Drawn from clause template',
                  })}
                  value={
                    contract.template_version && contract.template_version > 0
                      ? `${contract.template_code} · v${contract.template_version}`
                      : contract.template_code
                  }
                />
              )}
            </div>
          </Card>

          {/* The payment terms beside the rate, each marked where the
              project's country filled it in. */}
          <Card padding="sm">
            <p className="oe-overline mb-2">
              {t('contracts.payment_terms.section', { defaultValue: 'Payment terms' })}
            </p>
            <ContractPaymentTermsCard contract={contract} />
          </Card>

          {/* Payment certificate settings. Renders nothing unless the project's
              country has a certificate layout or the contract configures one. */}
          <HakedisTermsCard contract={contract} />

          {/* Who the contract is between. Directly under the header because the
              header's counterparty field is one side and a category, and this
              is the list the signature block is actually built from. */}
          <ContractPartiesPanel contractId={contractId} />

          {/* The contract's own cost line: a lump sum without a schedule is
              committed on it as one line, and lines that name no cost line
              of their own take it. */}
          <Card padding="sm">
            <p className="oe-overline mb-1">
              {t('contracts.cost_account', { defaultValue: 'Cost line of the contract' })}
            </p>
            <p className="mb-2 text-xs text-content-tertiary">
              {t('contracts.cost_account_hint', {
                defaultValue:
                  'Lines without a cost line of their own take this one. A contract without a schedule is committed on it as one lump-sum line.',
              })}
            </p>
            <AccountChooser
              projectId={contract.project_id}
              kind="contract"
              targetId={contract.id}
              costLineId={contract.cost_line_id}
              canEdit={canCostContract && contract.status !== 'terminated'}
              canInherit={false}
              onSaved={() => {
                invalidateSoV(qc, contractId);
                qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
              }}
            />
          </Card>

          {/* SoV */}
          <Card padding="sm">
            <p className="oe-overline mb-2">
              {t('contracts.sov', { defaultValue: 'Schedule of Values' })}
              <span className="ml-2 text-content-tertiary normal-case">
                ({(linesQ.data ?? []).length}{' '}
                {t('contracts.lines', { defaultValue: 'lines' })} ·{' '}
                <MoneyDisplay
                  amount={lineTotal}
                  currency={contract.currency || undefined}
                />
                )
              </span>
              {!addingLine && (
                <Button
                  variant="secondary"
                  size="sm"
                  className="ml-auto"
                  onClick={() => setAddingLine(true)}
                >
                  {t('contracts.add_line', { defaultValue: 'Add line' })}
                </Button>
              )}
            </p>
            {linesQ.isLoading ? (
              <SkeletonTable rows={3} columns={4} />
            ) : (linesQ.data ?? []).length === 0 && !addingLine ? (
              <p className="text-sm text-content-tertiary py-2">
                {t('contracts.no_sov', {
                  defaultValue: 'No schedule of values yet.',
                })}
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="oe-table-compact w-full">
                  <thead>
                    <tr>
                      <th>
                        {t('contracts.code', { defaultValue: 'Code' })}
                      </th>
                      <th>
                        {t('contracts.description', { defaultValue: 'Description' })}
                      </th>
                      <th className="text-right">
                        {t('contracts.qty', { defaultValue: 'Qty' })}
                      </th>
                      <th className="text-right">
                        {t('contracts.unit_rate', { defaultValue: 'Rate' })}
                      </th>
                      <th className="text-right">
                        {t('contracts.total', { defaultValue: 'Total' })}
                      </th>
                      {linesEditable && <th />}
                    </tr>
                  </thead>
                  <tbody>
                    {(linesQ.data ?? []).map((l: ContractLine) => (
                      <SoVLineRow
                        key={l.id}
                        line={l}
                        contractId={contractId}
                        projectId={contract.project_id}
                        currency={contract.currency}
                        editable={linesEditable}
                        linkable={SOV_LINKABLE_STATUSES.includes(contract.status)}
                      />
                    ))}
                  </tbody>
                  {addingLine && (
                    <tfoot>
                      <tr>
                        <td>
                          <input
                            type="text"
                            placeholder={t('contracts.description', { defaultValue: 'Description' })}
                            value={newLine.description}
                            onChange={(e) => setNewLine((p) => ({ ...p, description: e.target.value }))}
                            className="oe-input-sm w-full"
                            autoFocus
                          />
                        </td>
                        <td colSpan={2}>
                          <div className="flex gap-1">
                            <input
                              type="number"
                              placeholder={t('contracts.qty', { defaultValue: 'Qty' })}
                              value={newLine.quantity}
                              onChange={(e) => setNewLine((p) => ({ ...p, quantity: e.target.value }))}
                              className="oe-input-sm w-20 text-right"
                            />
                            <input
                              type="text"
                              placeholder={t('boq.unit', { defaultValue: 'Unit' })}
                              value={newLine.unit}
                              onChange={(e) => setNewLine((p) => ({ ...p, unit: e.target.value }))}
                              className="oe-input-sm w-16"
                            />
                          </div>
                        </td>
                        <td>
                          <input
                            type="number"
                            placeholder={t('contracts.unit_rate', { defaultValue: 'Rate' })}
                            value={newLine.unit_rate}
                            onChange={(e) => setNewLine((p) => ({ ...p, unit_rate: e.target.value }))}
                            className="oe-input-sm w-24 text-right"
                          />
                        </td>
                        <td className="text-right" colSpan={linesEditable ? 2 : 1}>
                          <div className="flex gap-1 justify-end">
                            <Button size="sm" onClick={() => addLineMut.mutate()} loading={addLineMut.isPending}>
                              {t('common.save', { defaultValue: 'Save' })}
                            </Button>
                            <Button size="sm" variant="secondary" onClick={() => setAddingLine(false)}>
                              {t('common.cancel', { defaultValue: 'Cancel' })}
                            </Button>
                          </div>
                        </td>
                      </tr>
                    </tfoot>
                  )}
                </table>
              </div>
            )}
            {!linesEditable && (linesQ.data ?? []).length > 0 && (
              <p
                className="mt-2 text-xs text-content-tertiary"
                data-testid="sov-lines-locked"
              >
                {sovLockedText(t)}
              </p>
            )}
            {/* On a draft the signed-contract sentence would be false, so a
                billed line gets its own reason. */}
            {linesEditable && someLineBilled && (
              <p
                className="mt-2 text-xs text-content-tertiary"
                data-testid="sov-lines-billed"
              >
                {sovBilledLockedText(t)}
              </p>
            )}
            <SovReconcilePanel contractId={contractId} />
            <SovBreakdownPanel contractId={contractId} projectId={contract.project_id} />
          </Card>

          {/* Retention ledger - real per-currency/direction rollup pulled from
              the finance ledger (project-wide), replacing the former single
              retention_held scalar. */}
          <Card padding="sm">
            <div className="mb-2 flex items-center justify-between gap-2">
              <p className="oe-overline">
                {t('contracts.retention_ledger', { defaultValue: 'Retention ledger' })}
              </p>
              <span className="text-2xs text-content-tertiary">
                {t('contracts.retention_ledger_project_scope', {
                  defaultValue: 'Across this project',
                })}
              </span>
            </div>
            {retentionQ.isError ? (
              <p className="py-2 text-sm text-content-tertiary">
                {t('contracts.retention_ledger_unavailable', {
                  defaultValue: 'Retention ledger is unavailable right now.',
                })}
              </p>
            ) : !retentionQ.data ? (
              <p className="py-2 text-sm text-content-tertiary">
                {t('common.loading', { defaultValue: 'Loading...' })}
              </p>
            ) : retentionQ.data.totals.length === 0 ? (
              <p className="py-2 text-sm text-content-tertiary">
                {t('finance.retention_empty_desc', {
                  defaultValue: 'No invoice retention or payment withholding has been recorded on this project yet. Retainage appears here once invoices carry a retention amount or payments hold back a withholding.',
                })}
              </p>
            ) : (
              <div className="space-y-1">
                <div className="grid grid-cols-[1fr_auto_auto] gap-x-4 text-2xs uppercase tracking-wide text-content-tertiary">
                  <span>{t('contracts.retention_scope_col', { defaultValue: 'Scope' })}</span>
                  <span className="text-right">
                    {t('contracts.held', { defaultValue: 'Held' })}
                  </span>
                  <span className="text-right">
                    {t('contracts.outstanding', { defaultValue: 'Outstanding' })}
                  </span>
                </div>
                {retentionQ.data.totals.map((row) => (
                  <div
                    key={`${row.currency_code}-${row.direction}`}
                    className="grid grid-cols-[1fr_auto_auto] items-center gap-x-4 text-sm"
                  >
                    <span className="truncate text-content-secondary">
                      {retentionDirectionLabel(t, row.direction)}
                      <span className="ml-1.5 font-mono text-2xs text-content-tertiary">
                        {row.currency_code}
                      </span>
                    </span>
                    <span className="text-right tabular-nums text-content-primary">
                      <MoneyDisplay
                        amount={row.held_to_date}
                        currency={row.currency_code || undefined}
                      />
                    </span>
                    <span className="text-right font-medium tabular-nums text-content-primary">
                      <MoneyDisplay
                        amount={row.outstanding}
                        currency={row.currency_code || undefined}
                      />
                    </span>
                  </div>
                ))}
              </div>
            )}
            <div className="mt-3 border-t border-border-light pt-2">
              <Field
                label={t('contracts.release_event_short', { defaultValue: 'Release on' })}
                value={retentionEventLabel(t, contract.retention_release_event)}
              />
            </div>
          </Card>

          {/* Claim history */}
          <Card padding="sm">
            <p className="oe-overline mb-2">
              {t('contracts.claim_history', { defaultValue: 'Claim history' })}
              {/* The count beside the heading names the whole claim
                  history rather than the rows on this page. It is read
                  as "how many claims have there been", and the page
                  length answers a question nobody asked. */}
              <span className="ml-2 text-content-tertiary normal-case">
                ({claimsQ.data?.total ?? 0})
              </span>
            </p>
            {(claimsQ.data?.items ?? []).length === 0 ? (
              <p className="text-sm text-content-tertiary py-2">
                {t('contracts.no_claims_yet', {
                  defaultValue: 'No progress claims yet.',
                })}
              </p>
            ) : (
              <ul className="space-y-1 text-sm">
                {(claimsQ.data?.items ?? []).map((c) => (
                  <li
                    key={c.id}
                    className="flex items-center justify-between border-b border-border-light py-1 last:border-0"
                  >
                    <span className="font-mono text-xs text-content-secondary">
                      {c.claim_number}
                    </span>
                    <Badge variant={CLAIM_STATUS_VARIANT[c.status]} dot icon={STATUS_ICON[c.status]}>
                      {claimStatusLabel(t, c.status)}
                    </Badge>
                    <span className="text-right">
                      <MoneyDisplay
                        amount={toNum(c.net_due)}
                        currency={c.currency || undefined}
                      />
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {claimsQ.data && (
              <TruncationNotice page={claimsQ.data} className="mt-2" />
            )}
          </Card>

          {/* Gainshare (only for GMP) */}
          {contract.contract_type === 'gmp' && (
            <Card padding="sm">
              <p className="oe-overline mb-2">
                {t('contracts.gainshare', { defaultValue: 'Gainshare config' })}
              </p>
              <p className="text-sm text-content-secondary">
                {t('contracts.gainshare_hint', {
                  defaultValue:
                    'GMP contract, configure target cost, GMP cap and savings split via the API.',
                })}
              </p>
              {dashQ.data?.gainshare_estimate !== null &&
                dashQ.data?.gainshare_estimate !== undefined && (
                  <p className="mt-2 text-sm">
                    {t('contracts.gainshare_estimate', {
                      defaultValue: 'Estimated gainshare',
                    })}
                    :{' '}
                    <strong>
                      <MoneyDisplay
                        amount={toNum(dashQ.data.gainshare_estimate)}
                        currency={contract.currency || undefined}
                      />
                    </strong>
                  </p>
                )}
            </Card>
          )}

          {/* The bonds, guarantees and insurance themselves, immediately above
              the coverage tile that counts them. The summary was the only thing
              on this screen for a while, which meant an expiring bond could be
              read as a number and never opened. */}
          <ContractSecuritiesPanel
            contractId={contractId}
            currency={contract.currency}
          />

          {contract.counterparty_type === 'client' && (
            <ContractSealCard projectId={contract.project_id} contractId={contractId} />
          )}

          {/* Retention, and the way it goes back. It sits under the bonds
              because a release at substantial completion regularly needs the
              surety's consent, which is a row in the register above. */}
          <RetentionReleasePanel
            contractId={contractId}
            currency={contract.currency}
            contractStatus={contract.status}
          />

          <ContractCompletionPanel contractId={contractId} />

          {/* The instalments the client pays and the schedule milestones they
              wait for. Above the analytics because it is something people
              edit and act on (a reached line raises its claim here), not a
              read-out. */}
          <PaymentPlanPanel
            contractId={contractId}
            projectId={contract.project_id}
            currency={contract.currency}
          />

          {/* Analytics & close-out — four read-only endpoints surfaced as
              stacked panels (SoV status, completeness, EOT exposure, final-
              account checklist). Each owns its query so one slow/forbidden
              endpoint never blocks the others. */}
          <ContractAnalyticsPanels
            contractId={contractId}
            currency={contract.currency}
          />
        </div>
      </div>

      {/* Compliance gate (Item #27) — runs the project rule packs before
          allowing the draft → active signature. Rendered via a portal so it
          stacks above the detail drawer. */}
      {contractLayout.drawer}
      {gateOpen && (
        <ComplianceGate
          contractId={contractId}
          contractCode={contract.code}
          onSigned={() => {
            setGateOpen(false);
            invalidate();
          }}
          onClose={() => setGateOpen(false)}
        />
      )}

      {/* The message names the children because the delete cascades to every
          one of them. On a draft that is what the user wants, and saying so is
          what makes the confirmation worth reading. */}
      <ConfirmDialog
        open={deleteOpen}
        onConfirm={() => deleteMut.mutate()}
        onCancel={() => setDeleteOpen(false)}
        title={t('contracts.delete_title', { defaultValue: 'Delete draft contract' })}
        message={t('contracts.delete_message', {
          defaultValue:
            'This removes the draft and everything held under it, including its lines, variations, progress claims and retention. Only a draft can be deleted. A contract that has been signed is closed or terminated instead. This action cannot be undone.',
        })}
        confirmLabel={t('contracts.delete', { defaultValue: 'Delete' })}
        cancelLabel={t('common.cancel', { defaultValue: 'Cancel' })}
        variant="danger"
        loading={deleteMut.isPending}
      />
    </SideDrawer>
  );
}

function KPI({ label, value }: { label: React.ReactNode; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-border-light bg-surface-secondary px-3 py-2">
      <p className="text-2xs uppercase tracking-wide text-content-tertiary">
        {label}
      </p>
      <p className="mt-0.5 text-sm font-semibold text-content-primary">
        {value}
      </p>
    </div>
  );
}

function Field({ label, value }: { label: React.ReactNode; value: React.ReactNode }) {
  return (
    <div>
      <p className="text-xs uppercase tracking-wide text-content-tertiary">
        {label}
      </p>
      <p className="mt-0.5 text-sm text-content-primary">{value}</p>
    </div>
  );
}

/* ─── Create modal ───
   Exported for the currency test; the page renders it directly. */

/** The payment-term fields of the create form, the same names the server's country defaults use. */
type PaymentTermField = CountryDefaultField;

/** The release select's value for a country default no preset describes. */
const DEFAULT_SPLIT_OPTION = '__country_default__';

export function CreateContractModal({
  projectId,
  defaultCurrency,
  onClose,
}: {
  projectId: string;
  /** The project's own currency. Empty when the project does not name one,
   *  and then the field starts empty and the server decides. */
  defaultCurrency?: string;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [busy, setBusy] = useState(false);

  const [form, setForm] = useState({
    code: '',
    title: '',
    contract_type: 'lump_sum' as ContractType,
    counterparty_type: 'subcontractor' as CounterpartyType,
    total_value: '0',
    // The project's currency, not a guess. A contract seeded in the wrong one
    // carries it to every claim raised on it and on to the certificate, where
    // the figures are the contract's and the sign is not. Empty when the
    // project names none, and then the server decides.
    currency: defaultCurrency ?? '',
    start_date: todayLocalISO(),
    end_date: '',
    template_code: '',
  });

  // Payment terms start from the usual figures of the project's country and
  // stay editable. Only what the person changes is sent: a figure left as the
  // country filled it is left out, so the server fills it the same way and
  // the contract records that it was the country's default rather than
  // claiming the person typed it. A project whose country has no usual terms
  // gets empty fields, never another country's figures.
  const defaultsQ = useContractCountryDefaults(projectId, form.counterparty_type);
  const defaults = defaultsQ.data;
  const knownDefaults = defaults?.has_defaults ? defaults : null;
  const prefill = useMemo<Record<PaymentTermField, string>>(() => {
    const v: ContractCountryDefaults['values'] = knownDefaults?.values ?? {};
    const split = v.retention_release_split ?? null;
    return {
      retention_percent: v.retention_percent ?? '',
      retention_cap_percent: v.retention_cap_percent ?? '',
      retention_release_split: splitPresetId(split) ?? (split ? DEFAULT_SPLIT_OPTION : ''),
      payment_period_days: v.payment_period_days != null ? String(v.payment_period_days) : '',
      valuation_interval: v.valuation_interval ?? '',
      certificate_name: v.certificate_name ?? '',
    };
  }, [knownDefaults]);
  const [terms, setTerms] = useState<Record<PaymentTermField, string>>({
    retention_percent: '',
    retention_cap_percent: '',
    retention_release_split: '',
    payment_period_days: '',
    valuation_interval: '',
    certificate_name: '',
  });
  const [touched, setTouched] = useState<ReadonlySet<PaymentTermField>>(() => new Set());
  const termValue = (field: PaymentTermField): string =>
    touched.has(field) ? terms[field] : prefill[field];
  const setTerm = (field: PaymentTermField, value: string) => {
    setTerms((prev) => ({ ...prev, [field]: value }));
    setTouched((prev) => new Set(prev).add(field));
  };
  const defaultHint = (field: PaymentTermField) =>
    knownDefaults && !touched.has(field) && prefill[field] !== '' ? (
      <DefaultHint
        field={field}
        country={knownDefaults.country_code}
        source={knownDefaults.sources[field]}
      />
    ) : null;
  const defaultSplit = knownDefaults?.values.retention_release_split ?? null;

  // Only paper that can be drawn from is offered. An unpublished draft is
  // refused by the server, so listing it here would be an option that fails.
  const templatesQ = useQuery({
    queryKey: TEMPLATE_CATALOGUE_KEY,
    queryFn: listClauseTemplates,
    staleTime: 60 * 60 * 1000,
  });
  const pickableTemplates = (templatesQ.data ?? []).filter(
    (tpl) => tpl.status === 'published',
  );

  const submit = async () => {
    if (!form.code.trim()) {
      addToast({
        type: 'error',
        title: t('contracts.code_required', { defaultValue: 'Code is required' }),
      });
      return;
    }
    // With no usual figure for the country the rate has to come from the
    // person: the server would otherwise fall back to a platform figure that
    // is nobody's law. While the defaults are still loading, or could not be
    // read, an empty field is left to the server, which applies the same
    // table this form would have shown.
    if (defaultsQ.isSuccess && termValue('retention_percent').trim() === '') {
      addToast({
        type: 'error',
        title: t('contracts.payment_terms.retention_required', {
          defaultValue: 'Enter the retention this contract states (0 if none).',
        }),
      });
      return;
    }
    const payload: ContractCreatePayload = {
      project_id: projectId,
      code: form.code.trim(),
      title: form.title.trim(),
      contract_type: form.contract_type,
      counterparty_type: form.counterparty_type,
      total_value: Number(form.total_value) || 0,
      currency: form.currency.trim().toUpperCase() || undefined,
      start_date: form.start_date || null,
      end_date: form.end_date || null,
      template_code: form.template_code || null,
    };
    const retention = termValue('retention_percent').trim();
    if (touched.has('retention_percent') && retention !== '') {
      payload.retention_percent = Number(retention) || 0;
    }
    if (touched.has('retention_cap_percent')) {
      const cap = terms.retention_cap_percent.trim();
      payload.retention_cap_percent = cap === '' ? null : Number(cap);
    }
    if (touched.has('retention_release_split')) {
      const choice = terms.retention_release_split;
      payload.retention_release_split =
        choice === DEFAULT_SPLIT_OPTION
          ? defaultSplit
          : (RELEASE_SPLIT_PRESETS.find((p) => p.id === choice)?.split ?? null);
    }
    if (touched.has('payment_period_days')) {
      const days = terms.payment_period_days.trim();
      payload.payment_period_days = days === '' ? null : Math.round(Number(days));
    }
    if (touched.has('valuation_interval')) {
      payload.valuation_interval = (terms.valuation_interval || null) as ValuationInterval | null;
    }
    if (touched.has('certificate_name')) {
      payload.certificate_name = terms.certificate_name.trim() || null;
    }
    setBusy(true);
    try {
      await createContract(payload);
      addToast({
        type: 'success',
        title: t('contracts.created_ok', { defaultValue: 'Contract created' }),
      });
      qc.invalidateQueries({ queryKey: ['contracts', 'list'] });
      onClose();
    } catch (err) {
      addToast({ type: 'error', title: getErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('contracts.new_contract', { defaultValue: 'New Contract' })}
      size="xl"
      busy={busy}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            onClick={submit}
            loading={busy}
            icon={busy ? <Loader2 size={14} /> : <Plus size={14} />}
          >
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <WideModalSection
        title={t('contracts.section_basic', { defaultValue: 'Basic info' })}
        columns={2}
      >
        <WideModalField
          label={t('contracts.code', { defaultValue: 'Code' })}
          required
        >
          <input
            value={form.code}
            onChange={(e) => setForm({ ...form, code: e.target.value })}
            className={`oe-input ${inputCls}`}
            placeholder="C-2026-001"
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.title_col', { defaultValue: 'Title' })}
        >
          <input
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
        <WideModalField label={t('contracts.type', { defaultValue: 'Type' })}>
          <select
            value={form.contract_type}
            onChange={(e) =>
              setForm({ ...form, contract_type: e.target.value as ContractType })
            }
            className={`oe-select ${inputCls}`}
          >
            {CONTRACT_TYPES.map((tp) => (
              <option key={tp} value={tp}>
                {t(`contracts.type_${tp}`, {
                  defaultValue: CONTRACTS_TYPE_LABELS[tp] ?? (tp === 'tm' ? 'T&M' : tp.replace(/_/g, ' ')),
                })}
              </option>
            ))}
          </select>
        </WideModalField>
        <WideModalField
          label={t('contracts.counterparty', { defaultValue: 'Counterparty' })}
        >
          <select
            value={form.counterparty_type}
            onChange={(e) =>
              setForm({
                ...form,
                counterparty_type: e.target.value as CounterpartyType,
              })
            }
            className={`oe-select ${inputCls}`}
          >
            <option value="client">
              {t('contracts.cp_client', { defaultValue: 'Client' })}
            </option>
            <option value="subcontractor">
              {t('contracts.cp_subcontractor', {
                defaultValue: 'Subcontractor',
              })}
            </option>
          </select>
        </WideModalField>
        <WideModalField
          label={t('contracts.tpl_drawn_from', {
            defaultValue: 'Drawn from clause template',
          })}
          span={2}
          hint={t('contracts.tpl_drawn_from_hint', {
            defaultValue:
              'Optional. The contract records the exact version, so it keeps naming this paper after a later version is published.',
          })}
        >
          <select
            value={form.template_code}
            onChange={(e) => setForm({ ...form, template_code: e.target.value })}
            className={`oe-select ${inputCls}`}
          >
            <option value="">
              {t('contracts.tpl_none', { defaultValue: 'No template' })}
            </option>
            {pickableTemplates.map((tpl) => (
              <option key={tpl.code} value={tpl.code}>
                {tpl.name}
                {tpl.version > 0 ? ` (v${tpl.version})` : ''}
              </option>
            ))}
          </select>
        </WideModalField>
      </WideModalSection>

      <WideModalSection
        title={t('contracts.section_value', { defaultValue: 'Value' })}
        columns={3}
      >
        <WideModalField label={t('contracts.value', { defaultValue: 'Value' })}>
          <input
            type="number"
            value={form.total_value}
            onChange={(e) => setForm({ ...form, total_value: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.currency', { defaultValue: 'Currency' })}
        >
          <input
            value={form.currency}
            onChange={(e) => setForm({ ...form, currency: e.target.value })}
            className={`oe-input ${inputCls}`}
            maxLength={3}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.retention_pct', { defaultValue: 'Retention %' })}
          required={defaultsQ.isSuccess && !knownDefaults}
        >
          <input
            type="number"
            step="0.1"
            min={0}
            max={100}
            value={termValue('retention_percent')}
            onChange={(e) => setTerm('retention_percent', e.target.value)}
            // Select the prefilled figure on focus so typing replaces it;
            // typing 5 over a 5 used to append and read 55.
            onFocus={(e) => e.currentTarget.select()}
            data-testid="contract-retention"
            className={`oe-input ${inputCls}`}
          />
          {defaultHint('retention_percent')}
          {knownDefaults?.subdivision_missing ? (
            <p className="mt-1 text-xs text-semantic-warning" data-testid="contract-subdivision-missing">
              {t('contracts.payment_terms.subdivision_missing', {
                defaultValue:
                  'Holdback and its release period are set by the province. Record the province in the project settings to use its figures; until then the national default is shown.',
              })}{' '}
              <Link to={`/projects/${projectId}/settings`} className="underline">
                {t('contracts.payment_terms.subdivision_missing_action', {
                  defaultValue: 'Open project settings',
                })}
              </Link>
            </p>
          ) : null}
        </WideModalField>
      </WideModalSection>

      <WideModalSection
        title={t('contracts.payment_terms.section', { defaultValue: 'Payment terms' })}
        columns={3}
      >
        <WideModalField span={3}>
          <p className="text-xs text-content-secondary" data-testid="country-defaults-status">
            {defaultsQ.isError
              ? t('contracts.payment_terms.defaults_unavailable', {
                  defaultValue:
                    "The usual terms for this project's country could not be loaded. Anything left blank is filled by the server from them.",
                })
              : defaultsQ.isPending
                ? t('contracts.payment_terms.defaults_loading', {
                    defaultValue: "Looking up the usual terms for this project's country",
                  })
                : knownDefaults
                  ? t('contracts.payment_terms.defaults_loaded', {
                      defaultValue:
                        'Pre-filled with the usual terms for {{country}}. Every figure can be changed.',
                      // The form qualifies the country, it is not a second
                      // item of a list: "United Kingdom (JCT 2016 / NEC4)".
                      country: knownDefaults.standard_form
                        ? `${countryName(knownDefaults.country_code, i18n.language)} (${knownDefaults.standard_form})`
                        : countryName(knownDefaults.country_code, i18n.language),
                    })
                  : defaults?.country_code
                    ? t('contracts.payment_terms.no_defaults', {
                        defaultValue:
                          'No usual payment terms are on file for {{country}}. Enter the figures the contract states.',
                        country: countryName(defaults.country_code, i18n.language),
                      })
                    : t('contracts.payment_terms.no_country', {
                        defaultValue:
                          'This project names no country, so nothing is pre-filled. Enter the figures the contract states.',
                      })}
          </p>
        </WideModalField>
        <WideModalField
          label={t('contracts.payment_terms.retention_cap', {
            defaultValue: 'Retention cap (% of contract sum)',
          })}
        >
          <input
            type="number"
            step="0.1"
            min={0}
            max={100}
            value={termValue('retention_cap_percent')}
            onChange={(e) => setTerm('retention_cap_percent', e.target.value)}
            placeholder={t('contracts.payment_terms.no_cap', { defaultValue: 'No cap' })}
            data-testid="contract-retention-cap"
            className={`oe-input ${inputCls}`}
          />
          {defaultHint('retention_cap_percent')}
        </WideModalField>
        <WideModalField
          label={t('contracts.payment_terms.payment_period_days', {
            defaultValue: 'Payment period (days)',
          })}
        >
          <input
            type="number"
            step="1"
            min={0}
            max={365}
            value={termValue('payment_period_days')}
            onChange={(e) => setTerm('payment_period_days', e.target.value)}
            data-testid="contract-payment-days"
            className={`oe-input ${inputCls}`}
          />
          {defaultHint('payment_period_days')}
        </WideModalField>
        <WideModalField
          label={t('contracts.payment_terms.valuation_interval', {
            defaultValue: 'Valuation interval',
          })}
        >
          <select
            value={termValue('valuation_interval')}
            onChange={(e) => setTerm('valuation_interval', e.target.value)}
            data-testid="contract-valuation-interval"
            className={`oe-select ${inputCls}`}
          >
            <option value="">
              {t('contracts.payment_terms.not_stated', { defaultValue: 'Not stated' })}
            </option>
            {VALUATION_INTERVALS.map((interval) => (
              <option key={interval} value={interval}>
                {valuationIntervalLabel(t, interval)}
              </option>
            ))}
          </select>
          {defaultHint('valuation_interval')}
        </WideModalField>
        <WideModalField
          label={t('contracts.payment_terms.release_split', {
            defaultValue: 'Retention release',
          })}
          span={2}
        >
          <select
            value={termValue('retention_release_split')}
            onChange={(e) => setTerm('retention_release_split', e.target.value)}
            data-testid="contract-release-split"
            className={`oe-select ${inputCls}`}
          >
            <option value="">
              {t('contracts.payment_terms.not_stated', { defaultValue: 'Not stated' })}
            </option>
            {defaultSplit && splitPresetId(defaultSplit) === null && (
              <option value={DEFAULT_SPLIT_OPTION}>{releaseSplitText(t, defaultSplit)}</option>
            )}
            {RELEASE_SPLIT_PRESETS.map((preset) => (
              <option key={preset.id} value={preset.id}>
                {releaseSplitText(t, preset.split)}
              </option>
            ))}
          </select>
          {defaultHint('retention_release_split')}
          {knownDefaults?.release_period ? (
            <p
              className="mt-1 text-xs text-content-tertiary"
              title={[
                knownDefaults.release_period.reference,
                knownDefaults.release_period.note_key
                  ? t(knownDefaults.release_period.note_key, {
                      defaultValue: knownDefaults.release_period.note,
                    })
                  : knownDefaults.release_period.note,
              ]
                .filter(Boolean)
                .join(' · ')}
            >
              {knownDefaults.release_period.value != null
                ? t('contracts.payment_terms.release_period_days', {
                    defaultValue: 'Released {{days}} days after the release event if no lien is filed ({{region}})',
                    days: knownDefaults.release_period.value,
                    region: knownDefaults.subdivision_code ?? '',
                  })
                : t(knownDefaults.release_period.note_key ?? '', {
                    defaultValue: knownDefaults.release_period.note,
                  })}
            </p>
          ) : null}
        </WideModalField>
        <WideModalField
          label={t('contracts.payment_terms.certificate_name', {
            defaultValue: 'Interim certificate',
          })}
        >
          <input
            value={termValue('certificate_name')}
            onChange={(e) => setTerm('certificate_name', e.target.value)}
            maxLength={200}
            data-testid="contract-certificate-name"
            className={`oe-input ${inputCls}`}
          />
          {defaultHint('certificate_name')}
        </WideModalField>
      </WideModalSection>

      <WideModalSection
        title={t('contracts.section_schedule', { defaultValue: 'Schedule' })}
        columns={2}
      >
        <WideModalField
          label={t('contracts.start_date', { defaultValue: 'Start' })}
        >
          <input
            type="date"
            value={form.start_date}
            onChange={(e) => setForm({ ...form, start_date: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.end_date', { defaultValue: 'End' })}
        >
          <input
            type="date"
            value={form.end_date}
            onChange={(e) => setForm({ ...form, end_date: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
      </WideModalSection>
    </WideModal>
  );
}

/* ─── New claim modal ───
   Exported for the currency test; the page renders it directly. */

export function NewClaimModal({
  contracts,
  defaultContractId,
  onClose,
  onCreated,
}: {
  contracts: ContractItem[];
  defaultContractId: string;
  onClose: () => void;
  /** Called with the contract the claim was raised against, once its list is loaded. */
  onCreated?: (contractId: string) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [busy, setBusy] = useState(false);

  // `defaultContractId` is the most-recent contract regardless of status, but
  // claims can only be raised against an ACTIVE contract — and the <select>
  // below only renders active contracts. Seed the form with the default only
  // when it is actually one of the rendered options, otherwise fall back to the
  // first active contract so the select never starts on a blank/mismatched id.
  const initialContractId =
    contracts.find((c) => c.id === defaultContractId)?.id ??
    contracts[0]?.id ??
    '';

  const [form, setForm] = useState({
    contract_id: initialContractId,
    claim_number: '',
    period_start: todayLocalISO(),
    period_end: todayLocalISO(),
    // Empty means "whatever the contract is in". A claim is billed against
    // one contract and certified in that contract's money, so a seeded
    // currency that disagrees with the selected contract prints the
    // contract's figures under the wrong sign.
    currency: '',
  });

  const selectedContract = contracts.find((c) => c.id === form.contract_id);
  // What the field shows, and what is sent: the typed value if there is one,
  // otherwise the contract's. Neither, and the server picks.
  const currency = form.currency || selectedContract?.currency || '';

  const submit = async () => {
    if (!form.contract_id) {
      addToast({
        type: 'error',
        title: t('contracts.contract_required', {
          defaultValue: 'Contract is required',
        }),
      });
      return;
    }
    setBusy(true);
    try {
      await createProgressClaim({
        contract_id: form.contract_id,
        claim_number: form.claim_number || null,
        period_start: form.period_start || null,
        period_end: form.period_end || null,
        currency: currency.trim().toUpperCase() || undefined,
      });
      addToast({
        type: 'success',
        title: t('contracts.claim_created', { defaultValue: 'Claim created' }),
      });
      // The list is read before the dialog closes, and for the contract the
      // claim was raised against. Closing on an unawaited invalidation showed
      // the list it already held, empty on a first claim, until the refetch
      // landed; and the list could be showing another contract altogether,
      // because the dialog offers active contracts only while the list
      // defaults to the first contract of any status.
      await qc.invalidateQueries({ queryKey: ['contracts', 'claims'] });
      await qc.fetchQuery(claimsListQuery(form.contract_id));
      onCreated?.(form.contract_id);
      onClose();
    } catch (err) {
      addToast({ type: 'error', title: getErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('contracts.new_claim', { defaultValue: 'New Progress Claim' })}
      size="lg"
      busy={busy}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            onClick={submit}
            loading={busy}
            icon={busy ? <Loader2 size={14} /> : <Plus size={14} />}
          >
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField
          label={t('contracts.contract', { defaultValue: 'Contract' })}
          required
          span={2}
        >
          <select
            value={form.contract_id}
            onChange={(e) => setForm({ ...form, contract_id: e.target.value })}
            className={`oe-select ${inputCls}`}
          >
            <option value="">
              — {t('common.select', { defaultValue: 'Select' })} —
            </option>
            {contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.title || ''}
              </option>
            ))}
          </select>
        </WideModalField>
        <WideModalField
          label={t('contracts.claim_number', { defaultValue: 'Claim number' })}
        >
          <input
            value={form.claim_number}
            onChange={(e) => setForm({ ...form, claim_number: e.target.value })}
            className={`oe-input ${inputCls}`}
            placeholder={t('contracts.auto', { defaultValue: 'auto' })}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.currency', { defaultValue: 'Currency' })}
        >
          <input
            value={currency}
            onChange={(e) => setForm({ ...form, currency: e.target.value })}
            className={`oe-input ${inputCls}`}
            maxLength={3}
            data-testid="claim-currency"
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.period_start', { defaultValue: 'Period start' })}
        >
          <input
            type="date"
            value={form.period_start}
            onChange={(e) => setForm({ ...form, period_start: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.period_end', { defaultValue: 'Period end' })}
        >
          <input
            type="date"
            value={form.period_end}
            onChange={(e) => setForm({ ...form, period_end: e.target.value })}
            className={`oe-input ${inputCls}`}
          />
        </WideModalField>
      </WideModalSection>
    </WideModal>
  );
}
