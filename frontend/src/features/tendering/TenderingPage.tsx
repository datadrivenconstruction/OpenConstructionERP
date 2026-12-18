// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useMemo, useCallback, useEffect, useRef, Fragment, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Package,
  Plus,
  ChevronDown,
  ChevronRight,
  Send,
  Award,
  BarChart3,
  Clock,
  Mail,
  Building2,
  ArrowUpRight,
  ArrowDownRight,
  Minus,
  Download,
  FileText,
  PenLine,
  AlertTriangle,
  ArrowRight,
  Users,
  Check,
  Search,
  Loader2,
  Trash2,
  Inbox,
  Network,
  XCircle,
  CheckCircle2,
  Table2,
  Gavel,
  ShoppingCart,
  Upload,
  Scale,
  Timer,
  Link2,
  Ban,
} from 'lucide-react';
import { Button, Card, Badge, EmptyState, RecoveryCard, DismissibleInfo, IntroRichText, SkeletonTable, Breadcrumb, ConfirmDialog, ModuleGuideButton, CollapsibleSection } from '@/shared/ui';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import { useModuleStore } from '@/stores/useModuleStore';
import { PageHeader } from '@/shared/ui/PageHeader';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import {
  WideModal,
  WideModalSection,
  WideModalField,
} from '@/shared/ui/WideModal';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { apiGet, apiPost, apiPatch, getAuthToken, triggerDownload } from '@/shared/lib/api';
import { fetchProjectList } from '@/shared/lib/projectList';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { BidComparisonChart, SectionComparisonChart } from './BidComparisonChart';
import { BidderRadiusBar, BidderRowMeta, applyBidderSearch, useBidderFilter } from './BidderRadiusBar';
import { getBidCarbon } from '@/features/carbon/lifecycleApi';
import { kgToTonnes } from '@/features/carbon/lifecycle';
import { AddendumList } from './AddendumList';
import { ClarificationsPanel } from './ClarificationsPanel';
import { bidComplianceChips } from './bidCompliance';
import { AwardRecordPanel } from './AwardRecordPanel';
import { AwardTermsPanel } from './AwardTermsPanel';
import { BidLinkCell, InvitationSummary, bidInvitationsQueryKey } from './BidLinkCell';
import { BidPortalMarks } from './BidPortalMarks';
import { RecipientImportDialog } from './RecipientImportDialog';
import { BidIntegrityButton, SealedBidMark, SealedEmptyState, SealedTenderPanel, isSealedNotOpened } from './SealedTenderPanel';
import type { SealedInfo, SubmissionMode } from './api';
import { X84ImportDialog } from './X84ImportDialog';
import { LetterEditDialog } from '@/features/letter-templates';
import { LevelingMatrix } from './LevelingMatrix';
import { PriceMirrorTable } from './PriceMirrorTable';
import { ProcurementPlanPanel } from './ProcurementPlanPanel';
import { cellRate, classifyCell, pricedRates, recommend, unpricedLineCount } from './analysis';
import { localizedUnitCode } from '@/shared/lib/unitLabels';
import { awardPreview, awardPreviewMessage, awardRatesMessage, type AwardResult } from './awardRates';
import { tenderingGuide } from './tenderingGuide';
import {
  listRecipients,
  addRecipient,
  removeRecipient,
  distributePackage,
  getPackageScope,
  deletePackage,
  cancelPackage,
  sealedErrorCode,
  type Recipient,
  type DistributeResponse,
} from './api';
import { PackageContentsPanel } from './PackageContentsPanel';
import { ExchangePanel } from './ExchangePanel';
import { PriceRoundPanel } from './PriceRoundPanel';
import { refreshBidViews } from './bidQueries';
import { ComparisonSummary, SearchBox, SectionPicker, sectionLabel } from './ComparisonControls';
import { chartFigures, cheapestBidIds, comparableBidIds, filterRows, scopeTotals, sectionOptions, sectionSubtotals } from './comparisonView';
import { PackageHeaderCard } from './PackageHeaderCard';
import { AwardFollowUpPanel } from './AwardFollowUpPanel';
import { BuyerPricesDialog } from './BuyerPricesDialog';
import { createBidLinkForBid } from './bidInvitations';
import { fmtList, fmtPercent, formatDateValue } from '@/shared/lib/formatters';
import {
  listSubcontractors,
  type Subcontractor,
  type PrequalStatus,
} from '@/features/subcontractors/api';
import { InsightsPanel, InsightsToggleButton, useModuleInsights } from '@/features/insights';
import { buildTenderingInsights } from './tenderingInsights';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { formatCurrency as formatMoney } from '@/shared/lib/money';
import { RelatedRecordLink, RelatedRecordStrip } from '@/shared/ui/RelatedRecordLink';
import { useAwardOutcome } from '@/shared/hooks/useAwardOutcome';
import { contractDeepLink } from '@/shared/lib/changeChainLinks';
import { bidPackageDeepLink, boqDeepLink, PROCUREMENT_LINK, RFQ_LINK } from '@/shared/lib/awardChainLinks';
import { listPackages as listBidPackages } from '@/features/bid-management/api';
import { VideoHint } from '@/features/videos/VideoHint';
import { designRecordName } from '@/shared/lib/designRecordName';

// English fallbacks for the computed `tendering.prequal_*` keys. The default used to be
// the raw value, so until the key lands in a locale the screen shows the bare
// enum token to every reader, English included. Unknown values still fall
// through to the previous default.
const TENDERING_PREQUAL_LABELS: Record<string, string> = {
  pending: 'Pending', approved: 'Approved', suspended: 'Suspended', rejected: 'Rejected'
};


/* ── Types ─────────────────────────────────────────────────────────────── */

interface Project {
  id: string;
  name: string;
  description: string;
  currency: string;
}

interface BOQ {
  id: string;
  project_id: string;
  name: string;
  description: string;
  status: string;
}

interface BidData {
  id: string;
  package_id: string;
  company_name: string;
  contact_email: string;
  total_amount: string;
  currency: string;
  submitted_at: string | null;
  status: string;
  notes: string;
  line_items: LineItem[];
  /** True while the bid's content is hidden until a sealed opening. */
  sealed?: boolean;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

interface LineItem {
  position_id?: string;
  description: string;
  unit: string;
  quantity: number;
  unit_rate: number;
  total: number;
}

interface TenderPackage {
  id: string;
  project_id: string;
  boq_id: string;
  name: string;
  description: string;
  status: string;
  deadline: string | null;
  metadata: Record<string, unknown>;
  bid_count: number;
  submission_mode?: SubmissionMode;
  sealed?: SealedInfo | null;
  created_at: string;
  updated_at: string;
}

interface PackageWithBids extends TenderPackage {
  bids: BidData[];
}

interface BidComparisonRow {
  position_id: string | null;
  /** Top-level bill section of the line; empty above any heading. */
  section_id?: string;
  section_ordinal?: string;
  section_title?: string;
  provis?: string;
  /** The bill's position number. */
  ordinal?: string;
  description: string;
  unit: string;
  budget_quantity: number;
  budget_rate: number;
  budget_total: number;
  bids: {
    company_name: string;
    bid_id: string;
    /** Null when the bidder gave no price for the line. */
    unit_rate: number | null;
    total: number | null;
    deviation_pct: number;
    /** False when the bid has no price for the line. */
    priced?: boolean;
  }[];
}

interface BidComparison {
  package_id: string;
  package_name: string;
  bid_count: number;
  bid_companies: string[];
  budget_total: number;
  /** Sum of the package's lines; ``budget_total`` is the override when one is set. */
  budget_computed?: number | string;
  budget_override?: number | string | null;
  rows: BidComparisonRow[];
  bid_totals: {
    bid_id: string;
    company_name: string;
    total: number;
    currency: string;
    deviation_pct: number;
    status: string;
    /** Lines this bid priced, of ``total_lines`` (section headers not counted). */
    matched_lines?: number;
    total_lines?: number;
    /** Addenda compliance, reported by the backend once addenda exist. */
    boq_revision_no?: number | null;
    current_boq_revision?: number | null;
    revision_current?: boolean;
    missing_addenda?: number[];
    compliant?: boolean;
  }[];
  current_boq_revision?: number;
  published_addenda?: number;
}

/** Revision and missing-addendum chips under a bid total. */
function ComplianceChips({ bid }: { bid: Parameters<typeof bidComplianceChips>[0] }) {
  const { t } = useTranslation();
  const chips = bidComplianceChips(bid);
  if (chips.length === 0) return null;
  return (
    <span className="mt-1 flex flex-wrap justify-end gap-1" data-testid="bid-compliance">
      {chips.map((c) => (
        <Badge key={c.kind} variant={c.tone} size="sm">
          {c.kind === 'revision_stale'
            ? t('tendering.compliance.rev_stale', { defaultValue: 'Rev {{n}}', n: c.revision })
            : c.kind === 'missing_addenda'
              ? t('tendering.compliance.missing_addenda', {
                  defaultValue: 'Missing addendum {{list}}',
                  list: fmtList((c.missing ?? []).map(String)),
                })
              : t('tendering.compliance.compliant', { defaultValue: 'Compliant' })}
        </Badge>
      ))}
    </span>
  );
}

/* ── Helpers ───────────────────────────────────────────────────────────── */

const STATUS_COLORS: Record<string, 'neutral' | 'blue' | 'success' | 'warning' | 'error'> = {
  draft: 'neutral',
  issued: 'blue',
  collecting: 'blue',
  evaluating: 'warning',
  awarded: 'success',
  closed: 'neutral',
  pending: 'neutral',
  submitted: 'blue',
  accepted: 'success',
  rejected: 'error',
};

function formatCurrency(amount: number | string, currency?: string): string {
  // The strict-currency policy is unchanged and is the shared formatter's
  // policy too (task #217): a project priced in BRL/INR must never render its
  // tender amounts with a Euro sign, so an unknown code yields a plain grouped
  // number with no symbol rather than a substituted one.
  //
  // What is removed is the digit count. Both ends were pinned to zero against
  // a currency arriving as a variable, which posted every tender amount on
  // this page as a whole unit - the TOTAL row of the comparison table reading
  // "1.235 €" beneath rate cells written to two decimals. How many minor units
  // a currency has is a property of the currency, so the shared formatter
  // answers it; nothing here decides which currency gets how many.
  //
  // The unit-rate cells above that footer keep their own two decimals on
  // purpose. A rate is a derived working figure and a posted amount is not,
  // and that asymmetry is the one commit 8bbd6daf3 named as deliberate.
  return formatMoney(amount, currency);
}

function formatNumber(n: number, decimals: number = 2): string {
  return new Intl.NumberFormat(getNumberLocale(), {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(n);
}

function DeviationBadge({ pct }: { pct: number }) {
  if (Math.abs(pct) < 0.1) {
    return (
      <span className="inline-flex items-center gap-0.5 text-xs text-content-tertiary">
        <Minus size={10} /> 0%
      </span>
    );
  }
  if (pct < 0) {
    return (
      <span className="inline-flex items-center gap-0.5 text-xs font-medium text-semantic-success">
        <ArrowDownRight size={12} /> {fmtPercent(pct)}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-0.5 text-xs font-medium text-semantic-error">
      <ArrowUpRight size={12} /> +{fmtPercent(pct)}
    </span>
  );
}

function translateStatus(status: string, t: ReturnType<typeof useTranslation>['t']): string {
  const STATUS_I18N: Record<string, string> = {
    draft: t('tendering.status_draft', 'Draft'),
    issued: t('tendering.status_issued', 'Issued'),
    collecting: t('tendering.status_collecting', 'Collecting'),
    evaluating: t('tendering.status_evaluating', 'Evaluating'),
    awarded: t('tendering.status_awarded', 'Awarded'),
    closed: t('tendering.status_closed', 'Closed'),
    pending: t('tendering.status_pending', 'Pending'),
    submitted: t('tendering.status_submitted', 'Submitted'),
    accepted: t('tendering.status_accepted', 'Accepted'),
    rejected: t('tendering.status_rejected', 'Rejected'),
  };
  return STATUS_I18N[status] || status;
}

function formatDate(dateStr: string): string {
  try {
    // A package deadline is a plain calendar date; formatDateValue keeps it on
    // that day in every zone, where new Date() printed it a day early in Toronto.
    return formatDateValue(dateStr, { dateStyle: 'medium' });
  } catch {
    return dateStr;
  }
}

/* ── Subcontractor directory picker ───────────────────────────────────── */

// CONN-41: add a bid against a known subcontractor instead of retyping the
// company by hand. Resolves the firm's primary contact email and shows the
// prequalification status so you compare like for like.
interface SubcontractorContactLite {
  id: string;
  email: string | null;
  primary: boolean;
}

const PREQUAL_PICKER_VARIANT: Record<
  PrequalStatus,
  'neutral' | 'blue' | 'success' | 'warning' | 'error'
> = {
  pending: 'warning',
  approved: 'success',
  suspended: 'warning',
  rejected: 'error',
};

async function resolveSubcontractorEmail(subId: string): Promise<string> {
  const contacts = await apiGet<SubcontractorContactLite[]>(
    `/v1/subcontractors/subcontractors/${subId}/contacts`,
  ).catch(() => [] as SubcontractorContactLite[]);
  const primary = contacts.find((c) => c.primary && c.email);
  return (primary?.email || contacts.find((c) => c.email)?.email || '').trim();
}

function SubcontractorPickerModal({
  onPick,
  onClose,
  projectId,
}: {
  onPick: (sub: Subcontractor, email: string) => void;
  onClose: () => void;
  /** Enables the trade, radius and favourites filter around this project's site. */
  projectId?: string;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const bidder = useBidderFilter(projectId);
  const [resolvingId, setResolvingId] = useState<string | null>(null);

  const subsQ = useQuery({
    queryKey: ['tendering', 'subcontractor-directory'],
    queryFn: () => listSubcontractors({ active_only: true, limit: 200 }),
    staleTime: 60_000,
  });

  const rows = useMemo(() => {
    const items = subsQ.data?.items ?? [];
    const s = search.trim().toLowerCase();
    const narrowed = applyBidderSearch(items, bidder.state, bidder.search);
    if (!s) return narrowed;
    return narrowed.filter(
      (it) =>
        it.legal_name.toLowerCase().includes(s) ||
        (it.trade_name || '').toLowerCase().includes(s) ||
        it.trade_categories.some((c) => c.toLowerCase().includes(s)),
    );
  }, [subsQ.data, search, bidder.state, bidder.search]);

  const trades = useMemo(
    () => [...new Set((subsQ.data?.items ?? []).flatMap((it) => it.trade_categories))].sort(),
    [subsQ.data],
  );

  const pick = async (sub: Subcontractor) => {
    setResolvingId(sub.id);
    const email = await resolveSubcontractorEmail(sub.id);
    setResolvingId(null);
    onPick(sub, email);
    onClose();
  };

  const fieldCls =
    'h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm text-content-primary placeholder:text-content-tertiary transition-all focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('tendering.pick_sub_title', {
        defaultValue: 'Add bid from Subcontractor Directory',
      })}
      subtitle={t('tendering.pick_sub_subtitle', {
        defaultValue:
          'Pick a prequalified subcontractor. The prequalification status is shown so you compare like for like.',
      })}
      size="lg"
      footer={
        <Button variant="ghost" onClick={onClose}>
          {t('common.cancel', 'Cancel')}
        </Button>
      }
    >
      <div className="space-y-3">
        <div className="relative">
          <Search
            size={14}
            className="absolute left-3 top-1/2 -translate-y-1/2 text-content-tertiary"
          />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t('tendering.pick_sub_search', {
              defaultValue: 'Search subcontractors by name or trade…',
            })}
            className={`${fieldCls} pl-8`}
            autoFocus
          />
        </div>
        {projectId && (
          <BidderRadiusBar state={bidder.state} setState={bidder.setState} search={bidder.search} trades={trades} />
        )}
        {subsQ.isLoading ? (
          <SkeletonTable rows={5} columns={3} />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={<Users size={22} />}
            title={t('tendering.pick_sub_empty', {
              defaultValue: 'No subcontractors found',
            })}
            description={t('tendering.pick_sub_empty_desc', {
              defaultValue: 'Add subcontractors in the directory, then add their bids here.',
            })}
          />
        ) : (
          <div className="max-h-[420px] overflow-y-auto rounded-lg border border-border-light divide-y divide-border-light">
            {rows.map((sub) => (
              <button
                key={sub.id}
                type="button"
                onClick={() => pick(sub)}
                disabled={resolvingId !== null}
                className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left hover:bg-surface-secondary disabled:opacity-60"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-content-primary">
                    {sub.legal_name}
                  </span>
                  {sub.trade_categories.length > 0 && (
                    <span className="block truncate text-xs text-content-tertiary">
                      {fmtList(sub.trade_categories.slice(0, 3))}
                    </span>
                  )}
                </span>
                <Badge variant={PREQUAL_PICKER_VARIANT[sub.prequalification_status]} dot>
                  {t(`tendering.prequal_${sub.prequalification_status}`, {
                    defaultValue: TENDERING_PREQUAL_LABELS[sub.prequalification_status] ?? sub.prequalification_status,
                  })}
                </Badge>
                {projectId && <BidderRowMeta row={bidder.byId.get(sub.id)} trade={bidder.state.trade} />}
                {resolvingId === sub.id ? (
                  <Loader2 size={14} className="shrink-0 animate-spin text-content-tertiary" />
                ) : (
                  <Check size={14} className="shrink-0 text-content-tertiary" />
                )}
              </button>
            ))}
          </div>
        )}
        {/* The picker cannot page, so the only honest thing it can do about a
            yard bigger than one page is say so. The search box filters what
            arrived, not the register, which is exactly the state a reader
            reads as "this firm is not set up yet". */}
        {subsQ.data && <TruncationNotice page={subsQ.data} className="mt-2" />}
      </div>
    </WideModal>
  );
}

/* ── Select Dropdown ──────────────────────────────────────────────────── */

function SelectDropdown({
  value,
  onChange,
  options,
  placeholder,
}: {
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  placeholder: string;
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className={`h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm transition-all duration-normal ease-oe focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue hover:border-content-tertiary ${
        !value ? 'text-content-tertiary' : 'text-content-primary'
      }`}
    >
      <option value="">{placeholder}</option>
      {options.map((opt) => (
        <option key={opt.value} value={opt.value}>
          {opt.label}
        </option>
      ))}
    </select>
  );
}

/* ── Create Package Dialog ────────────────────────────────────────────── */

function CreatePackageDialog({
  projectId,
  boqs,
  onClose,
  onCreated,
}: {
  projectId: string;
  boqs: BOQ[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [boqId, setBoqId] = useState('');
  const [description, setDescription] = useState('');
  const [deadline, setDeadline] = useState('');

  const addToast = useToastStore((s) => s.addToast);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  const createMutation = useMutation({
    mutationFn: () =>
      apiPost<TenderPackage>('/v1/bid-management/tenders/main-contract/packages/', {
        project_id: projectId,
        boq_id: boqId,
        name,
        description,
        deadline: deadline || null,
      }),
    onSuccess: () => {
      onCreated();
      onClose();
      addToast({ type: 'success', title: t('toasts.package_created', { defaultValue: 'Tender package created' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const fieldCls =
    'h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm text-content-primary placeholder:text-content-tertiary transition-all focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('tendering.new_package', 'New Tender Package')}
      size="lg"
      busy={createMutation.isPending}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={createMutation.isPending}>
            {t('common.cancel', 'Cancel')}
          </Button>
          <Button
            variant="primary"
            disabled={!name.trim() || !boqId}
            loading={createMutation.isPending}
            onClick={() => createMutation.mutate()}
          >
            {t('tendering.create_package', 'Create Package')}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField
          label={t('tendering.package_name', 'Package Name')}
          required
          span={2}
        >
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('tendering.package_name_placeholder', 'e.g. Concrete Works Package')}
            className={fieldCls}
          />
        </WideModalField>
        <WideModalField label={t('tendering.source_boq', 'Source BOQ')} required>
          <SelectDropdown
            value={boqId}
            onChange={setBoqId}
            options={boqs.map((b) => ({ value: b.id, label: b.name }))}
            placeholder={t('tendering.select_boq', 'Select a BOQ...')}
          />
        </WideModalField>
        <WideModalField label={t('tendering.deadline', 'Deadline')}>
          <input
            type="date"
            value={deadline}
            onChange={(e) => setDeadline(e.target.value)}
            className={fieldCls}
          />
        </WideModalField>
        <WideModalField
          label={t('tendering.description', 'Description')}
          span={2}
        >
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            className="oe-textarea resize-none"
            placeholder={t('tendering.description_placeholder', 'Brief description of the package scope...')}
          />
        </WideModalField>
      </WideModalSection>
    </WideModal>
  );
}

/* ── Add Bid Dialog ───────────────────────────────────────────────────── */

function AddBidDialog({
  packageId,
  currency,
  onClose,
  onCreated,
  projectId,
}: {
  packageId: string;
  currency: string;
  projectId?: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [companyName, setCompanyName] = useState('');
  const [contactEmail, setContactEmail] = useState('');
  const [totalAmount, setTotalAmount] = useState('');
  const [notes, setNotes] = useState('');
  // CONN-41: pick a bidder straight from the Subcontractor Directory rather
  // than retyping the company and email.
  const [pickerOpen, setPickerOpen] = useState(false);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  const createMutation = useMutation({
    mutationFn: () =>
      apiPost<BidData>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/bids/`, {
        company_name: companyName,
        contact_email: contactEmail,
        total_amount: totalAmount || '0',
        currency,
        submitted_at: new Date().toISOString().slice(0, 10),
        status: 'submitted',
        notes,
      }),
    onSuccess: () => {
      onCreated();
      onClose();
      addToast({ type: 'success', title: t('toasts.bid_submitted', { defaultValue: 'Bid submitted' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const fieldCls =
    'h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm text-content-primary placeholder:text-content-tertiary transition-all focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('tendering.add_bid', 'Add Bid')}
      size="lg"
      busy={createMutation.isPending}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={createMutation.isPending}>
            {t('common.cancel', 'Cancel')}
          </Button>
          <Button
            variant="primary"
            disabled={!companyName.trim()}
            loading={createMutation.isPending}
            onClick={() => createMutation.mutate()}
          >
            {t('tendering.submit_bid', 'Submit Bid')}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField label={t('tendering.bidder_source', 'Bidder')} span={2}>
          <Button
            variant="secondary"
            size="sm"
            icon={<Users size={14} />}
            onClick={() => setPickerOpen(true)}
            type="button"
          >
            {t('tendering.select_from_subs', 'Select from Subcontractors')}
          </Button>
        </WideModalField>
        <WideModalField
          label={t('tendering.company_name', 'Company Name')}
          required
          span={2}
        >
          <input
            type="text"
            value={companyName}
            onChange={(e) => setCompanyName(e.target.value)}
            placeholder={t('tendering.company_placeholder', 'e.g. Schmidt Bau GmbH')}
            className={fieldCls}
          />
        </WideModalField>
        <WideModalField label={t('tendering.contact_email', 'Contact Email')}>
          <input
            type="email"
            value={contactEmail}
            onChange={(e) => setContactEmail(e.target.value)}
            placeholder="contact@example.com"
            className={fieldCls}
          />
        </WideModalField>
        <WideModalField
          label={
            currency
              ? `${t('tendering.total_amount', 'Total Amount')} (${currency})`
              : t('tendering.total_amount', 'Total Amount')
          }
        >
          <input
            type="number"
            value={totalAmount}
            onChange={(e) => setTotalAmount(e.target.value)}
            placeholder="0"
            className={fieldCls}
          />
        </WideModalField>
        <WideModalField label={t('tendering.notes', 'Notes')} span={2}>
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            rows={2}
            className="oe-textarea resize-none"
            placeholder={t('tendering.notes_placeholder', 'Optional notes...')}
          />
        </WideModalField>
      </WideModalSection>
      {pickerOpen && (
        <SubcontractorPickerModal
          projectId={projectId}
          onPick={(sub, resolvedEmail) => {
            setCompanyName(sub.legal_name);
            if (resolvedEmail) setContactEmail(resolvedEmail);
            if (!resolvedEmail) {
              addToast({
                type: 'info',
                title: t('tendering.sub_no_email', {
                  defaultValue: 'No contact email on file - enter one if needed.',
                }),
              });
            }
          }}
          onClose={() => setPickerOpen(false)}
        />
      )}
    </WideModal>
  );
}

/* ── Package Card ─────────────────────────────────────────────────────── */

function PackageCard({
  pkg,
  isSelected,
  onClick,
}: {
  pkg: TenderPackage;
  isSelected: boolean;
  onClick: () => void;
}) {
  const { t } = useTranslation();

  return (
    <Card
      hoverable
      padding="none"
      className={`cursor-pointer transition-all ${
        isSelected ? 'ring-2 ring-oe-blue/40 border-oe-blue/40' : ''
      }`}
      onClick={onClick}
    >
      <div className="flex items-center gap-3 px-5 py-4">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-oe-blue-subtle text-oe-blue-text">
          <Package size={20} />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="oe-card-title truncate">
            {designRecordName(t, pkg.name)}
          </h3>
          <div className="mt-0.5 flex items-center gap-3 text-xs text-content-secondary">
            <span className="flex items-center gap-1">
              <FileText size={12} />
              {t('tendering.bid_count', { defaultValue: '{{count}} bids', count: pkg.bid_count })}
            </span>
            {pkg.deadline && (
              <span className="flex items-center gap-1">
                <Clock size={12} />
                {formatDate(pkg.deadline)}
              </span>
            )}
          </div>
        </div>
        <Badge variant={STATUS_COLORS[pkg.status] || 'neutral'} size="sm">
          {translateStatus(pkg.status, t)}
        </Badge>
        <span className="text-content-tertiary">
          {isSelected ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </span>
      </div>
    </Card>
  );
}

/* ── Bid Comparison Table ─────────────────────────────────────────────── */

// Exported for its test: a missing price and the unit as the BOQ shows it.
export function BidComparisonTable({
  comparison,
  currency,
}: {
  comparison: BidComparison;
  currency: string;
}) {
  const { t, i18n } = useTranslation();
  const [hideLowVariance, setHideLowVariance] = useState(false);
  const [varianceThreshold, setVarianceThreshold] = useState(5);
  // Optional carbon column: tCO2e per line from the carbon factor of its BOQ position.
  const [showCarbon, setShowCarbon] = useState(false);
  // Plain effect, not React Query: the grid also renders outside a QueryClient.
  const [carbon, setCarbon] = useState<Awaited<ReturnType<typeof getBidCarbon>> | null>(null);
  useEffect(() => {
    if (!showCarbon || comparison.rows.length === 0) return;
    let alive = true;
    getBidCarbon(
      comparison.rows.map((row, idx) => ({
        ref: row.position_id ?? `row-${idx}`,
        position_id: row.position_id,
        quantity: row.budget_quantity,
        unit: row.unit,
      })),
    )
      .then((res) => {
        if (alive) setCarbon(res);
      })
      .catch(() => {
        if (alive) setCarbon(null);
      });
    return () => {
      alive = false;
    };
  }, [showCarbon, comparison.rows]);
  const carbonByRef = useMemo(() => {
    const m = new Map<string, string | null>();
    for (const line of carbon?.lines ?? []) m.set(line.ref, line.status === 'ok' ? line.carbon_kg : null);
    return m;
  }, [carbon]);

  // What is in view: sections, search, unpriced-only and ticked lines.
  const [sectionFilter, setSectionFilter] = useState<Set<string> | null>(null);
  const [search, setSearch] = useState('');
  const [onlyUnpriced, setOnlyUnpriced] = useState(false);
  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  const [onlyTicked, setOnlyTicked] = useState(false);
  const [view, setView] = useState<'lines' | 'sections'>('lines');
  const sectionList = useMemo(() => sectionOptions(comparison.rows), [comparison.rows]);
  const hasSections = sectionList.some((s) => s.id);
  const filtered = useMemo(
    () =>
      filterRows(comparison.rows, {
        sections: sectionFilter,
        search,
        onlyUnpriced,
        selected: ticked,
        onlySelected: onlyTicked,
      }),
    [comparison.rows, sectionFilter, search, onlyUnpriced, ticked, onlyTicked],
  );

  const visibleRows = useMemo(() => {
    if (!hideLowVariance) return filtered;
    return filtered.filter(({ row }) => {
      const rates = pricedRates(row.bids).filter((r) => r > 0);
      if (rates.length < 2) return true;
      const mean = rates.reduce((s, r) => s + r, 0) / rates.length;
      if (mean === 0) return true;
      const min = Math.min(...rates);
      const max = Math.max(...rates);
      const spreadPct = ((max - min) / mean) * 100;
      return spreadPct > varianceThreshold;
    });
  }, [filtered, hideLowVariance, varianceThreshold]);

  // Totals follow the ticked lines when some are ticked, else every line in view.
  const tickedInView = useMemo(() => visibleRows.filter((r) => ticked.has(r.key)), [visibleRows, ticked]);
  const scope = tickedInView.length > 0 ? tickedInView : visibleRows;
  const totals = useMemo(() => scopeTotals(scope.map((r) => r.row), comparison.bid_totals, currency), [scope, comparison.bid_totals, currency]);
  const groups = useMemo(() => {
    const keyOf = new Map(visibleRows.map((r) => [r.row, r] as const));
    const list = hasSections
      ? sectionSubtotals(visibleRows.map((r) => r.row), comparison.bid_totals, currency)
      : [{ id: '', ordinal: '', title: '', lines: visibleRows.length, rows: visibleRows.map((r) => r.row), totals: null }];
    return list.map((g) => ({ ...g, items: g.rows.map((row) => keyOf.get(row)!) }));
  }, [visibleRows, hasSections, comparison.bid_totals, currency]);
  // Chart and cards read the same scope as the table.
  const partial = scope.length < comparison.rows.length;
  const chart = useMemo(
    () => chartFigures(totals, comparison.bid_totals, comparison.budget_total, partial),
    [totals, comparison.bid_totals, comparison.budget_total, partial],
  );
  // The section chart shows the ticked lines alone when some are ticked.
  const chartSections = useMemo(
    () => (hasSections ? sectionSubtotals(scope.map((r) => r.row), comparison.bid_totals, currency) : []),
    [hasSections, scope, comparison.bid_totals, currency],
  );
  const coverage = partial
    ? [
        hasSections &&
          t('tendering.compare.sections_some', {
            defaultValue: 'Sections: {{n}} of {{total}}',
            n: chartSections.length,
            total: sectionList.length,
          }),
        t('tendering.compare.section_lines', { defaultValue: 'Lines: {{n}}', n: scope.length }),
      ]
        .filter(Boolean)
        .join(', ')
    : undefined;
  const linesBudget = comparison.budget_computed ?? comparison.budget_total;
  const budgetDiffers = comparison.budget_override != null && Number(comparison.budget_override) !== Number(linesBudget);
  const comparable = useMemo(() => comparableBidIds(comparison.bid_totals), [comparison.bid_totals]);
  const allTicked = visibleRows.length > 0 && visibleRows.every((r) => ticked.has(r.key));
  const toggleTick = (key: string) => {
    const next = new Set(ticked);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setTicked(next);
    // With no line ticked the "only ticked" switch is off screen, so it must not stay on.
    if (next.size === 0) setOnlyTicked(false);
  };
  const toggleAllTicks = () => {
    const next = new Set(ticked);
    for (const r of visibleRows) {
      if (allTicked) next.delete(r.key);
      else next.add(r.key);
    }
    setTicked(next);
    if (next.size === 0) setOnlyTicked(false);
  };
  const noSection = t('tendering.compare.no_section', { defaultValue: 'Without section' });

  if (comparison.bid_count === 0) {
    return (
      <EmptyState
        icon={<BarChart3 size={28} strokeWidth={1.5} />}
        title={t('tendering.no_bids_yet', 'No bids yet')}
        description={t(
          'tendering.no_bids_description',
          'Add bids to see a side-by-side comparison.',
        )}
      />
    );
  }

  const stickyColClass =
    'sticky left-0 z-10 bg-surface-primary shadow-[2px_0_3px_-2px_rgba(0,0,0,0.1)]';
  const hiddenCount = comparison.rows.length - visibleRows.length;

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs" data-testid="comparison-filters">
        <SearchBox value={search} onChange={setSearch} />
        {hasSections && <SectionPicker options={sectionList} value={sectionFilter} onChange={setSectionFilter} />}
        <label className="inline-flex items-center gap-1.5 text-content-secondary cursor-pointer select-none">
          <input
            type="checkbox"
            checked={onlyUnpriced}
            onChange={(e) => setOnlyUnpriced(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-border text-oe-blue focus:ring-oe-blue/30"
          />
          {t('tendering.compare.only_unpriced', { defaultValue: 'Only lines with missing prices' })}
        </label>
        {ticked.size > 0 && (
          <>
            <label className="inline-flex items-center gap-1.5 text-content-secondary cursor-pointer select-none">
              <input
                type="checkbox"
                checked={onlyTicked}
                onChange={(e) => setOnlyTicked(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-border text-oe-blue focus:ring-oe-blue/30"
              />
              {t('tendering.compare.only_ticked', { defaultValue: 'Only ticked lines ({{n}})', n: ticked.size })}
            </label>
            <button
              type="button"
              className="text-oe-blue-text hover:underline"
              onClick={() => {
                setTicked(new Set());
                setOnlyTicked(false);
              }}
            >
              {t('common.clear_selection', { defaultValue: 'Clear selection' })}
            </button>
          </>
        )}
        {hasSections && (
          <span className="ml-auto inline-flex overflow-hidden rounded-md border border-border-light" role="group">
            {(['lines', 'sections'] as const).map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={view === v}
                onClick={() => setView(v)}
                className={`px-2 py-1 ${view === v ? 'bg-oe-blue text-white' : 'text-content-secondary hover:bg-surface-secondary'}`}
              >
                {v === 'lines'
                  ? t('tendering.compare.view_lines', { defaultValue: 'Lines' })
                  : t('tendering.compare.view_sections', { defaultValue: 'Section totals' })}
              </button>
            ))}
          </span>
        )}
      </div>
      <ComparisonSummary
        totals={totals}
        currency={currency}
        scopeText={
          tickedInView.length > 0
            ? t('tendering.compare.scope_ticked', {
                defaultValue: 'Totals of the ticked lines: {{n}}',
                n: tickedInView.length,
              })
            : t('tendering.compare.scope_view', {
                defaultValue: 'Totals of the lines in view: {{n}} of {{total}}',
                n: visibleRows.length,
                total: comparison.rows.length,
              })
        }
      />
      {budgetDiffers && (
        <p className="mb-3 text-xs text-content-secondary" data-testid="comparison-budget-override">
          {t('tendering.compare.estimate_vs_budget', {
            defaultValue:
              'Budget entered by hand: {{entered}}, used for the TOTAL row and for whole bids. Our estimate, the sum of all bill lines: {{computed}}, used for lines, sections and selections.',
            entered: formatCurrency(comparison.budget_override!, currency),
            computed: formatCurrency(linesBudget, currency),
          })}
        </p>
      )}
      {scope.length > 0 &&
        (view === 'sections' && hasSections ? (
          <SectionComparisonChart
            sections={chartSections.map((s) => ({ ...s, label: sectionLabel(s, noSection) }))}
            currency={currency}
            coverage={coverage}
          />
        ) : (
          <BidComparisonChart bidTotals={chart.bids} budgetTotal={chart.budget} currency={currency} coverage={coverage} />
        ))}
      <div className="mb-3 flex flex-wrap items-center justify-end gap-3 text-xs">
        <label className="inline-flex items-center gap-2 text-content-secondary cursor-pointer select-none">
          <input
            type="checkbox"
            checked={showCarbon}
            onChange={(e) => setShowCarbon(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-border text-oe-blue focus:ring-oe-blue/30"
          />
          {t('tendering.compare.showCarbon', 'Show CO2 column')}
        </label>
        <label className="inline-flex items-center gap-2 text-content-secondary cursor-pointer select-none">
          <input
            type="checkbox"
            checked={hideLowVariance}
            onChange={(e) => setHideLowVariance(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-border text-oe-blue focus:ring-oe-blue/30"
          />
          {t('tendering.compare.collapseLowVariance', 'Hide low-variance positions')}
        </label>
        <label
          className={`inline-flex items-center gap-2 transition-opacity ${
            hideLowVariance ? 'text-content-secondary' : 'text-content-tertiary opacity-60'
          }`}
        >
          <span>{t('tendering.compare.varianceThreshold', 'Variance threshold')}</span>
          <select
            value={varianceThreshold}
            onChange={(e) => setVarianceThreshold(Number(e.target.value))}
            disabled={!hideLowVariance}
            className="oe-select oe-input-sm"
          >
            <option value={5}>5%</option>
            <option value={10}>10%</option>
            <option value={15}>15%</option>
            <option value={20}>20%</option>
            <option value={25}>25%</option>
          </select>
        </label>
        {hideLowVariance && hiddenCount > 0 && (
          <span className="text-content-tertiary">
            {t('tendering.compare.hiddenCount', { defaultValue: '{{count}} hidden', count: hiddenCount })}
          </span>
        )}
      </div>
      <div className="overflow-x-auto relative">
        <table className="oe-table oe-table-compact">
          <thead className="sticky top-0 z-10">
            <tr>
              <th
                className={`whitespace-nowrap text-left font-semibold text-content-primary ${stickyColClass} z-20`}
              >
                <span className="inline-flex items-center gap-2">
                  {view === 'lines' && (
                    <input
                      type="checkbox"
                      checked={allTicked}
                      onChange={toggleAllTicks}
                      aria-label={t('common.select_all', { defaultValue: 'Select all' })}
                      className="h-3.5 w-3.5 rounded border-border text-oe-blue"
                    />
                  )}
                  {t('tendering.position', 'Position')}
                </span>
              </th>
              <th className="text-right">
                {t('tendering.budget', 'Budget')}
              </th>
              {showCarbon && (
                <th
                  className="text-right"
                  title={t('tendering.compare.carbonHint', {
                    defaultValue: 'Embodied carbon A1-A3 of the budget quantity, from the carbon factor of the BOQ position',
                  })}
                >
                  {t('tendering.compare.carbonCol', 'CO2, t')}
                </th>
              )}
              {comparison.bid_totals.map((bt) => (
                <th
                  key={bt.bid_id}
                  className="text-right"
                >
                  <span className="flex items-center justify-end gap-1.5">
                    <Building2 size={12} className="text-content-tertiary" />
                    {bt.company_name}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <Fragment key={group.id || '-'}>
                {hasSections && group.totals && (
                  <tr className="bg-surface-secondary/60" data-testid="comparison-section">
                    <td className={`sticky left-0 z-20 bg-surface-secondary font-semibold text-content-primary`}>
                      <div className="flex min-w-0 max-w-md items-center gap-2">
                        <span className="truncate" title={sectionLabel(group, noSection)}>
                          {sectionLabel(group, noSection)}
                        </span>
                        <span className="shrink-0 text-xs font-normal text-content-tertiary">
                          {t('tendering.compare.section_lines', { defaultValue: 'Lines: {{n}}', n: group.items.length })}
                        </span>
                        {view === 'sections' && (
                          <button
                            type="button"
                            className="shrink-0 text-xs font-normal text-oe-blue-text hover:underline"
                            onClick={() => {
                              setSectionFilter(new Set([group.id]));
                              setView('lines');
                            }}
                          >
                            {t('tendering.compare.view_lines', { defaultValue: 'Lines' })}
                          </button>
                        )}
                      </div>
                    </td>
                    <td className="whitespace-nowrap text-right tabular-nums font-medium">
                      {formatCurrency(group.totals.budget, currency)}
                    </td>
                    {showCarbon && <td />}
                    {group.totals.bids.map((b) => {
                      const lowest = group.totals!.lowestBidId === b.bid_id;
                      return (
                        <td
                          key={`sec-${b.bid_id}`}
                          data-lowest={lowest || undefined}
                          className={`whitespace-nowrap text-right tabular-nums ${
                            lowest ? 'bg-semantic-success-bg/70 font-semibold' : 'font-medium'
                          }`}
                          title={lowest ? t('tendering.compare.lowest', { defaultValue: 'Lowest' }) : undefined}
                        >
                          {b.priced === 0 ? '-' : formatCurrency(b.total, b.currency || currency)}
                          {b.missing > 0 && (
                            <div className="text-2xs font-medium text-semantic-warning">
                              {t('tendering.compare.not_priced_n', {
                                defaultValue: 'Not priced: {{n}}',
                                n: b.missing,
                              })}
                            </div>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                )}
                {(view === 'lines' || !hasSections) &&
                  group.items.map(({ row, key, idx }) => {
                    const cheapest = cheapestBidIds(row, comparable);
                    return (
                      <tr key={key} className="group" data-testid="comparison-line">
                        <td className={`${stickyColClass} z-20 group-hover:bg-surface-secondary/30`}>
                          {/* GAEB long texts run to paragraphs: one line here, full text on hover. */}
                          <div className="flex min-w-0 max-w-md items-baseline gap-2">
                            <input
                              type="checkbox"
                              checked={ticked.has(key)}
                              onChange={() => toggleTick(key)}
                              aria-label={[row.ordinal, row.description].filter(Boolean).join(' ')}
                              className="h-3.5 w-3.5 shrink-0 self-center rounded border-border text-oe-blue"
                            />
                            {row.ordinal && <span className="shrink-0 text-xs tabular-nums text-content-tertiary">{row.ordinal}</span>}
                            <span className="truncate text-content-primary" title={row.description || undefined}>
                              {row.description || '-'}
                            </span>
                            <span className="shrink-0 text-xs text-content-tertiary">
                              {localizedUnitCode(row.unit, i18n.language)}
                            </span>
                          </div>
                        </td>
                        <td className="whitespace-nowrap text-right tabular-nums text-content-secondary">
                          {formatNumber(row.budget_rate)}
                        </td>
                        {showCarbon && (
                          <td className="whitespace-nowrap text-right tabular-nums text-content-secondary" data-testid="bid-carbon-cell">
                            {(() => {
                              const kg = carbonByRef.get(row.position_id ?? `row-${idx}`);
                              return kg == null ? '-' : kgToTonnes(kg, getNumberLocale());
                            })()}
                          </td>
                        )}
                        {row.bids.map((bid) => {
                          // A missing price is not a price: it is never flagged, never
                          // the low end of the line and never shown as 0.
                          const rate = cellRate(bid);
                          const flag = rate === null ? null : classifyCell(rate, pricedRates(row.bids));
                          const lowest = rate !== null && cheapest.has(bid.bid_id);
                          const flagCls = lowest
                            ? 'bg-semantic-success-bg/70 font-semibold'
                            : flag === 'high'
                              ? 'bg-semantic-error-bg/50'
                              : flag === 'low'
                                ? 'bg-semantic-warning-bg/40'
                                : '';
                          const flagLabel =
                            flag === 'high'
                              ? t('tendering.outlier_high', 'High outlier vs median')
                              : flag === 'low'
                                ? t('tendering.outlier_low', 'Low outlier vs median')
                                : undefined;
                          return (
                            <td
                              key={`bid-${bid.bid_id}`}
                              className={`whitespace-nowrap text-right tabular-nums ${flagCls}`}
                              title={
                                rate === null
                                  ? t('tendering.not_priced_hint', {
                                      defaultValue: 'This bidder gave no price for this line.',
                                    })
                                  : lowest
                                    ? t('tendering.compare.lowest', { defaultValue: 'Lowest' })
                                    : flagLabel
                              }
                              aria-label={flagLabel}
                              data-lowest={lowest || undefined}
                            >
                              {rate === null ? (
                                <span className="italic text-semantic-warning" data-testid="bid-cell-unpriced">
                                  {'- '}
                                  {t('tendering.not_priced', { defaultValue: 'not priced' })}
                                </span>
                              ) : (
                                <span className="text-content-primary">{formatNumber(rate)}</span>
                              )}
                              {flag && (
                                <span className="ml-1 text-xs" aria-hidden="true">
                                  {flag === 'high' ? '▲' : '▼'}
                                </span>
                              )}
                              {rate !== null && rate > 0 && (
                                <span className="ml-1.5">
                                  <DeviationBadge pct={bid.deviation_pct} />
                                </span>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
              </Fragment>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t-2 bg-surface-secondary/30">
              <td
                className={`font-semibold text-content-primary sticky left-0 z-20 bg-surface-secondary shadow-[2px_0_3px_-2px_rgba(0,0,0,0.1)]`}
              >
                {t('tendering.total', 'TOTAL')}
                {partial && (
                  <span className="ml-2 text-xs font-normal text-content-secondary">
                    {t('tendering.compare.whole_bid', { defaultValue: 'Whole bids, all lines' })}
                  </span>
                )}
              </td>
              <td className="whitespace-nowrap text-right tabular-nums">
                {formatCurrency(comparison.budget_total, currency)}
              </td>
              {showCarbon && (
                <td className="whitespace-nowrap text-right tabular-nums">
                  {carbon ? kgToTonnes(carbon.total_kg, getNumberLocale()) : '-'}
                </td>
              )}
              {comparison.bid_totals.map((bt) => (
                <td
                  key={`total-${bt.bid_id}`}
                  className="whitespace-nowrap text-right tabular-nums"
                >
                  <span className="font-semibold text-content-primary">
                    {formatCurrency(bt.total, bt.currency)}
                  </span>
                  <span className="ml-1.5">
                    <DeviationBadge pct={bt.deviation_pct} />
                  </span>
                  <ComplianceChips bid={bt} />
                  {/* A total that leaves lines out is cheaper by what it
                      left out, so it says so under the figure. */}
                  {unpricedLineCount(bt) > 0 && (
                    <div className="mt-0.5 text-2xs font-medium text-semantic-warning">
                      {t('tendering.bid_incomplete', {
                        defaultValue: 'Incomplete: {{count}} lines not priced',
                        count: unpricedLineCount(bt),
                      })}
                    </div>
                  )}
                </td>
              ))}
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  );
}

/* ── Distribution Panel ───────────────────────────────────────────────── */

// Wires the "issue to subcontractors" gap: manage a recipient list and email
// the package out. Sending reuses the platform mailer server-side; when SMTP
// is not configured the backend falls back to the console backend and reports
// it here, so the action never silently fails.
function RecipientStatusBadge({ status }: { status: string }) {
  const { t } = useTranslation();
  if (status === 'sent') {
    return (
      <Badge variant="success" size="sm" dot>
        {t('tendering.recipient_sent', { defaultValue: 'Sent' })}
      </Badge>
    );
  }
  if (status === 'failed') {
    return (
      <Badge variant="error" size="sm" dot>
        {t('tendering.recipient_failed', { defaultValue: 'Failed' })}
      </Badge>
    );
  }
  return (
    <Badge variant="neutral" size="sm" dot>
      {t('tendering.recipient_pending', { defaultValue: 'Not sent' })}
    </Badge>
  );
}

function DistributionPanel({ packageId, projectId }: { packageId: string; projectId?: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [manualCompany, setManualCompany] = useState('');
  const [manualEmail, setManualEmail] = useState('');
  const [message, setMessage] = useState('');
  const [lastResult, setLastResult] = useState<DistributeResponse | null>(null);

  const recipientsQ = useQuery({
    queryKey: ['tendering-recipients', packageId],
    queryFn: () => listRecipients(packageId),
  });

  const invalidate = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['tendering-recipients', packageId] });
    // Sending and removing both mint or revoke bidder links.
    queryClient.invalidateQueries({ queryKey: bidInvitationsQueryKey(packageId) });
  }, [queryClient, packageId]);

  const addMutation = useMutation({
    mutationFn: (body: { company_name: string; email: string; subcontractor_id?: string | null }) =>
      addRecipient(packageId, body),
    onSuccess: () => {
      invalidate();
      setManualCompany('');
      setManualEmail('');
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const removeMutation = useMutation({
    mutationFn: (recipientId: string) => removeRecipient(packageId, recipientId),
    onSuccess: invalidate,
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const distributeMutation = useMutation({
    mutationFn: (resend: boolean) =>
      distributePackage(packageId, { resend, message: message.trim() || undefined }),
    onSuccess: (res) => {
      setLastResult(res);
      invalidate();
      queryClient.invalidateQueries({ queryKey: ['tendering-package', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      if (res.sent_count > 0) {
        addToast({
          type: 'success',
          title: t('tendering.distribute_done', {
            defaultValue: 'Sent to {{count}} recipient(s)',
            count: res.sent_count,
          }),
          message: res.smtp_configured
            ? undefined
            : t('tendering.distribute_console', {
                defaultValue:
                  'SMTP is not configured, so emails were logged to the server console (dev mode). Set SMTP_HOST for real delivery.',
              }),
        });
      } else if (res.failed_count > 0) {
        addToast({
          type: 'error',
          title: t('tendering.distribute_failed', { defaultValue: 'Distribution failed' }),
        });
      } else {
        addToast({
          type: 'info',
          title: t('tendering.distribute_nothing', { defaultValue: 'Nothing to send' }),
        });
      }
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const recipients = recipientsQ.data ?? [];
  const fieldCls =
    'h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm text-content-primary placeholder:text-content-tertiary transition-all focus:outline-none focus:ring-2 focus:ring-oe-blue/30 focus:border-oe-blue';

  return (
    <div className="space-y-4">
      {/* Add recipient */}
      <Card>
        <h4 className="mb-3 text-sm font-semibold text-content-primary flex items-center gap-2">
          <Users size={16} className="text-oe-blue" />
          {t('tendering.recipients', { defaultValue: 'Distribution list' })}
        </h4>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label className="mb-1 block text-xs text-content-secondary">
              {t('tendering.company_name', 'Company Name')}
            </label>
            <input
              type="text"
              value={manualCompany}
              onChange={(e) => setManualCompany(e.target.value)}
              placeholder={t('tendering.company_placeholder', 'e.g. Schmidt Bau GmbH')}
              className={fieldCls}
            />
          </div>
          <div className="flex-1">
            <label className="mb-1 block text-xs text-content-secondary">
              {t('tendering.contact_email', 'Contact Email')}
            </label>
            <input
              type="email"
              value={manualEmail}
              onChange={(e) => setManualEmail(e.target.value)}
              placeholder="contact@example.com"
              className={fieldCls}
            />
          </div>
          <Button
            variant="secondary"
            disabled={!manualCompany.trim() || !manualEmail.trim() || addMutation.isPending}
            loading={addMutation.isPending}
            onClick={() =>
              addMutation.mutate({ company_name: manualCompany.trim(), email: manualEmail.trim() })
            }
          >
            {t('tendering.add_recipient', { defaultValue: 'Add' })}
          </Button>
          <Button
            variant="ghost"
            icon={<Users size={14} />}
            onClick={() => setPickerOpen(true)}
            type="button"
          >
            {t('tendering.select_from_subs', 'Select from Subcontractors')}
          </Button>
          <Button
            variant="ghost"
            icon={<Download size={14} />}
            onClick={() => setImportOpen(true)}
            type="button"
          >
            {t('tendering.import_recipients', { defaultValue: 'Import from file' })}
          </Button>
        </div>

        <InvitationSummary packageId={packageId} recipientIds={recipients.map((r) => r.id)} />

        {/* Recipient rows */}
        <div className="mt-4">
          {recipientsQ.isLoading ? (
            <SkeletonTable rows={3} columns={3} />
          ) : recipients.length === 0 ? (
            <EmptyState
              icon={<Inbox size={22} />}
              title={t('tendering.no_recipients', { defaultValue: 'No recipients yet' })}
              description={t('tendering.no_recipients_desc', {
                defaultValue: 'Add subcontractors above, then send the package out.',
              })}
            />
          ) : (
            <div className="divide-y divide-border-light rounded-lg border border-border-light">
              {recipients.map((r: Recipient) => (
                <div key={r.id} className="flex items-center gap-3 px-3 py-2.5">
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-surface-secondary text-content-tertiary">
                    <Building2 size={14} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-content-primary">
                      {r.company_name}
                    </span>
                    <span className="block truncate text-xs text-content-tertiary">{r.email}</span>
                    {r.status === 'failed' && r.last_error && (
                      <span className="block truncate text-xs text-semantic-error">{r.last_error}</span>
                    )}
                    {r.status === 'sent' && r.sent_at && (
                      <span className="block truncate text-xs text-content-tertiary">
                        {t('tendering.recipient_sent_at', {
                          defaultValue: 'Sent {{date}}',
                          date: formatDate(r.sent_at),
                        })}
                      </span>
                    )}
                  </div>
                  <RecipientStatusBadge status={r.status} />
                  <BidLinkCell packageId={packageId} recipientId={r.id} />
                  <button
                    type="button"
                    aria-label={t('tendering.remove_recipient', { defaultValue: 'Remove recipient' })}
                    title={t('tendering.remove_recipient', { defaultValue: 'Remove recipient' })}
                    className="shrink-0 rounded-md p-1.5 text-content-tertiary transition-colors hover:bg-semantic-error-bg/40 hover:text-semantic-error disabled:opacity-50"
                    disabled={removeMutation.isPending}
                    onClick={async () => {
                      const ok = await confirm({
                        title: t('tendering.remove_recipient', { defaultValue: 'Remove recipient' }),
                        message: t('tendering.remove_recipient_confirm', {
                          defaultValue: 'Remove {{company}} from the distribution list?',
                          company: r.company_name,
                        }),
                        variant: 'warning',
                      });
                      if (ok) removeMutation.mutate(r.id);
                    }}
                  >
                    <Trash2 size={16} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Optional cover message + send */}
        {recipients.length > 0 && (
          <div className="mt-4 space-y-3">
            <div>
              <label className="mb-1 block text-xs text-content-secondary">
                {t('tendering.cover_message', { defaultValue: 'Cover message (optional)' })}
              </label>
              <textarea
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                rows={2}
                className="oe-textarea resize-none"
                placeholder={t('tendering.cover_message_placeholder', {
                  defaultValue: 'Add a short note to include in the invitation email…',
                })}
              />
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                icon={<Send size={14} />}
                loading={distributeMutation.isPending}
                onClick={() => distributeMutation.mutate(false)}
              >
                {t('tendering.distribute', { defaultValue: 'Send to recipients' })}
              </Button>
              {recipients.some((r) => r.status === 'sent') && (
                <Button
                  variant="ghost"
                  loading={distributeMutation.isPending}
                  onClick={() => distributeMutation.mutate(true)}
                  title={t('tendering.resend_all_title', {
                    defaultValue: 'Re-send to everyone, including those already sent',
                  })}
                >
                  {t('tendering.resend_all', { defaultValue: 'Re-send all' })}
                </Button>
              )}
            </div>
          </div>
        )}

        {/* Last run summary */}
        {lastResult && (
          <div className="mt-4 rounded-lg border border-border-light bg-surface-secondary/40 p-3 text-xs text-content-secondary">
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-flex items-center gap-1 text-semantic-success">
                <CheckCircle2 size={14} /> {lastResult.sent_count}{' '}
                {t('tendering.recipient_sent', { defaultValue: 'Sent' })}
              </span>
              {lastResult.failed_count > 0 && (
                <span className="inline-flex items-center gap-1 text-semantic-error">
                  <XCircle size={14} /> {lastResult.failed_count}{' '}
                  {t('tendering.recipient_failed', { defaultValue: 'Failed' })}
                </span>
              )}
              {lastResult.skipped_count > 0 && (
                <span className="inline-flex items-center gap-1">
                  <Minus size={14} /> {lastResult.skipped_count}{' '}
                  {t('tendering.recipient_skipped', { defaultValue: 'Skipped' })}
                </span>
              )}
              <span className="text-content-tertiary">
                {t('tendering.distribute_backend', {
                  defaultValue: 'via {{backend}}',
                  backend: lastResult.backend,
                })}
              </span>
            </div>
            {!lastResult.smtp_configured && (
              <p className="mt-2 text-content-tertiary">
                {t('tendering.distribute_console', {
                  defaultValue:
                    'SMTP is not configured, so emails were logged to the server console (dev mode). Set SMTP_HOST for real delivery.',
                })}
              </p>
            )}
          </div>
        )}
      </Card>

      <RecipientImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        packageId={packageId}
        onImported={(result) => {
          invalidate();
          addToast({
            type: 'success',
            title: t('tendering.import_done', {
              defaultValue: 'Recipients added: {{added}}, skipped: {{skipped}}',
              added: result.added.length,
              skipped: result.skipped.length,
            }),
          });
        }}
      />

      {pickerOpen && (
        <SubcontractorPickerModal
          projectId={projectId}
          onPick={(sub, resolvedEmail) => {
            if (!resolvedEmail) {
              addToast({
                type: 'info',
                title: t('tendering.sub_no_email', {
                  defaultValue: 'No contact email on file - enter one if needed.',
                }),
              });
              setManualCompany(sub.legal_name);
              return;
            }
            addMutation.mutate({
              company_name: sub.legal_name,
              email: resolvedEmail,
              subcontractor_id: sub.id,
            });
          }}
          onClose={() => setPickerOpen(false)}
        />
      )}
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

/* ── Package Detail ───────────────────────────────────────────────────── */

function PackageDetail({
  packageId,
  currency,
  onDeleted,
}: {
  packageId: string;
  currency: string;
  /** The package is gone (deleted); the page drops the selection. */
  onDeleted?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const bidDayEnabled = useModuleStore((st) => st.isModuleEnabled('bid_day'));
  const bidNoBidEnabled = useModuleStore((st) => st.isModuleEnabled('bid_no_bid'));
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const [showAddBid, setShowAddBid] = useState(false);
  const [showX84, setShowX84] = useState(false);
  // Sub-tab on the package detail view — bids/comparison ↔ distribution ↔
  // addenda ↔ leveling matrix ↔ award record. Defaults to "bids" so existing
  // muscle memory keeps working; the other tabs are additive. The award record
  // only loads when its tab is opened, so a package nobody keeps a record for
  // costs no request and stores nothing.
  const [activeTab, setActiveTab] = useState<
    'contents' | 'bids' | 'distribution' | 'addenda' | 'clarifications' | 'leveling' | 'mirror' | 'award' | 'award-record'
  >('bids');
  // A bid entered by hand, being priced line by line by the buyer.
  const [pricingBid, setPricingBid] = useState<BidData | null>(null);

  // Fetch package with bids
  const { data: pkg, isLoading: pkgLoading, isError: pkgError } = useQuery({
    queryKey: ['tendering-package', packageId],
    queryFn: () => apiGet<PackageWithBids>(`/v1/bid-management/tenders/main-contract/packages/${packageId}`),
  });

  // Which part of the bill this package was raised over. Levelling already
  // narrows to it, so a reader comparing bids is comparing them over this
  // scope whether or not anyone told them what it is.
  const { data: scope } = useQuery({
    queryKey: ['tendering-package-scope', packageId],
    queryFn: () => getPackageScope(packageId),
  });

  // Bid-management packages raised against this tender package (their
  // `tender_id`). They hold the invitations, the Q&A and the leveling for the
  // same scope, so the reader is offered the way there by name. A failed read
  // draws no pill; it is not evidence that none exist.
  const projectIdForLinks = pkg?.project_id ?? '';
  const { data: bidPackages } = useQuery({
    queryKey: ['tendering-linked-bid-packages', projectIdForLinks],
    queryFn: () => listBidPackages({ project_id: projectIdForLinks, limit: 200 }),
    enabled: !!projectIdForLinks,
    retry: false,
  });
  const linkedBidPackages = useMemo(
    () => (Array.isArray(bidPackages) ? bidPackages.filter((bp) => bp.tender_id === packageId) : []),
    [bidPackages, packageId],
  );

  // What the award drafted. The award subscribers stamp this package's id on
  // the contract and the purchase order they create; the lookup reads the
  // stamp back. Linked bid packages count too, because the bid-management
  // award path stamps its own key on the same records. A package closed for
  // archival after its award keeps those records, so a closed package is
  // looked up too; one closed without an award simply finds nothing. Only a
  // fresh award waits for drafts still on their way.
  const awardOutcome = useAwardOutcome(
    projectIdForLinks,
    {
      tender_package_id: packageId,
      bid_package_ids: linkedBidPackages.map((bp) => bp.id),
    },
    pkg?.status === 'awarded' || pkg?.status === 'closed',
    { awaitDraft: pkg?.status === 'awarded' },
  );
  const awardContract = awardOutcome.contract.state === 'found' ? awardOutcome.contract.record : null;
  const awardOrder = awardOutcome.order.state === 'found' ? awardOutcome.order.record : null;

  // Fetch comparison
  const {
    data: comparison,
    isLoading: comparisonLoading,
    isError: comparisonError,
    error: comparisonErr,
  } = useQuery({
    queryKey: ['tendering-comparison', packageId],
    queryFn: () => apiGet<BidComparison>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/comparison/`),
  });

  // Award mutation — routes through the dedicated apply-winner endpoint so
  // the server performs the full transactional award (BOQ rate write-back,
  // package → awarded, winning bid → accepted, competing bids → rejected).
  // Previously this only PATCHed the bid status, leaving the package and
  // losing bids in a stale state and never writing rates back to the BOQ.
  const awardMutation = useMutation({
    mutationFn: (bidId: string) =>
      apiPost<AwardResult>(
        `/v1/bid-management/tenders/main-contract/packages/${packageId}/apply-winner/?bid_id=${bidId}`,
        {},
      ),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ['tendering-package', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-comparison', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-award-terms', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      // The award writes the winning line rates into the BOQ where it can,
      // and the procurement module auto-creates a draft PO from the winning
      // bid. Say what happened to the bill, including when nothing was
      // written and why, and offer a one-click jump to Procurement.
      addToast(
        {
          type: 'success',
          title: t('toasts.bid_awarded', { defaultValue: 'Bid awarded' }),
          message: [awardRatesMessage(result, t), t('tendering.po_created_msg', {
            defaultValue: 'A draft purchase order is being prepared in Procurement from the winning bid.',
          })].join(' '),
          action: {
            label: t('tendering.view_po', { defaultValue: 'View purchase orders' }),
            onClick: () => navigate('/procurement'),
          },
        },
        { duration: 8000 },
      );
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  // Whether rejection notices name the winning price. Off unless the
  // package opts in, since a bidder's price is commercial information.
  const discloseMutation = useMutation({
    mutationFn: (disclose: boolean) =>
      apiPatch<TenderPackage>(`/v1/bid-management/tenders/main-contract/packages/${packageId}`, {
        metadata: { disclose_award_sum: disclose },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tendering-package', packageId] });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  // Update package status
  const updateStatusMutation = useMutation({
    mutationFn: (newStatus: string) =>
      apiPatch<TenderPackage>(`/v1/bid-management/tenders/main-contract/packages/${packageId}`, {
        status: newStatus,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tendering-package', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      addToast({ type: 'success', title: t('toasts.status_updated', { defaultValue: 'Status updated' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  // Delete a draft nobody has seen; a tender that reached a firm is cancelled
  // instead (closed with its reason and kept), which the server insists on.
  const cancelMutation = useMutation({
    mutationFn: (reason: string) => cancelPackage(packageId, reason),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tendering-package', packageId] });
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      addToast({ type: 'success', title: t('tendering.cancelled', { defaultValue: 'Tender cancelled' }) });
    },
    onError: (error: Error) => {
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const askCancel = useCallback(async () => {
    const ok = await confirm({
      title: t('tendering.cancel_title', { defaultValue: 'Cancel this tender?' }),
      message: t('tendering.cancel_message', {
        defaultValue:
          'The package has gone out to bidders, so it is kept for the record: it is closed, its bidder links stop taking prices, and its bids stay readable.',
      }),
      confirmLabel: t('tendering.cancel_confirm', { defaultValue: 'Cancel tender' }),
      variant: 'danger',
    });
    if (ok) cancelMutation.mutate('');
  }, [confirm, cancelMutation, t]);

  const deleteMutation = useMutation({
    mutationFn: () => deletePackage(packageId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      addToast({ type: 'success', title: t('tendering.deleted', { defaultValue: 'Tender package deleted' }) });
      onDeleted?.();
    },
    onError: (error: Error) => {
      if (sealedErrorCode(error) === 'package_in_use') {
        void askCancel();
        return;
      }
      addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: error.message });
    },
  });

  const askDelete = useCallback(async () => {
    const ok = await confirm({
      title: t('tendering.delete_title', { defaultValue: 'Delete this package?' }),
      message: t('tendering.delete_message', {
        defaultValue: 'The draft package and its distribution list are deleted. The BOQ is not touched.',
      }),
      confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
      variant: 'danger',
    });
    if (ok) deleteMutation.mutate();
  }, [confirm, deleteMutation, t]);

  // A link for a bid the buyer entered by hand: the firm fills in its own
  // prices and its submission updates this bid.
  const bidLinkMutation = useMutation({
    mutationFn: (bidId: string) => createBidLinkForBid(bidId),
    onSuccess: async (created) => {
      queryClient.invalidateQueries({ queryKey: bidInvitationsQueryKey(packageId) });
      queryClient.invalidateQueries({ queryKey: ['tendering-recipients', packageId] });
      const url = created.url.startsWith('/') ? `${window.location.origin}${created.url}` : created.url;
      try {
        await navigator.clipboard.writeText(url);
        addToast({
          type: 'success',
          title: t('tendering.bid_link.copied', { defaultValue: 'Bidder link copied' }),
          message: t('tendering.bid_link.copied_hint', {
            defaultValue: 'Paste it into your email to the firm. It opens the bill without an account.',
          }),
        });
      } catch {
        addToast(
          {
            type: 'info',
            title: t('tendering.bid_link.manual_copy', { defaultValue: 'Bidder link, copy it by hand' }),
            message: url,
          },
          { duration: 15000 },
        );
      }
    },
    onError: (error: Error) => {
      const code = sealedErrorCode(error);
      addToast({
        type: 'error',
        title: t('tendering.bid_link.failed', { defaultValue: 'Could not make the bidder link' }),
        message:
          code === 'bid_without_email'
            ? t('tendering.bid_link.needs_email', { defaultValue: 'Add the contact email of the firm first.' })
            : error.message,
      });
    },
  });

  const handleBidCreated = useCallback(() => {
    void refreshBidViews(queryClient, packageId);
  }, [queryClient, packageId]);

  // After an import the comparison already holds the new bid; bring it into view.
  const comparisonRef = useRef<HTMLDivElement>(null);
  const handleBidImported = useCallback(() => {
    setActiveTab('bids');
    requestAnimationFrame(() => comparisonRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }, []);

  const handleExport = useCallback(() => {
    if (!comparison) return;
    // RFC-4180 escaping: wrap fields containing comma/quote/newline in
    // double quotes and double any embedded quotes, so company names or
    // descriptions with commas don't shift the columns.
    const esc = (v: string | number) => {
      const s = String(v);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const rateSuffix = t('tendering.export_rate_suffix', { defaultValue: 'Rate' });
    const headers = [
      t('tendering.position', 'Position'),
      t('tendering.export_unit', { defaultValue: 'Unit' }),
      t('tendering.export_budget_rate', { defaultValue: 'Budget Rate' }),
      ...comparison.bid_totals.map((bt) => `${bt.company_name} ${rateSuffix}`),
    ];
    const rows = comparison.rows.map(row => [
      row.description,
      localizedUnitCode(row.unit, i18n.language),
      Number(row.budget_rate).toFixed(2),
      // An unpriced line stays an empty cell, never 0.00.
      ...row.bids.map(b => {
        const rate = cellRate(b);
        return rate === null ? '' : rate.toFixed(2);
      }),
    ]);
    const footer = [
      t('tendering.total', 'TOTAL'),
      '',
      Number(comparison.budget_total).toFixed(0),
      ...comparison.bid_totals.map(bt => Number(bt.total).toFixed(0)),
    ];
    const csv = [headers, ...rows, footer].map(r => r.map(esc).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `bid-comparison-${pkg?.name || 'export'}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    addToast({ type: 'success', title: t('tendering.exported', { defaultValue: 'Comparison exported' }) });
  }, [comparison, pkg, addToast, t, i18n.language]);

  // Smarter award recommendation: ranks by total but tags confidence so a
  // suspiciously low bid (>20% under the median) is flagged rather than
  // silently rubber-stamped. ``recommend()`` is unit-tested in
  // analysis.test.ts so the heuristic stays auditable.
  const recommendation = useMemo(() => {
    if (!comparison || comparison.bid_totals.length === 0) return null;
    return recommend(comparison.bid_totals);
  }, [comparison]);

  // Authenticated file download — ``window.open`` would lose the Bearer
  // token (JWT lives in localStorage, not a cookie) and silently 401 in a
  // blank tab. We fetch with the auth header, then trigger a regular
  // anchor-based download (Wave 12 audit fix).
  const handleDownloadPdf = useCallback(async () => {
    try {
      const token = getAuthToken();
      const r = await fetch(
        `/api/v1/bid-management/tenders/main-contract/packages/${packageId}/export/pdf/`,
        { headers: token ? { Authorization: `Bearer ${token}` } : {} },
      );
      if (!r.ok) {
        addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
        return;
      }
      const blob = await r.blob();
      const name = pkg?.name?.replace(/[^a-z0-9_-]+/gi, '_') || 'tender';
      triggerDownload(blob, `${name}.pdf`);
    } catch {
      addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
    }
  }, [packageId, pkg?.name, addToast, t]);

  // One-off wording for a single award or rejection letter before download.
  const [letterEdit, setLetterEdit] = useState<{
    bidId: string;
    kind: 'award-letter' | 'rejection-letter';
    company: string;
  } | null>(null);

  // Award / rejection decision documents — generated server-side as PDFs
  // (reportlab), fetched with the Bearer token like the tender summary PDF.
  const handleDownloadDecisionDoc = useCallback(
    async (bidId: string, kind: 'award-letter' | 'rejection-letter', company: string) => {
      try {
        const token = getAuthToken();
        const r = await fetch(
          `/api/v1/bid-management/tenders/main-contract/packages/${packageId}/bids/${bidId}/${kind}/pdf/`,
          { headers: token ? { Authorization: `Bearer ${token}` } : {} },
        );
        if (!r.ok) {
          addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
          return;
        }
        const blob = await r.blob();
        const safeCompany = company.replace(/[^a-z0-9_-]+/gi, '_') || 'bidder';
        const prefix = kind === 'award-letter' ? 'award_letter' : 'rejection_notice';
        triggerDownload(blob, `${prefix}_${safeCompany}.pdf`);
      } catch {
        addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
      }
    },
    [packageId, addToast, t],
  );

  const handleDownloadGaeb = useCallback(async () => {
    if (!pkg?.boq_id) return;
    try {
      const token = getAuthToken();
      // The package's own lines, not the whole source bill.
      const r = await fetch(`/api/v1/bid-management/tenders/main-contract/packages/${packageId}/export/gaeb-x83/`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!r.ok) {
        addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
        return;
      }
      const blob = await r.blob();
      const name = pkg?.name?.replace(/[^a-z0-9_-]+/gi, '_') || 'tender';
      triggerDownload(blob, `${name}.X83`);
    } catch {
      addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
    }
  }, [packageId, pkg?.boq_id, pkg?.name, addToast, t]);

  // The two server-built workbooks: the package's lines for bidders to price,
  // and the price comparison. The sheet text follows the app language, which
  // fetch's own Accept-Language (the browser's) would not.
  const handleDownloadWorkbook = useCallback(
    async (kind: 'bidder' | 'comparison') => {
      const path = kind === 'bidder' ? 'export/bidder-xlsx/' : 'comparison/export/';
      const suffix = kind === 'bidder' ? 'for_bidders' : 'price_comparison';
      try {
        const token = getAuthToken();
        const r = await fetch(
          `/api/v1/bid-management/tenders/main-contract/packages/${packageId}/${path}?locale=${encodeURIComponent(i18n.language || 'en')}`,
          { headers: token ? { Authorization: `Bearer ${token}` } : {} },
        );
        if (!r.ok) {
          addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
          return;
        }
        const blob = await r.blob();
        const name = pkg?.name?.replace(/[^a-z0-9_-]+/gi, '_') || 'tender';
        triggerDownload(blob, `${name}_${suffix}.xlsx`);
      } catch {
        addToast({ type: 'error', title: t('tendering.export_failed', { defaultValue: 'Export failed' }) });
      }
    },
    [packageId, pkg?.name, i18n.language, addToast, t],
  );

  if (pkgLoading || (!pkg && !pkgError)) {
    return (
      <div className="mt-4">
        <SkeletonTable rows={4} columns={5} />
      </div>
    );
  }

  if (pkgError || !pkg) {
    return (
      <div className="mt-4">
        <Card className="py-12">
          <EmptyState
            icon={<AlertTriangle size={28} strokeWidth={1.5} />}
            title={t('common.error', { defaultValue: 'Error' })}
            description={t('tendering.package_load_error', {
              defaultValue: 'Failed to load this tender package. Please try again.',
            })}
          />
        </Card>
      </div>
    );
  }

  const awardablePackage = pkg.status === 'collecting' || pkg.status === 'evaluating';

  return (
    <div className="mt-4 space-y-4 animate-fade-in" data-check-ref={packageId}>
      {/* Package info + actions */}
      <Card>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h3 className="oe-section-title">{designRecordName(t, pkg.name)}</h3>
            {pkg.description && (
              <p className="mt-0.5 text-sm text-content-secondary">{pkg.description}</p>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-content-tertiary">
              <Badge variant={STATUS_COLORS[pkg.status] || 'neutral'} size="sm">
                {translateStatus(pkg.status, t)}
              </Badge>
              {pkg.deadline && (
                <span className="flex items-center gap-1">
                  <Clock size={12} />
                  {t('tendering.deadline', 'Deadline')}: {formatDate(pkg.deadline)}
                </span>
              )}
              <span>{t('tendering.bid_count', { defaultValue: '{{count}} bids', count: pkg.bids.length })}</span>
            </div>
            {/* A package over one trade is compared against that trade, not
                against the whole bill. That was already true of the numbers
                and invisible on the screen. */}
            {scope && !scope.covers_whole_bill && scope.sections.length > 0 && (
              <p
                className="mt-2 text-xs text-content-tertiary"
                title={
                  scope.sections_recorded
                    ? undefined
                    : t('tendering.scope_derived_hint', {
                        defaultValue:
                          'This package records the lines it covers rather than the sections, so the sections are read from those lines.',
                      })
                }
              >
                {t('tendering.scope_partial', {
                  defaultValue:
                    'Covers part of the bill: {{sections}} ({{included}} of {{total}} positions)',
                  sections: fmtList(scope.sections
                    .map((s) => [s.ordinal, s.description].filter(Boolean).join(' '))),
                  included: scope.included_position_count,
                  total: scope.boq_position_count,
                })}
              </p>
            )}
            <RelatedRecordStrip
              className="mt-3"
              label={t('tendering.related', { defaultValue: 'Related:' })}
              data-testid="tender-related"
            >
              {pkg.boq_id && (
                <RelatedRecordLink
                  to={boqDeepLink(pkg.boq_id)}
                  icon={<Table2 size={12} />}
                  title={t('tendering.source_boq_hint', {
                    defaultValue: 'Open the bill of quantities this package was raised from',
                  })}
                >
                  {scope?.boq_name
                    ? t('tendering.source_boq_named', { defaultValue: 'BOQ: {{name}}', name: scope.boq_name })
                    : t('tendering.source_boq', { defaultValue: 'Source BOQ' })}
                </RelatedRecordLink>
              )}
              {linkedBidPackages.map((bp) => (
                <RelatedRecordLink
                  key={bp.id}
                  to={bidPackageDeepLink(bp.id)}
                  icon={<Gavel size={12} />}
                  title={t('tendering.bid_package_hint', {
                    defaultValue: 'Open the bid-management package raised for this tender',
                  })}
                >
                  {t('tendering.bid_package_named', { defaultValue: 'Bid package {{code}}', code: bp.code })}
                </RelatedRecordLink>
              ))}
              {awardContract && (
                <RelatedRecordLink
                  to={contractDeepLink(awardContract.id)}
                  icon={<FileText size={12} />}
                  title={t('tendering.open_award_contract_title', {
                    defaultValue: 'Open the contract drafted from this award',
                  })}
                >
                  {t('tendering.award_contract_named', {
                    defaultValue: 'Contract {{code}}',
                    code: awardContract.code,
                  })}
                </RelatedRecordLink>
              )}
              {awardOrder && (
                <RelatedRecordLink
                  to={PROCUREMENT_LINK}
                  icon={<ShoppingCart size={12} />}
                  title={t('tendering.award_po_hint', {
                    defaultValue: 'Open Procurement, where the purchase order drafted from this award is listed',
                  })}
                >
                  {t('tendering.award_po_named', {
                    defaultValue: 'Purchase order {{number}}',
                    number: awardOrder.po_number,
                  })}
                </RelatedRecordLink>
              )}
            </RelatedRecordStrip>
          </div>
          <div className="flex items-center gap-2">
            {bidNoBidEnabled && pkg.status !== 'awarded' && pkg.status !== 'closed' && (
              <Button
                variant="secondary"
                size="sm"
                icon={<Scale size={14} />}
                onClick={() => navigate(`/tendering/${pkg.id}/bid-no-bid`)}
                data-testid="bid-no-bid-open"
                title={t('bid_no_bid.open_hint', {
                  defaultValue: 'Score client, capacity, risk, margin and competition, then decide whether to bid',
                })}
              >
                {t('bid_no_bid.open', { defaultValue: 'Bid / no-bid' })}
              </Button>
            )}
            {bidDayEnabled && pkg.status !== 'awarded' && pkg.status !== 'closed' && (
              <Button
                variant="primary"
                size="sm"
                icon={<Timer size={14} />}
                onClick={() => navigate(`/tendering/${pkg.id}/bid-day`)}
                data-testid="bid-day-open"
                title={t('bid_day.open_hint', {
                  defaultValue: 'Live board for the last hours before submission: quotes, choices, markups and the bid total',
                })}
              >
                {t('bid_day.open', { defaultValue: 'Bid day' })}
              </Button>
            )}
            {/* An awarded or closed tender is decided: the server refuses a
                new bid there, so the button is not offered. */}
            {pkg.status !== 'awarded' && pkg.status !== 'closed' && (
              <Button
                variant="secondary"
                size="sm"
                icon={<Plus size={14} />}
                onClick={() => setShowAddBid(true)}
              >
                {t('tendering.add_bid', 'Add Bid')}
              </Button>
            )}
            {pkg.boq_id && pkg.status !== 'awarded' && pkg.status !== 'closed' && (
              <Button
                variant="secondary"
                size="sm"
                icon={<Download size={14} />}
                onClick={() => setShowX84(true)}
                data-testid="x84-import-open"
              >
                {t('tendering.x84_open', { defaultValue: 'Import X84 bid' })}
              </Button>
            )}
            {/* The bill goes out to bidders in whichever format they work in:
                a spreadsheet anyone can fill, or the GAEB exchange file. Both
                are unpriced; neither is the default. */}
            {pkg.boq_id && (
              <div
                role="group"
                aria-label={t('tendering.send_out_label', { defaultValue: 'Bill for bidders' })}
                className="flex items-center gap-0.5 rounded-lg border border-border-light pl-2"
              >
                <span className="text-xs text-content-tertiary">
                  {t('tendering.send_out_label', { defaultValue: 'Bill for bidders' })}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Upload size={14} />}
                  onClick={() => handleDownloadWorkbook('bidder')}
                  title={t('tendering.export_bidder_xlsx_title', {
                    defaultValue:
                      'Excel sheet of this package\'s lines with quantities and an empty unit price column. Your own rates and totals are not in it.',
                  })}
                >
                  {t('tendering.export_bidder_xlsx', { defaultValue: 'Excel' })}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Upload size={14} />}
                  onClick={handleDownloadGaeb}
                  title={t('tendering.export_gaeb_unpriced_title', {
                    defaultValue:
                      'GAEB XML exchange file (X83, request for bids) of this package\'s lines. Unpriced: it carries no unit rates or totals.',
                  })}
                >
                  {t('tendering.export_gaeb', 'GAEB X83')}
                </Button>
              </div>
            )}
            <Button
              variant="ghost"
              size="sm"
              icon={<FileText size={14} />}
              onClick={handleDownloadPdf}
              title={t('tendering.export_pdf_title', 'Download the tender summary PDF')}
            >
              {t('tendering.export_pdf', 'PDF')}
            </Button>
            {pkg.status === 'draft' && (
              <Button
                variant="primary"
                size="sm"
                icon={<Send size={14} />}
                loading={updateStatusMutation.isPending}
                onClick={() => updateStatusMutation.mutate('issued')}
              >
                {t('tendering.issue', 'Issue')}
              </Button>
            )}
            {pkg.status === 'issued' && (
              <Button
                variant="primary"
                size="sm"
                icon={<Clock size={14} />}
                loading={updateStatusMutation.isPending}
                onClick={() => updateStatusMutation.mutate('collecting')}
              >
                {t('tendering.start_collecting', 'Start Collecting')}
              </Button>
            )}
            {pkg.status === 'collecting' && (
              <Button
                variant="primary"
                size="sm"
                icon={<BarChart3 size={14} />}
                loading={updateStatusMutation.isPending}
                onClick={() => updateStatusMutation.mutate('evaluating')}
              >
                {t('tendering.evaluate', 'Evaluate Bids')}
              </Button>
            )}
            {/* CONN-40: once a tender is awarded, take the winning scope into
                Contracts instead of dead-ending. The awarded rates already
                live on the BOQ, so the contract is formalised downstream. */}
            {/* The award drafts a contract; once it is found, the button
                opens that contract instead of the bare register. A package
                closed after its award keeps the button only while the
                contract is there to open. */}
            {(pkg.status === 'awarded' || (pkg.status === 'closed' && awardContract)) && (
              <Button
                variant="primary"
                size="sm"
                icon={<ArrowRight size={14} />}
                onClick={() => navigate(awardContract ? contractDeepLink(awardContract.id) : '/contracts')}
                title={
                  awardContract
                    ? t('tendering.open_award_contract_title', {
                        defaultValue: 'Open the contract drafted from this award',
                      })
                    : t('tendering.formalise_contract_title', {
                        defaultValue: 'Open Contracts to formalise the awarded scope',
                      })
                }
              >
                {awardContract
                  ? t('tendering.open_award_contract', {
                      defaultValue: 'Open contract {{code}}',
                      code: awardContract.code,
                    })
                  : t('tendering.formalise_contract', 'Formalise as Contract')}
              </Button>
            )}
            {(pkg.status === 'awarded' || pkg.status === 'evaluating') && (
              <Button
                variant="ghost"
                size="sm"
                loading={updateStatusMutation.isPending}
                onClick={() => updateStatusMutation.mutate('closed')}
              >
                {t('tendering.close_package', 'Close')}
              </Button>
            )}
            {pkg.status === 'draft' && (
              <Button
                variant="ghost"
                size="sm"
                icon={<Trash2 size={14} />}
                loading={deleteMutation.isPending}
                onClick={() => void askDelete()}
                data-testid="package-delete"
                title={t('tendering.delete_hint', {
                  defaultValue: 'Delete a draft that has not gone out. A sent tender is cancelled instead.',
                })}
              >
                {t('common.delete', { defaultValue: 'Delete' })}
              </Button>
            )}
            {pkg.status !== 'draft' && pkg.status !== 'awarded' && pkg.status !== 'closed' && (
              <Button
                variant="ghost"
                size="sm"
                icon={<Ban size={14} />}
                loading={cancelMutation.isPending}
                onClick={() => void askCancel()}
                data-testid="package-cancel"
              >
                {t('tendering.cancel_confirm', { defaultValue: 'Cancel tender' })}
              </Button>
            )}
          </div>
        </div>
      </Card>

      {/* Sub-tab strip — integrated-5D-estimating-suite-style: bids ↔ addenda ↔ leveling.
          Addenda (``/packages/{id}/addenda/``) and Leveling
          (``/packages/{id}/leveling-matrix/`` + ``/level-bids/``) are now
          backed by real endpoints on tendering/router.py, so the tabs are
          always shown. */}
      <div className="flex items-center gap-1 border-b border-border-light">
        {([
          { id: 'contents' as const, label: t('tendering.tab_contents', { defaultValue: 'Package contents' }) },
          { id: 'bids' as const, label: t('tendering.tab_bids', 'Bids & Comparison') },
          { id: 'distribution' as const, label: t('tendering.tab_distribution', { defaultValue: 'Distribution' }) },
          { id: 'addenda' as const, label: t('tendering.tab_addenda', 'Addenda') },
          { id: 'clarifications' as const, label: t('tendering.tab_clarifications', { defaultValue: 'Questions' }) },
          { id: 'leveling' as const, label: t('tendering.tab_leveling', 'Leveling') },
          { id: 'mirror' as const, label: t('tendering.tab_mirror', 'Price mirror') },
          { id: 'award' as const, label: t('tendering.tab_award', { defaultValue: 'Award' }) },
          {
            id: 'award-record' as const,
            label: t('tendering.tab_award_record', { defaultValue: 'Award record' }),
          },
        ]).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium transition-colors ${
              activeTab === tab.id
                ? 'border-oe-blue text-oe-blue'
                : 'border-transparent text-content-secondary hover:text-content-primary'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Package contents: what goes out, before it does */}
      {activeTab === 'contents' && (
        <>
          <PackageHeaderCard
            packageId={packageId}
            projectId={pkg.project_id}
            deadline={pkg.deadline}
            locked={pkg.status === 'awarded' || pkg.status === 'closed'}
          />
          <PackageContentsPanel
            packageId={packageId}
            editable={pkg.status !== 'awarded' && pkg.status !== 'closed'}
          />
        </>
      )}

      {/* Bids list */}
      {activeTab === 'bids' && <SealedTenderPanel packageId={packageId} pkg={pkg} />}

      {/* Bill file, award file, documents out and files back */}
      {activeTab === 'bids' && <ExchangePanel pkg={pkg} />}
      {activeTab === 'bids' && <PriceRoundPanel pkg={pkg} bidTotals={comparison?.bid_totals} onImported={handleBidImported} />}
      {activeTab === 'bids' && (pkg.status === 'awarded' || pkg.status === 'closed') && (
        <AwardFollowUpPanel packageId={packageId} />
      )}

      {activeTab === 'bids' && pkg.bids.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-sm font-semibold text-content-primary">
              {t('tendering.bids_received', 'Bids Received')}
            </h4>
            <label
              className="inline-flex items-center gap-2 text-xs text-content-secondary"
              title={t('tendering.disclose_award_sum_hint', {
                defaultValue:
                  'Off by default: an unsuccessful bidder learns only that it was not selected. Turn it on where public procurement rules require the awarded value in the notice.',
              })}
            >
              <input
                type="checkbox"
                checked={pkg.metadata?.disclose_award_sum === true}
                disabled={discloseMutation.isPending}
                onChange={(e) => discloseMutation.mutate(e.target.checked)}
              />
              {t('tendering.disclose_award_sum', {
                defaultValue: 'Show the awarded sum in rejection notices',
              })}
            </label>
          </div>
          {pkg.bids.map((bid) => (
            <Card key={bid.id} padding="none">
              <div className="flex items-center gap-3 px-4 py-3">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-surface-secondary text-content-tertiary">
                  <Building2 size={14} />
                </div>
                <div className="min-w-0 flex-1">
                  <span className="text-sm font-medium text-content-primary">
                    {bid.company_name}
                  </span>
                  {bid.contact_email && (
                    <span className="ml-2 text-xs text-content-tertiary items-center gap-1 inline-flex">
                      <Mail size={10} />
                      {bid.contact_email}
                    </span>
                  )}
                  <BidPortalMarks metadata={bid.metadata} />
                </div>
                {bid.sealed ? (
                  <>
                    <SealedBidMark />
                    <BidIntegrityButton bidId={bid.id} />
                  </>
                ) : (
                  <span className="text-sm font-semibold tabular-nums text-content-primary">
                    {formatCurrency(bid.total_amount, bid.currency)}
                  </span>
                )}
                <Badge variant={STATUS_COLORS[bid.status] || 'neutral'} size="sm">
                  {translateStatus(bid.status, t)}
                </Badge>
                {/* A bid entered by hand: the buyer prices it line by line, or
                    sends the firm a link to fill in its own prices. */}
                {!bid.sealed && bid.metadata?.source !== 'bid_portal' && pkg.status !== 'awarded' && pkg.status !== 'closed' && (
                  <>
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<PenLine size={14} />}
                      onClick={() => setPricingBid(bid)}
                      data-testid={`bid-enter-prices-${bid.id}`}
                      title={t('tendering.buyer_prices.open_hint', {
                        defaultValue: 'Enter the unit prices of this bid line by line',
                      })}
                    >
                      {t('tendering.buyer_prices.open', { defaultValue: 'Enter prices' })}
                    </Button>
                    {bid.contact_email && (
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<Link2 size={14} />}
                        loading={bidLinkMutation.isPending}
                        onClick={() => bidLinkMutation.mutate(bid.id)}
                        data-testid={`bid-link-${bid.id}`}
                        title={t('tendering.bid_link.copy_hint', {
                          defaultValue: 'A personal link where this firm enters its unit prices online',
                        })}
                      >
                        {t('tendering.bid_link.copy', { defaultValue: 'Copy bidder link' })}
                      </Button>
                    )}
                  </>
                )}
                {bid.status !== 'accepted' && bid.status !== 'rejected' && awardablePackage && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<Award size={14} />}
                    loading={awardMutation.isPending}
                    onClick={async () => {
                      // Say before the award what it does to the bill, with the
                      // count the success toast reports afterwards.
                      const preview = awardPreviewMessage(
                        awardPreview(bid.line_items ?? [], comparison?.rows ?? []),
                        t,
                      );
                      const ok = await confirm({
                        title: t('tendering.award_confirm_title', { defaultValue: 'Award contract?' }),
                        message: `${t('tendering.award_confirm_rates', {
                          defaultValue:
                            'Award this contract to {{company}}? The other bids are rejected. Where the winning bid is priced line by line and the BOQ is not locked, its rates are written into the BOQ. This action cannot be undone.',
                          company: bid.company_name,
                        })} ${preview}`,
                        confirmLabel: t('tendering.award', 'Award'),
                        variant: 'warning',
                      });
                      if (ok) awardMutation.mutate(bid.id);
                    }}
                    title={t('tendering.award_bid', 'Award this bid')}
                  >
                    {t('tendering.award', 'Award')}
                  </Button>
                )}
                {/* Decision documents — award letter for the winner, rejection
                    notice for the others, once a winner has been chosen. */}
                {bid.status === 'accepted' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<FileText size={14} />}
                    onClick={() => handleDownloadDecisionDoc(bid.id, 'award-letter', bid.company_name)}
                    title={t('tendering.award_letter_title', {
                      defaultValue: 'Download the letter of award (PDF)',
                    })}
                  >
                    {t('tendering.award_letter', { defaultValue: 'Award letter' })}
                  </Button>
                )}
                {bid.status === 'accepted' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<PenLine size={14} />}
                    aria-label={t('letter_templates.edit_text', { defaultValue: 'Edit text' })}
                    title={t('letter_templates.edit_text', { defaultValue: 'Edit text' })}
                    onClick={() => setLetterEdit({ bidId: bid.id, kind: 'award-letter', company: bid.company_name })}
                  />
                )}
                {bid.status === 'rejected' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<FileText size={14} />}
                    onClick={() => handleDownloadDecisionDoc(bid.id, 'rejection-letter', bid.company_name)}
                    title={t('tendering.rejection_letter_title', {
                      defaultValue: 'Download the rejection notice (PDF)',
                    })}
                  >
                    {t('tendering.rejection_letter', { defaultValue: 'Rejection notice' })}
                  </Button>
                )}
                {bid.status === 'rejected' && (
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<PenLine size={14} />}
                    aria-label={t('letter_templates.edit_text', { defaultValue: 'Edit text' })}
                    title={t('letter_templates.edit_text', { defaultValue: 'Edit text' })}
                    onClick={() => setLetterEdit({ bidId: bid.id, kind: 'rejection-letter', company: bid.company_name })}
                  />
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Comparison chart + table */}
      {activeTab === 'bids' && (
      <Card>
        <div ref={comparisonRef} className="flex items-center justify-between mb-4 scroll-mt-4" data-testid="bid-comparison-card">
          <h4 className="text-sm font-semibold text-content-primary flex items-center gap-2">
            <BarChart3 size={16} className="text-oe-blue" />
            {t('tendering.bid_comparison', 'Bid Comparison')}
            <VideoHint topic="bid-leveling" />
          </h4>
          <div className="flex items-center gap-1">
            <Button
              variant="secondary"
              size="sm"
              icon={<Upload size={14} />}
              onClick={() => handleDownloadWorkbook('comparison')}
              disabled={!comparison || comparison.bid_count === 0}
              title={t('tendering.export_comparison_xlsx_title', {
                defaultValue:
                  'Excel workbook: every line with each bidder\'s unit price and line total, the lowest price marked, missing prices and outliers flagged, and each bid total.',
              })}
            >
              {t('tendering.export_comparison_xlsx', { defaultValue: 'Excel' })}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Upload size={14} />}
              onClick={handleExport}
              title={t('tendering.export_comparison_csv_title', {
                defaultValue: 'Plain CSV of the unit prices, for other tools',
              })}
            >
              {t('tendering.export_comparison_csv', { defaultValue: 'CSV' })}
            </Button>
          </div>
        </div>
        {comparisonLoading ? (
          <SkeletonTable rows={4} columns={4} />
        ) : comparisonError && isSealedNotOpened(comparisonErr) ? (
          <SealedEmptyState />
        ) : comparisonError ? (
          <EmptyState
            icon={<AlertTriangle size={28} strokeWidth={1.5} />}
            title={t('common.error', { defaultValue: 'Error' })}
            description={t('tendering.comparison_load_error', {
              defaultValue: 'Failed to load the bid comparison. Please try again.',
            })}
          />
        ) : comparison ? (
          <>
            <BidComparisonTable comparison={comparison} currency={currency} />
          </>
        ) : null}
      </Card>
      )}

      {/* Distribution sub-tab */}
      {activeTab === 'distribution' && <DistributionPanel packageId={packageId} projectId={pkg?.project_id} />}

      {/* Addenda sub-tab */}
      {activeTab === 'addenda' && <AddendumList packageId={packageId} />}

      {/* Clarifications sub-tab */}
      {activeTab === 'clarifications' && <ClarificationsPanel packageId={packageId} />}

      {/* Price mirror sub-tab */}
      {activeTab === 'mirror' && <PriceMirrorTable packageId={packageId} currency={currency} />}

      {/* Leveling matrix sub-tab */}
      {activeTab === 'leveling' && (
        <LevelingMatrix packageId={packageId} currency={currency} />
      )}

      {/* Award record sub-tab — the written record of how this award was
          reached, assembled from the procedure. Mounted (and therefore
          fetched) only when the tab is opened. */}
      {activeTab === 'award' && (
        <AwardTermsPanel
          packageId={packageId}
          packageStatus={pkg.status}
          bids={pkg.bids}
          onAward={(bidId) => awardMutation.mutate(bidId)}
          awarding={awardMutation.isPending}
        />
      )}
      {activeTab === 'award-record' && <AwardRecordPanel packageId={packageId} />}

      {/* Award recommendation — see analysis.ts for the confidence rules */}
      {activeTab === 'bids' && recommendation && comparison && (() => {
        const { winner, runnerUp, confidence, reasonKey, belowMedianPct } =
          recommendation;
        const palette =
          confidence === 'high'
            ? 'border-semantic-success/20 bg-semantic-success-bg/30 text-semantic-success'
            : confidence === 'low'
              ? 'border-semantic-error/20 bg-semantic-error-bg/30 text-semantic-error'
              : 'border-semantic-warning/20 bg-semantic-warning-bg/30 text-semantic-warning';
        const Icon = confidence === 'low' ? AlertTriangle : Award;
        const confidenceLabel =
          confidence === 'high'
            ? t('tendering.confidence_high', 'High confidence')
            : confidence === 'low'
              ? t('tendering.confidence_low', 'Low confidence - review carefully')
              : t('tendering.confidence_medium', 'Medium confidence');
        const reasonText: Record<typeof reasonKey, string> = {
          single_bid: t('tendering.reason_single_bid', 'Only one eligible bid received.'),
          clear_winner: t('tendering.reason_clear_winner', 'Clearly the lowest competitive offer.'),
          narrow_gap: t('tendering.reason_narrow_gap', 'Winner and runner-up are within 2% - consider non-price factors.'),
          suspicious_low: t('tendering.reason_suspicious_low', 'Lowest bid is {{pct}}% below the median - verify scope and pricing before awarding.', { pct: belowMedianPct }),
        };
        return (
          <Card className={`border ${palette}`}>
            <div className="flex items-start gap-3">
              <Icon size={20} className="mt-0.5" />
              <div className="flex-1">
                <div className="flex items-center gap-2">
                  <p className="text-sm font-semibold">
                    {t('tendering.recommendation', 'Recommendation')}
                  </p>
                  <Badge
                    variant={
                      confidence === 'high'
                        ? 'success'
                        : confidence === 'low'
                          ? 'error'
                          : 'warning'
                    }
                    size="sm"
                  >
                    {confidenceLabel}
                  </Badge>
                </div>
                <p className="mt-1 text-xs text-content-secondary">
                  <strong>{winner.company_name}</strong>{' '}
                  {t('tendering.at', 'at')}{' '}
                  {formatCurrency(winner.total, winner.currency)}{' '}
                  (<DeviationBadge pct={winner.deviation_pct} />{' '}
                  {t('tendering.vs_budget', 'vs budget')})
                  {runnerUp && (
                    <>
                      {' · '}
                      {t('tendering.runner_up', 'Runner-up:')}{' '}
                      {runnerUp.company_name}{' '}
                      ({formatCurrency(runnerUp.total, runnerUp.currency)})
                    </>
                  )}
                </p>
                <p className="mt-1 text-xs text-content-tertiary">
                  {reasonText[reasonKey]}
                </p>
              </div>
            </div>
          </Card>
        );
      })()}

      {/* Add bid dialog */}
      {showAddBid && (
        <AddBidDialog
          packageId={packageId}
          projectId={pkg?.project_id}
          currency={currency}
          onClose={() => setShowAddBid(false)}
          onCreated={handleBidCreated}
        />
      )}
      {pricingBid && (
        <BuyerPricesDialog packageId={packageId} bid={pricingBid} onClose={() => setPricingBid(null)} />
      )}
      <X84ImportDialog
        open={showX84}
        onClose={() => setShowX84(false)}
        packageId={packageId}
        onImported={() => {
          handleBidCreated();
          handleBidImported();
        }}
      />
      {letterEdit && pkg?.project_id && (
        <LetterEditDialog
          open
          onClose={() => setLetterEdit(null)}
          packageId={packageId}
          projectId={pkg.project_id}
          bidId={letterEdit.bidId}
          kind={letterEdit.kind}
          company={letterEdit.company}
        />
      )}
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

/* ── How-it-works flow + module integrations ───────────────────────────── */

/** A compact inline link to a sibling module (keeps the flow copy readable). */
function ModLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="font-medium text-oe-blue-text hover:underline">
      {children}
    </Link>
  );
}

/**
 * One-glance explainer: what tendering does and how it connects to the rest of
 * the platform. A priced BOQ is packaged, issued to subcontractors, their bids
 * are collected and compared, and the winner is awarded, which writes rates
 * back to the BOQ and formalises a contract. Every connected module is a link.
 */
function HowTenderingWorks() {
  const { t } = useTranslation();

  const steps: { icon: ReactNode; title: string; desc: string }[] = [
    {
      icon: <Package size={14} className="text-oe-blue" />,
      title: t('tendering.how_step1_title', { defaultValue: 'Package from BOQ' }),
      desc: t('tendering.how_step1_desc', {
        defaultValue: 'Bundle priced BOQ positions into a bid package to take to market.',
      }),
    },
    {
      icon: <Send size={14} className="text-oe-blue" />,
      title: t('tendering.how_step2_title', { defaultValue: 'Issue to subcontractors' }),
      desc: t('tendering.how_step2_desc', {
        defaultValue: 'Send the package to a distribution list of subcontractors to invite offers.',
      }),
    },
    {
      icon: <Inbox size={14} className="text-oe-blue" />,
      title: t('tendering.how_step3_title', { defaultValue: 'Collect bids' }),
      desc: t('tendering.how_step3_desc', {
        defaultValue: 'Gather offers as they come in, each priced against the same scope.',
      }),
    },
    {
      icon: <BarChart3 size={14} className="text-oe-blue" />,
      title: t('tendering.how_step4_title', { defaultValue: 'Compare & level' }),
      desc: t('tendering.how_step4_desc', {
        defaultValue: 'Line offers up side by side, flag outliers and level the scope.',
      }),
    },
    {
      icon: <Award size={14} className="text-oe-blue" />,
      title: t('tendering.how_step5_title', { defaultValue: 'Award' }),
      desc: t('tendering.how_step5_desc', {
        defaultValue: 'Award the winner; rates write back to the BOQ and a contract follows.',
      }),
    },
  ];

  return (
    <CollapsibleSection
      storageKey="tendering.how"
      icon={<Network size={16} className="text-oe-blue" />}
      title={t('tendering.how_title', { defaultValue: 'How tendering fits together' })}
      subtitle={t('tendering.how_subtitle', {
        defaultValue: 'From a priced BOQ to an awarded contract, in five steps',
      })}
    >
      <p className="text-xs text-content-tertiary">
        {t('tendering.how_intro', {
          defaultValue:
            'Take a priced BOQ to market: package the work, invite subcontractors, compare their offers and award the winner, which writes the agreed rates back to the BOQ.',
        })}
      </p>

      <ol className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 2xl:flex 2xl:flex-row 2xl:items-stretch">
        {steps.map((s, i) => (
          <Fragment key={s.title}>
            <li className="flex-1 rounded-lg border border-border-light bg-surface-primary p-3">
              <div className="flex items-center gap-2">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-oe-blue-subtle">
                  {s.icon}
                </span>
                <span className="text-xs font-semibold text-content-primary">{s.title}</span>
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

      <div className="mt-3 border-t border-border-light pt-3 text-2xs text-content-tertiary">
        <span className="font-medium text-content-secondary">
          {t('tendering.how_connects', { defaultValue: 'Connects with:' })}
        </span>{' '}
        <ModLink to="/boq">{t('tendering.how_mod_boq', { defaultValue: 'BOQ' })}</ModLink> ·{' '}
        <ModLink to="/subcontractors">
          {t('tendering.how_mod_subs', { defaultValue: 'Subcontractors' })}
        </ModLink>{' '}
        ·{' '}
        <ModLink to="/contracts">
          {t('tendering.how_mod_contracts', { defaultValue: 'Contracts' })}
        </ModLink>{' '}
        ·{' '}
        <ModLink to="/reports">{t('tendering.how_mod_reports', { defaultValue: 'Reports' })}</ModLink>{' '}
        ·{' '}
        <ModLink to="/bid-management">
          {t('tendering.how_mod_bid_management', { defaultValue: 'Bid Management' })}
        </ModLink>{' '}
        ·{' '}
        <ModLink to={RFQ_LINK}>{t('tendering.how_mod_rfq', { defaultValue: 'RFQ Bidding' })}</ModLink>
      </div>
    </CollapsibleSection>
  );
}

/* ── Main Page ─────────────────────────────────────────────────────────── */

export function TenderingPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { activeProjectId, setActiveProject } = useProjectContextStore();

  const selectedProjectId = activeProjectId ?? '';
  const [selectedPackageId, setSelectedPackageId] = useState('');
  const [searchParams, setSearchParams] = useSearchParams();
  const [showCreateDialog, setShowCreateDialog] = useState(() => searchParams.get('new') === '1');
  const deepLinkPackageId = searchParams.get('package');

  // Fetch projects — used to resolve the active project's name + currency.
  // Project SELECTION happens in the global top bar, not here.
  const { data: projects } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  // Fetch BOQs for selected project (needed for create dialog)
  const { data: boqs } = useQuery({
    queryKey: ['boqs', selectedProjectId],
    queryFn: () => apiGet<BOQ[]>(`/v1/boq/boqs/?project_id=${selectedProjectId}`),
    enabled: !!selectedProjectId,
  });

  // Fetch packages for selected project
  const {
    data: packages,
    isLoading: packagesLoading,
    isError: packagesError,
    error: packagesErrorObj,
    refetch: refetchPackages,
  } = useQuery({
    queryKey: ['tendering-packages', selectedProjectId],
    queryFn: () =>
      apiGet<TenderPackage[]>(
        `/v1/bid-management/tenders/main-contract/packages/?project_id=${selectedProjectId}`,
      ),
    enabled: !!selectedProjectId,
  });

  // Consume a ?package=<id> deep link (e.g. from "Send to tender" in the BOQ
  // editor): open that package once it appears in the loaded list, then drop
  // the param so a later manual selection is not overridden on re-render.
  // A package of another project switches the project first, so a link from
  // the BOQ or the tenders card never lands on a list that lacks it.
  useEffect(() => {
    if (!deepLinkPackageId || !packages || packages.some((p) => p.id === deepLinkPackageId)) return;
    let live = true;
    apiGet<{ project_id?: string }>(`/v1/bid-management/tenders/main-contract/packages/${deepLinkPackageId}`)
      .then((pkg) => {
        if (live && pkg?.project_id && pkg.project_id !== selectedProjectId) {
          setActiveProject(pkg.project_id, projects?.find((p) => p.id === pkg.project_id)?.name ?? '');
        }
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [deepLinkPackageId, packages, projects, selectedProjectId, setActiveProject]);

  useEffect(() => {
    if (!searchParams.has('new')) return;
    setSearchParams(
      (prev) => {
        prev.delete('new');
        return prev;
      },
      { replace: true },
    );
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    if (!deepLinkPackageId) return;
    if (packages?.some((p) => p.id === deepLinkPackageId)) {
      setSelectedPackageId(deepLinkPackageId);
      setSearchParams(
        (prev) => {
          prev.delete('package');
          return prev;
        },
        { replace: true },
      );
    }
  }, [deepLinkPackageId, packages, setSearchParams]);

  const selectedProject = useMemo(
    () => projects?.find((p) => p.id === selectedProjectId),
    [projects, selectedProjectId],
  );

  // Currency comes from the selected project — never hardcoded (task #217).
  // Empty string when the project has none; formatCurrency then renders a
  // symbol-less number rather than mislabelling amounts as EUR.
  const currency = selectedProject?.currency || '';

  // Module Insights - the toggleable visualization panel for this module. Its
  // charts are built client-side from the packages already loaded; when the
  // project has none the panel draws nothing rather than inventing rows to fill
  // it. Open state and any user-built charts persist per module via
  // useModuleInsights.
  const insights = useModuleInsights('tendering');
  const { datasets: insightDatasets, builtins: insightBuiltins } = useMemo(
    () => buildTenderingInsights(packages ?? [], currency, t),
    [packages, currency, t],
  );

  const handlePackageCreated = useCallback(() => {
    queryClient.invalidateQueries({
      queryKey: ['tendering-packages', selectedProjectId],
    });
  }, [queryClient, selectedProjectId]);

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb items={[
        ...(selectedProject ? [{ label: selectedProject.name, to: `/projects/${selectedProject.id}` }] : []),
        { label: t('tendering.title', 'Tendering') },
      ]} />

      {/* Header — project selection lives in the global top bar; the page
          reads the shared project context, so there is no in-page project
          picker. */}
      <PageHeader
        srTitle={t('tendering.title', 'Tendering')}
        subtitle={t(
          'tendering.subtitle',
          'Manage bid packages, collect and compare subcontractor offers',
        )}
        actions={
          <>
            {/* Insights toggle - shows or hides this module's visualization
                panel. Leads the cluster so charts are one obvious click away. */}
            <InsightsToggleButton open={insights.open} onClick={insights.toggle} />
            {/* How it works guide - explains the package -> issue -> collect ->
                compare -> award flow. Leads the action cluster as the help pill;
                the CTA opens the New Tender Package dialog. */}
            <ModuleGuideButton
              content={tenderingGuide}
              onCta={() => {
                if (selectedProjectId) setShowCreateDialog(true);
              }}
            />
            <span title={!selectedProjectId ? t('tendering.select_project_first', { defaultValue: 'Select a project first' }) : undefined}>
              <Button
                variant="primary"
                icon={<Plus size={16} />}
                disabled={!selectedProjectId}
                onClick={() => setShowCreateDialog(true)}
                data-guide="tendering-new"
              >
                {t('tendering.new_package', 'New Tender Package')}
              </Button>
            </span>
          </>
        }
      />

      {/* Module Insights panel - toggled by the header button. Placed high and
          before the no-project gate so its charts are visible the moment the
          module opens. */}
      <InsightsPanel
        open={insights.open}
        title={t('tendering.insights.title', { defaultValue: 'Tendering insights' })}
        datasets={insightDatasets}
        builtins={insightBuiltins}
        custom={insights.custom}
        onAdd={insights.addCustom}
        onUpdate={insights.updateCustom}
        onRemove={insights.removeCustom}
        onCollapse={() => insights.setOpen(false)}
      />

      {/* Workflow explanation */}
      <DismissibleInfo
        storageKey="tendering"
        title={t('tendering.intro_title', {
          defaultValue: 'Take a priced BOQ to market and back',
        })}
        more={
          t('tendering.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('tendering.intro_more')} />
            : undefined
        }
        links={[
          {
            label: t('nav.boq', { defaultValue: 'BOQ' }),
            onClick: () => navigate('/boq'),
          },
          {
            label: t('nav.procurement', { defaultValue: 'Procurement' }),
            onClick: () => navigate('/procurement'),
          },
          {
            label: t('nav.contracts', { defaultValue: 'Contracts' }),
            onClick: () => navigate('/contracts'),
          },
          {
            label: t('nav.bid_management', { defaultValue: 'Bid Management' }),
            onClick: () => navigate('/bid-management'),
          },
          {
            label: t('nav.rfq_bidding', { defaultValue: 'RFQ Bidding' }),
            onClick: () => navigate(RFQ_LINK),
          },
        ]}
      >
        {t('tendering.intro_body', {
          defaultValue:
            'Build bid packages straight from a project BOQ, issue them to subcontractors, and compare offers side by side through Draft, Issued, Collecting, Evaluating and Awarded. Awarding a winner writes the agreed rates back to the BOQ and drafts a purchase order in Procurement, which is what sets this apart from the subcontractor-package flow in Bid Management.',
        })}
      </DismissibleInfo>

      <HowTenderingWorks />

      {selectedProjectId && boqs && boqs.length > 0 && (
        <ProcurementPlanPanel
          projectId={selectedProjectId}
          boqs={boqs}
          currency={currency}
          onOpenPackage={setSelectedPackageId}
          onSplit={handlePackageCreated}
        />
      )}

      {/* Empty state when no project chosen (page-internal selector above) */}
      {!selectedProjectId && (
        <RequiresProject
          emptyHint={t('tendering.select_project_desc', {
            defaultValue: 'Select a project and create a tender from a BOQ to get started',
          })}
        >
          {null}
        </RequiresProject>
      )}

      {/* Loading packages */}
      {selectedProjectId && packagesLoading && (
        <SkeletonTable rows={2} columns={4} />
      )}

      {/* Failed to load packages */}
      {selectedProjectId && !packagesLoading && packagesError && (
        <Card className="py-12">
          <RecoveryCard error={packagesErrorObj} onRetry={() => refetchPackages()} />
        </Card>
      )}

      {/* No packages */}
      {selectedProjectId && !packagesLoading && !packagesError && packages && packages.length === 0 && (
        <EmptyState
          icon={<FileText size={28} strokeWidth={1.5} />}
          title={t('tendering.no_packages', { defaultValue: 'No tenders yet' })}
          description={t('tendering.no_packages_description', {
            defaultValue: 'Create a tender from a BOQ to start collecting bids',
          })}
          action={{
            label: t('tendering.new_package', { defaultValue: 'New Tender Package' }),
            onClick: () => setShowCreateDialog(true),
          }}
        />
      )}

      {/* Packages list */}
      {packages && packages.length > 0 && (
        <div data-guide="tendering-packages">
          <h2 className="oe-card-title mb-3">
            {t('tendering.packages', 'Packages')}
          </h2>
          <div className="space-y-2">
            {packages.map((pkg) => (
              <PackageCard
                key={pkg.id}
                pkg={pkg}
                isSelected={selectedPackageId === pkg.id}
                onClick={() =>
                  setSelectedPackageId(
                    selectedPackageId === pkg.id ? '' : pkg.id,
                  )
                }
              />
            ))}
          </div>

          {/* Selected package detail */}
          {selectedPackageId && (
            <PackageDetail
              packageId={selectedPackageId}
              currency={currency}
              onDeleted={() => setSelectedPackageId('')}
            />
          )}
        </div>
      )}

      {/* Create package dialog */}
      {showCreateDialog && selectedProjectId && (
        <CreatePackageDialog
          projectId={selectedProjectId}
          boqs={boqs || []}
          onClose={() => setShowCreateDialog(false)}
          onCreated={handlePackageCreated}
        />
      )}
    </div>
  );
}
