// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { useState, useMemo, useCallback, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  FileText,
  Plus,
  Search,
  X,
  Loader2,
  Mail,
  Send,
  Clock,
  CheckCircle2,
  Pencil,
  Scale,
  Award,
} from 'lucide-react';
import { STATUS_ICON } from '@/shared/ui/icons/conceptIcons';
import { Link, useSearchParams } from 'react-router-dom';
import { PROCUREMENT_LINK, purchaseOrderDeepLink } from '@/shared/lib/awardChainLinks';
import { RelatedRecordLink } from '@/shared/ui/RelatedRecordLink';
import { fmtDate } from '@/shared/lib/formatters';
import { Badge, Breadcrumb, CollapsibleSection, ConfirmDialog, DismissibleInfo, EmptyState, StatCard, Button, WideModal } from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useHasPermission } from '@/shared/lib/permissionGates';
import type { BadgeVariant } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { TabBar, tabIds } from '@/shared/ui/TabBar';
import type { TabBarTab } from '@/shared/ui/TabBar';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { useActiveProjectId } from '@/shared/hooks/useActiveProjectId';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { fetchContacts, type Contact } from '@/features/contacts/api';
import {
  fetchRFQs,
  confirmBidScope,
  createRFQ,
  issueRFQ,
  sendRFQEmail,
  deleteRFQ,
  updateRFQ,
  fetchComparison,
  awardBid,
  type RFQ,
  type RFQStatus,
  type RFQEmailResult,
  RFQ_OPEN_STATUSES,
  RFQ_AWARDED_STATUSES,
  RFQ_FILTER_STATUSES,
  type RFQCreatePayload,
  type RFQUpdatePayload,
  type ComparisonResponse,
  type QuoteComparison,
} from './api';
import { useRfqAwardOrders, type RfqOrderLookup } from './useRfqAwardOrders';
import { BoqResourcePicker } from './BoqResourcePicker';
import { RfqInviteePicker, RfqLinesEditor } from './RfqEditorPanels';
import type { AwardLookup, AwardOrderLite } from '@/shared/hooks/useAwardOutcome';
import { designRecordName } from '@/shared/lib/designRecordName';

/** A bidder is stored as a contact id; this is how the page names it. */
type BidderName = (contactId: string) => string;

function contactDisplayName(contact: Contact | undefined): string | null {
  if (!contact) return null;
  return (
    contact.company_name ||
    contact.legal_name ||
    [contact.first_name, contact.last_name].filter(Boolean).join(' ') ||
    null
  );
}

/* ── Status badge mapping ─────────────────────────────────────────────── */

const STATUS_BADGE: Record<RFQStatus, BadgeVariant> = {
  draft: 'neutral',
  published: 'blue',
  bids_received: 'purple',
  awarded: 'success',
  po_issued: 'success',
  completed: 'neutral',
  cancelled: 'error',
  issued: 'blue',
  evaluating: 'purple',
  closed: 'neutral',
};

function statusLabel(status: RFQStatus, t: (k: string, o?: Record<string, unknown>) => string): string {
  const labels: Record<RFQStatus, string> = {
    draft: t('rfq_bidding.status_draft', { defaultValue: 'Draft' }),
    // The page's own verb for publishing is "Issue", so the published status
    // reads as issued, under the key already translated for it.
    published: t('rfq_bidding.status_issued', { defaultValue: 'Issued' }),
    bids_received: t('rfq_bidding.status_bids_received', { defaultValue: 'Bids received' }),
    awarded: t('rfq_bidding.status_awarded', { defaultValue: 'Awarded' }),
    po_issued: t('rfq_bidding.status_po_issued', { defaultValue: 'PO issued' }),
    completed: t('rfq_bidding.status_completed', { defaultValue: 'Completed' }),
    cancelled: t('rfq_bidding.status_cancelled', { defaultValue: 'Cancelled' }),
    issued: t('rfq_bidding.status_issued', { defaultValue: 'Issued' }),
    evaluating: t('rfq_bidding.status_evaluating', { defaultValue: 'Evaluating' }),
    closed: t('rfq_bidding.status_closed', { defaultValue: 'Closed' }),
  };
  return labels[status] ?? status;
}

/* ── Tab identifiers ──────────────────────────────────────────────────── */

type RFQTab = 'list' | 'comparison' | 'awards';

const TAB_IDS = tabIds('rfq-bidding');

/* ── Explainer ────────────────────────────────────────────────────────── */

/** Statuses whose header (title, description, due date) the RFQ screen offers to edit. */
const RFQ_EDITABLE_STATUSES: ReadonlySet<RFQStatus> = new Set<RFQStatus>([
  'draft',
  'published',
  'issued',
  'bids_received',
  'evaluating',
]);

function RFQBiddingExplainer() {
  const { t } = useTranslation();

  const steps = [
    {
      num: 1,
      title: t('rfq_bidding.flow_step_1', { defaultValue: 'Draft the RFQ' }),
      desc: t('rfq_bidding.flow_step_1_desc', {
        defaultValue:
          'Describe the scope, set a due date and list the vendors you want to invite. The RFQ stays in draft until you are ready.',
      }),
    },
    {
      num: 2,
      title: t('rfq_bidding.flow_step_2', { defaultValue: 'Issue to vendors' }),
      desc: t('rfq_bidding.flow_step_2_desc', {
        defaultValue:
          'Issue the RFQ and vendors receive an invitation to bid. They submit pricing against each scope line before the due date.',
      }),
    },
    {
      num: 3,
      title: t('rfq_bidding.flow_step_3', { defaultValue: 'Compare bids' }),
      desc: t('rfq_bidding.flow_step_3_desc', {
        defaultValue:
          'Open the comparison matrix to see every vendor side by side, line by line. The lowest total is highlighted automatically.',
      }),
    },
    {
      num: 4,
      title: t('rfq_bidding.flow_step_4', { defaultValue: 'Award and track' }),
      desc: t('rfq_bidding.flow_step_4_desc', {
        defaultValue:
          'Select the winning bid, and the award is recorded with the vendor, amount and date. Past awards are available for audit on the Awards tab.',
      }),
    },
  ];

  return (
    <CollapsibleSection
      storageKey="rfq_bidding.how"
      icon={<FileText size={16} className="text-oe-blue" />}
      title={t('rfq_bidding.flow_title', { defaultValue: 'How RFQ bidding works' })}
    >
      <p className="text-xs text-content-tertiary">
        {t('rfq_bidding.flow_intro', {
          defaultValue:
            'Create a request for quotation, send it to vendors, collect and compare their bids, then award the best offer - all in one place.',
        })}
      </p>
      <ol className="mt-3 space-y-2">
        {steps.map((s) => (
          <li key={s.num} className="flex gap-3 text-xs">
            <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-oe-blue/10 text-2xs font-semibold text-oe-blue-text">
              {s.num}
            </span>
            <div>
              <span className="font-medium text-content-primary">{s.title}</span>
              <span className="text-content-tertiary"> - {s.desc}</span>
            </div>
          </li>
        ))}
      </ol>
      <div className="mt-3 border-t border-border-light pt-3 text-2xs text-content-tertiary">
        <span className="font-medium text-content-secondary">
          {t('rfq_bidding.flow_related', { defaultValue: 'Related:' })}
        </span>{' '}
        <Link to="/tenders" className="font-medium text-oe-blue-text hover:underline">
          {t('rfq_bidding.mod_tendering', { defaultValue: 'Tendering' })}
        </Link>
        {' · '}
        <Link to="/bid-management" className="font-medium text-oe-blue-text hover:underline">
          {t('rfq_bidding.mod_bid_management', { defaultValue: 'Bid Management' })}
        </Link>
        {' · '}
        <Link to="/contracts" className="font-medium text-oe-blue-text hover:underline">
          {t('rfq_bidding.mod_contracts', { defaultValue: 'Contracts' })}
        </Link>
        {' · '}
        <Link to="/subcontractors" className="font-medium text-oe-blue-text hover:underline">
          {t('rfq_bidding.mod_subcontractors', { defaultValue: 'Subcontractors' })}
        </Link>
        {' · '}
        <Link to={PROCUREMENT_LINK} className="font-medium text-oe-blue-text hover:underline">
          {t('rfq_bidding.mod_procurement', { defaultValue: 'Procurement' })}
        </Link>
      </div>
    </CollapsibleSection>
  );
}

/* ── Page component ───────────────────────────────────────────────────── */

export function RFQBiddingPage() {
  const { t } = useTranslation();
  const projectId = useActiveProjectId();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  // Tab state
  const [activeTab, setActiveTab] = useState<RFQTab>('list');

  // Search / filter
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<RFQStatus | ''>('');

  // Dialog state
  const [showCreate, setShowCreate] = useState(false);
  const [editingRfq, setEditingRfq] = useState<RFQ | null>(null);
  const canEdit = useHasPermission('rfq.update');

  // Comparison selection
  const [comparisonRfqId, setComparisonRfqId] = useState<string | null>(null);

  // The RFQ awarded on this screen, so the Awards tab keeps looking for the
  // purchase order its award drafts until that order appears.
  const [justAwardedRfqId, setJustAwardedRfqId] = useState<string | null>(null);

  // `?rfq=<id>` opens the register on one RFQ: the tab it lives on, marked.
  // A purchase order drafted from an award links back here this way.
  const [searchParams] = useSearchParams();
  const focusRfqId = searchParams.get('rfq');
  const appliedFocusRef = useRef<string | null>(null);

  // ── Data fetching ─────────────────────────────────────────────────────

  const { data: rfqPage, isLoading: rfqLoading, error: rfqError } = useQuery({
    queryKey: ['rfq-bidding', projectId, statusFilter],
    queryFn: () => fetchRFQs(projectId || undefined, statusFilter || undefined),
    enabled: !!projectId,
    staleTime: 30_000,
  });

  const rfqs = rfqPage?.items ?? [];
  const rfqTotal = rfqPage?.total ?? 0;

  // Every RFQ in the list carries its own bids, so the awards need no second
  // request. Bidders are contact ids; one shared page of contacts names them,
  // and an id that is not on it is shown as it is rather than hidden.
  const { data: contactsPage } = useQuery({
    queryKey: ['rfq-bidding', 'bidder-contacts'],
    queryFn: () => fetchContacts({ limit: 500 }),
    enabled: !!projectId,
    staleTime: 5 * 60_000,
  });

  const bidderName = useCallback<BidderName>(
    (contactId) =>
      contactDisplayName((contactsPage?.items ?? []).find((c) => c.id === contactId)) ?? contactId,
    [contactsPage],
  );

  const { data: comparison, isLoading: comparisonLoading } = useQuery({
    queryKey: ['rfq-bidding-comparison', comparisonRfqId],
    queryFn: () => fetchComparison(comparisonRfqId!),
    enabled: !!comparisonRfqId,
    staleTime: 30_000,
  });

  // ── Statistics ────────────────────────────────────────────────────────

  const stats = useMemo(() => {
    const total = rfqs.length;
    const open = rfqs.filter((r) => RFQ_OPEN_STATUSES.has(r.status)).length;
    const awarded = rfqs.filter((r) => RFQ_AWARDED_STATUSES.has(r.status)).length;
    return { total, open, awarded };
  }, [rfqs]);

  // ── Filtered list ─────────────────────────────────────────────────────

  const filtered = useMemo(() => {
    if (!search) return rfqs;
    const q = search.toLowerCase();
    return rfqs.filter(
      (r) =>
        r.title.toLowerCase().includes(q) ||
        r.description?.toLowerCase().includes(q),
    );
  }, [rfqs, search]);

  // ── Award tracking data ───────────────────────────────────────────────

  const awardedRfqs = useMemo(
    () => rfqs.filter((r) => RFQ_AWARDED_STATUSES.has(r.status)),
    [rfqs],
  );

  // The purchase order each award drafted, read once for the whole tab.
  const orderFor = useRfqAwardOrders(
    projectId,
    activeTab === 'awards' && awardedRfqs.length > 0,
    justAwardedRfqId,
  );

  useEffect(() => {
    if (!focusRfqId || appliedFocusRef.current === focusRfqId) return;
    const target = rfqs.find((r) => r.id === focusRfqId);
    if (!target) return;
    appliedFocusRef.current = focusRfqId;
    setActiveTab(RFQ_AWARDED_STATUSES.has(target.status) ? 'awards' : 'list');
  }, [focusRfqId, rfqs]);

  // ── Mutations ─────────────────────────────────────────────────────────

  const createMutation = useMutation({
    mutationFn: (payload: RFQCreatePayload) => createRFQ(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      setShowCreate(false);
      addToast({ type: 'success', title: t('rfq_bidding.created_success', { defaultValue: 'RFQ created successfully' }) });
    },
    onError: (err: unknown) => {
      addToast({
        type: 'error',
        title: t('rfq_bidding.created_error', { defaultValue: 'Failed to create RFQ' }),
        message: getErrorMessage(err),
      });
    },
  });

  const issueMutation = useMutation({
    mutationFn: (id: string) => issueRFQ(id),
    onSuccess: (rfq) => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      const mail = rfq?.email_result;
      addToast({
        type: mail && !everyoneMailed(mail) ? 'warning' : 'success',
        title: t('rfq_bidding.issued_success', { defaultValue: 'RFQ issued to vendors' }),
        message: mail ? emailSummary(mail, t) : undefined,
      });
    },
    onError: () => {
      addToast({ type: 'error', title: t('rfq_bidding.issued_error', { defaultValue: 'Failed to issue RFQ' }) });
    },
  });

  const emailMutation = useMutation({
    mutationFn: (id: string) => sendRFQEmail(id),
    onSuccess: (rfq) => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      const mail = rfq.email_result;
      if (!mail) return;
      addToast({ type: everyoneMailed(mail) ? 'success' : 'warning', title: emailSummary(mail, t) });
    },
    onError: (err: unknown) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: RFQUpdatePayload }) => updateRFQ(id, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      setEditingRfq(null);
      addToast({ type: 'success', title: t('rfq_bidding.updated_success', { defaultValue: 'RFQ updated' }) });
    },
    onError: (err: unknown) => {
      addToast({
        type: 'error',
        title: t('rfq_bidding.updated_error', { defaultValue: 'Failed to update RFQ' }),
        message: getErrorMessage(err),
      });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteRFQ(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      addToast({ type: 'success', title: t('rfq_bidding.deleted_success', { defaultValue: 'RFQ deleted' }) });
    },
    onError: () => {
      addToast({ type: 'error', title: t('rfq_bidding.deleted_error', { defaultValue: 'Failed to delete RFQ' }) });
    },
  });

  const awardMutation = useMutation({
    mutationFn: (bidId: string) => awardBid(bidId),
    onSuccess: (bid) => {
      setJustAwardedRfqId(bid?.rfq_id ?? null);
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding-comparison'] });
      addToast({ type: 'success', title: t('rfq_bidding.award_success', { defaultValue: 'Bid awarded successfully' }) });
    },
    onError: () => {
      addToast({ type: 'error', title: t('rfq_bidding.award_error', { defaultValue: 'Failed to award bid' }) });
    },
  });

  const scopeMutation = useMutation({
    mutationFn: (bidId: string) => confirmBidScope(bidId, true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding-comparison'] });
      addToast({ type: 'success', title: t('rfq_bidding.scope_confirm_done', { defaultValue: 'Scope confirmed, quote added to the ranking' }) });
    },
    onError: () => {
      addToast({ type: 'error', title: t('rfq_bidding.scope_confirm_error', { defaultValue: 'Could not confirm the scope' }) });
    },
  });

  // ── Tabs definition ───────────────────────────────────────────────────

  const tabs: TabBarTab<RFQTab>[] = useMemo(() => [
    {
      id: 'list',
      label: t('rfq_bidding.tab_list', { defaultValue: 'RFQ List' }),
      icon: <FileText className="h-4 w-4" />,
      badge: rfqTotal > 0 ? (
        <Badge variant="neutral" size="sm">{rfqTotal}</Badge>
      ) : undefined,
    },
    {
      id: 'comparison',
      label: t('rfq_bidding.tab_comparison', { defaultValue: 'Bid Comparison' }),
      icon: <Scale className="h-4 w-4" />,
    },
    {
      id: 'awards',
      label: t('rfq_bidding.tab_awards', { defaultValue: 'Awards' }),
      icon: <Award className="h-4 w-4" />,
      badge: stats.awarded > 0 ? (
        <Badge variant="success" size="sm">{stats.awarded}</Badge>
      ) : undefined,
    },
  ], [t, rfqTotal, stats.awarded]);

  // ── Handlers ──────────────────────────────────────────────────────────

  const handleCreateSubmit = useCallback(
    (payload: RFQCreatePayload) => {
      createMutation.mutate(payload);
    },
    [createMutation],
  );

  const { confirm, ...confirmProps } = useConfirm();

  // Issuing cannot be undone: the server deletes only drafts. An RFQ with no
  // scope lines gives vendors nothing to price, so it is not offered at all.
  const handleIssue = useCallback(
    async (rfq: RFQ) => {
      if ((rfq.lines?.length ?? 0) === 0) return;
      const ok = await confirm({
        title: t('rfq_bidding.issue_confirm_title', { defaultValue: 'Issue this RFQ?' }),
        message: t('rfq_bidding.issue_confirm_message', {
          defaultValue:
            'Vendors can bid once it is issued. An issued RFQ is no longer a draft and cannot be deleted.',
        }),
        confirmLabel: t('rfq_bidding.issue', { defaultValue: 'Issue' }),
        variant: 'warning',
      });
      if (ok) issueMutation.mutate(rfq.id);
    },
    [confirm, issueMutation, t],
  );

  // ── No-project guard (all hooks above) ────────────────────────────────

  if (!projectId) {
    return (
      <div className="space-y-5">
        <Breadcrumb
          items={[{ label: t('nav.rfq_bidding', { defaultValue: 'RFQ Bidding' }) }]}
        />
        <PageHeader
          srTitle={t('rfq_bidding.title', { defaultValue: 'RFQ Bidding' })}
          subtitle={t('rfq_bidding.subtitle', {
            defaultValue: 'Manage requests for quotation, compare bids and track awards',
          })}
        />
        <DismissibleInfo
          storageKey="rfq-bidding"
          title={t('rfq_bidding.intro_title', { defaultValue: 'Compare supplier bids side by side' })}
        >
          {t('rfq_bidding.intro_body', { defaultValue: 'Send a request for quotation to several suppliers, collect their prices in one place, compare the bids and award the winner. The award can be turned into a purchase order.' })}
        </DismissibleInfo>
        <RFQBiddingExplainer />
        <EmptyState
          icon={<FileText className="h-12 w-12" />}
          title={t('rfq_bidding.no_project', { defaultValue: 'Select a project' })}
          description={t('rfq_bidding.no_project_desc', {
            defaultValue: 'Choose a project from the header to manage its RFQs.',
          })}
        />
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <Breadcrumb
        items={[{ label: t('nav.rfq_bidding', { defaultValue: 'RFQ Bidding' }) }]}
      />
      <PageHeader
        srTitle={t('rfq_bidding.title', { defaultValue: 'RFQ Bidding' })}
        subtitle={t('rfq_bidding.subtitle', {
          defaultValue: 'Manage requests for quotation, compare bids and track awards',
        })}
        actions={
          <Button variant="primary" onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4" aria-hidden />
            {t('rfq_bidding.create', { defaultValue: 'New RFQ' })}
          </Button>
        }
      />

      <DismissibleInfo
        storageKey="rfq-bidding"
        title={t('rfq_bidding.intro_title', { defaultValue: 'Compare supplier bids side by side' })}
      >
        {t('rfq_bidding.intro_body', { defaultValue: 'Send a request for quotation to several suppliers, collect their prices in one place, compare the bids and award the winner. The award can be turned into a purchase order.' })}
      </DismissibleInfo>

      {/* Statistics cards */}
      {!rfqLoading && rfqs.length > 0 && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <StatCard
            label={t('rfq_bidding.stat_total', { defaultValue: 'Total RFQs' })}
            value={stats.total}
            icon={FileText}
            tone="blue"
          />
          <StatCard
            label={t('rfq_bidding.stat_open', { defaultValue: 'Open' })}
            value={stats.open}
            icon={Clock}
            tone="warning"
            tintValue={stats.open > 0}
          />
          <StatCard
            label={t('rfq_bidding.stat_awarded', { defaultValue: 'Awarded' })}
            value={stats.awarded}
            icon={Award}
            tone="success"
            tintValue={stats.awarded > 0}
          />
        </div>
      )}

      <RFQBiddingExplainer />

      {/* Tab bar */}
      <TabBar
        tabs={tabs}
        activeId={activeTab}
        onChange={setActiveTab}
        ariaLabel={t('rfq_bidding.tabs_label', { defaultValue: 'RFQ Bidding tabs' })}
      />

      {/* Tab panels */}
      {activeTab === 'list' && (
        <div
          role="tabpanel"
          id={TAB_IDS.panelId('list')}
          aria-labelledby={TAB_IDS.tabId('list')}
        >
          <RFQListPanel
            rfqs={filtered}
            isLoading={rfqLoading}
            error={rfqError}
            search={search}
            onSearchChange={setSearch}
            statusFilter={statusFilter}
            onStatusFilterChange={setStatusFilter}
            onIssue={handleIssue}
            onSendEmail={canEdit ? (id) => emailMutation.mutate(id) : undefined}
            sendingEmail={emailMutation.isPending}
            onDelete={(id) => deleteMutation.mutate(id)}
            onEdit={canEdit ? setEditingRfq : undefined}
            onSelectForComparison={(id) => {
              setComparisonRfqId(id);
              setActiveTab('comparison');
            }}
            focusRfqId={focusRfqId}
            t={t}
          />
        </div>
      )}

      {activeTab === 'comparison' && (
        <div
          role="tabpanel"
          id={TAB_IDS.panelId('comparison')}
          aria-labelledby={TAB_IDS.tabId('comparison')}
        >
          <ComparisonPanel
            rfqs={rfqs}
            selectedRfqId={comparisonRfqId}
            onSelectRfq={setComparisonRfqId}
            comparison={comparison ?? null}
            isLoading={comparisonLoading}
            onAward={(bidId) => awardMutation.mutate(bidId)}
            awarding={awardMutation.isPending}
            onConfirmScope={(bidId) => scopeMutation.mutate(bidId)}
            confirmingScope={scopeMutation.isPending}
            bidderName={bidderName}
            t={t}
          />
        </div>
      )}

      {activeTab === 'awards' && (
        <div
          role="tabpanel"
          id={TAB_IDS.panelId('awards')}
          aria-labelledby={TAB_IDS.tabId('awards')}
        >
          <AwardsPanel
            rfqs={awardedRfqs}
            bidderName={bidderName}
            orderFor={orderFor}
            focusRfqId={focusRfqId}
            t={t}
          />
        </div>
      )}

      {/* Create RFQ dialog */}
      {showCreate && (
        <CreateRFQDialog
          projectId={projectId}
          onSubmit={handleCreateSubmit}
          onClose={() => setShowCreate(false)}
          loading={createMutation.isPending}
          t={t}
        />
      )}

      {editingRfq && (
        <CreateRFQDialog
          projectId={projectId}
          editing={rfqs.find((r) => r.id === editingRfq.id) ?? editingRfq}
          onSubmit={() => undefined}
          onUpdate={(payload) => updateMutation.mutate({ id: editingRfq.id, payload })}
          onClose={() => setEditingRfq(null)}
          loading={updateMutation.isPending}
          t={t}
        />
      )}

      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

/* ── RFQ List panel ───────────────────────────────────────────────────── */

function RFQListPanel({
  rfqs,
  isLoading,
  error,
  search,
  onSearchChange,
  statusFilter,
  onStatusFilterChange,
  onIssue,
  onSendEmail,
  sendingEmail,
  onDelete,
  onEdit,
  onSelectForComparison,
  focusRfqId,
  t,
}: {
  rfqs: RFQ[];
  isLoading: boolean;
  error: Error | null;
  search: string;
  onSearchChange: (v: string) => void;
  statusFilter: RFQStatus | '';
  onStatusFilterChange: (v: RFQStatus | '') => void;
  onIssue: (rfq: RFQ) => void;
  /** Absent when the signed-in role may not send an RFQ. */
  onSendEmail?: (id: string) => void;
  sendingEmail: boolean;
  onDelete: (id: string) => void;
  /** Absent when the signed-in role may not edit an RFQ. */
  onEdit?: (rfq: RFQ) => void;
  onSelectForComparison: (id: string) => void;
  focusRfqId: string | null;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  const ALL_STATUSES = RFQ_FILTER_STATUSES;
  useScrollToFocused(focusRfqId, rfqs.length);

  return (
    <div className="space-y-3">
      {/* Filter bar */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-[200px] flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-content-tertiary" />
          <input
            type="text"
            placeholder={t('rfq_bidding.search', { defaultValue: 'Search RFQs...' })}
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            className="oe-input ps-10"
          />
          {search && (
            <button
              onClick={() => onSearchChange('')}
              className="absolute right-3 top-1/2 -translate-y-1/2"
              aria-label={t('common.clear_search', { defaultValue: 'Clear search' })}
            >
              <X className="h-4 w-4 text-content-tertiary hover:text-content-secondary" aria-hidden />
            </button>
          )}
        </div>
        <select
          value={statusFilter}
          onChange={(e) => onStatusFilterChange(e.target.value as RFQStatus | '')}
          className="oe-select"
        >
          <option value="">{t('rfq_bidding.all_statuses', { defaultValue: 'All statuses' })}</option>
          {ALL_STATUSES.map((s) => (
            <option key={s} value={s}>{statusLabel(s, t)}</option>
          ))}
        </select>
      </div>

      {/* Loading */}
      {isLoading && (
        <div className="flex items-center justify-center py-16 text-content-tertiary">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" />
          {t('common.loading', { defaultValue: 'Loading...' })}
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="rounded-lg border border-semantic-error/30 bg-semantic-error-bg p-4 text-sm text-semantic-error">
          {t('rfq_bidding.load_error', { defaultValue: 'Could not load RFQs' })}
        </div>
      )}

      {/* Empty */}
      {!isLoading && !error && rfqs.length === 0 && (
        <EmptyState
          icon={<FileText className="h-12 w-12" />}
          title={t('rfq_bidding.empty', { defaultValue: 'No RFQs yet' })}
          description={t('rfq_bidding.empty_desc', {
            defaultValue: 'Create your first request for quotation to start collecting bids.',
          })}
        />
      )}

      {/* RFQ rows */}
      {!isLoading && rfqs.length > 0 && (
        <div className="space-y-2">
          {rfqs.map((rfq) => (
            <div
              key={rfq.id}
              id={rfqCardId(rfq.id)}
              data-focused={rfq.id === focusRfqId ? 'true' : undefined}
              className={clsx(
                'flex items-center gap-4 rounded-xl border border-border-light bg-surface-elevated/90 px-4 py-3 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm',
                rfq.id === focusRfqId && 'ring-2 ring-oe-blue/60',
              )}
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-content-primary">{designRecordName(t, rfq.title)}</span>
                  <Badge variant={STATUS_BADGE[rfq.status]} icon={STATUS_ICON[rfq.status]} size="sm">
                    {statusLabel(rfq.status, t)}
                  </Badge>
                </div>
                {rfq.description && (
                  <p className="mt-0.5 truncate text-xs text-content-secondary">{rfq.description}</p>
                )}
                <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs text-content-tertiary">
                  {rfq.submission_deadline && (
                    <span className="flex items-center gap-1">
                      <Clock className="h-3 w-3" aria-hidden />
                      {t('rfq_bidding.due', { defaultValue: 'Due' })}: {fmtDate(rfq.submission_deadline)}
                    </span>
                  )}
                  <span>
                    {t('rfq_bidding.vendors_count', {
                      defaultValue: '{{count}} vendors',
                      count: rfq.issued_to_contacts?.length ?? 0,
                    })}
                  </span>
                  <span>
                    {t('rfq_bidding.bids_count', { defaultValue: '{{count}} bids', count: rfq.bids?.length ?? 0 })}
                  </span>
                </div>
              </div>

              {/* Actions */}
              <div className="flex shrink-0 items-center gap-1.5">
                {rfq.status === 'draft' && (
                  <button
                    onClick={() => onIssue(rfq)}
                    // Issuing is one way: the RFQ can no longer be deleted, and
                    // with no scope lines no vendor has anything to price.
                    disabled={(rfq.lines?.length ?? 0) === 0}
                    className="flex items-center gap-1 rounded-lg bg-oe-blue px-2.5 py-1.5 text-xs font-medium text-white
                      hover:bg-oe-blue/90 transition-colors disabled:cursor-not-allowed disabled:opacity-40"
                    title={
                      (rfq.lines?.length ?? 0) === 0
                        ? t('rfq_bidding.issue_needs_scope', {
                            defaultValue: 'Add at least one scope line before issuing',
                          })
                        : t('rfq_bidding.issue_action', { defaultValue: 'Issue to vendors' })
                    }
                  >
                    <Send className="h-3 w-3" aria-hidden />
                    {t('rfq_bidding.issue', { defaultValue: 'Issue' })}
                  </button>
                )}
                {onSendEmail && RFQ_OPEN_STATUSES.has(rfq.status) && (rfq.issued_to_contacts?.length ?? 0) > 0 && (
                  <button
                    type="button"
                    onClick={() => onSendEmail(rfq.id)}
                    disabled={sendingEmail}
                    className="rounded-lg border border-border-light px-2 py-1.5 text-xs text-content-tertiary
                      hover:bg-surface-secondary hover:text-content-primary transition-colors disabled:opacity-40"
                    title={t('offers.send_email', { defaultValue: 'Send by e-mail' })}
                    aria-label={t('offers.send_email', { defaultValue: 'Send by e-mail' })}
                  >
                    <Mail className="h-3.5 w-3.5" aria-hidden />
                  </button>
                )}
                {RFQ_OPEN_STATUSES.has(rfq.status) && (
                  <button
                    onClick={() => onSelectForComparison(rfq.id)}
                    className="flex items-center gap-1 rounded-lg border border-border-light px-2.5 py-1.5 text-xs
                      font-medium text-content-secondary hover:bg-surface-secondary transition-colors"
                    title={t('rfq_bidding.compare_bids', { defaultValue: 'Compare bids' })}
                  >
                    <Scale className="h-3 w-3" aria-hidden />
                    {t('rfq_bidding.compare', { defaultValue: 'Compare' })}
                  </button>
                )}
                {onEdit && RFQ_EDITABLE_STATUSES.has(rfq.status) && (
                  <button
                    onClick={() => onEdit(rfq)}
                    className="rounded-lg border border-border-light px-2 py-1.5 text-xs text-content-tertiary
                      hover:bg-surface-secondary hover:text-content-primary transition-colors"
                    title={t('rfq_bidding.edit_action', { defaultValue: 'Edit RFQ' })}
                    aria-label={t('rfq_bidding.edit_action', { defaultValue: 'Edit RFQ' })}
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden />
                  </button>
                )}
                {rfq.status === 'draft' && (
                  <button
                    onClick={() => onDelete(rfq.id)}
                    className="rounded-lg border border-border-light px-2 py-1.5 text-xs text-content-tertiary
                      hover:border-semantic-error/40 hover:text-semantic-error transition-colors"
                    title={t('rfq_bidding.delete_action', { defaultValue: 'Delete RFQ' })}
                  >
                    <X className="h-3.5 w-3.5" aria-hidden />
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* ── Comparison panel ─────────────────────────────────────────────────── */

function ComparisonPanel({
  rfqs,
  selectedRfqId,
  onSelectRfq,
  comparison,
  isLoading,
  onAward,
  awarding,
  onConfirmScope,
  confirmingScope,
  bidderName,
  t,
}: {
  rfqs: RFQ[];
  selectedRfqId: string | null;
  onSelectRfq: (id: string | null) => void;
  comparison: ComparisonResponse | null;
  isLoading: boolean;
  onAward: (bidId: string) => void;
  awarding: boolean;
  onConfirmScope: (bidId: string) => void;
  confirmingScope: boolean;
  bidderName: BidderName;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  // Only show RFQs that have bids to compare
  const comparableRfqs = rfqs.filter(
    (r) => RFQ_OPEN_STATUSES.has(r.status) || RFQ_AWARDED_STATUSES.has(r.status),
  );
  const quoteCount = comparison ? comparison.ranked.length + comparison.excluded.length : 0;

  return (
    <div className="space-y-4">
      {/* RFQ selector */}
      <div className="flex items-center gap-3">
        <label className="oe-label">
          {t('rfq_bidding.select_rfq', { defaultValue: 'Select RFQ' })}:
        </label>
        <select
          value={selectedRfqId ?? ''}
          onChange={(e) => onSelectRfq(e.target.value || null)}
          className="oe-select"
        >
          <option value="">{t('rfq_bidding.choose_rfq', { defaultValue: 'Choose an RFQ...' })}</option>
          {comparableRfqs.map((r) => (
            <option key={r.id} value={r.id}>{designRecordName(t, r.title)}</option>
          ))}
        </select>
      </div>

      {/* No selection */}
      {!selectedRfqId && (
        <EmptyState
          icon={<Scale className="h-5 w-5" />}
          title={t('rfq_bidding.no_rfq_selected', { defaultValue: 'Select an RFQ to compare bids' })}
          description={t('rfq_bidding.no_rfq_selected_desc', {
            defaultValue: 'Choose an RFQ from the dropdown above to see a side-by-side bid comparison.',
          })}
        />
      )}

      {/* Loading */}
      {selectedRfqId && isLoading && (
        <div className="flex items-center justify-center py-16 text-content-tertiary">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" />
          {t('common.loading', { defaultValue: 'Loading...' })}
        </div>
      )}

      {/* Ranked and excluded quotes */}
      {selectedRfqId && !isLoading && comparison && quoteCount > 0 && (
        <ComparisonTable
          comparison={comparison}
          onAward={onAward}
          awarding={awarding}
          onConfirmScope={onConfirmScope}
          confirmingScope={confirmingScope}
          bidderName={bidderName}
          t={t}
        />
      )}

      {/* No bids */}
      {selectedRfqId && !isLoading && comparison && quoteCount === 0 && (
        <EmptyState
          icon={<Scale className="h-5 w-5" />}
          title={t('rfq_bidding.no_bids', { defaultValue: 'No bids received yet' })}
          description={t('rfq_bidding.no_bids_desc', {
            defaultValue: 'Bids will appear here once vendors submit their quotations.',
          })}
        />
      )}
    </div>
  );
}

/* ── Comparison table ─────────────────────────────────────────────────── */

/**
 * The server's comparison: every quote restated on the RFQ's basis currency,
 * the comparable ones ranked, the rest listed with the reason they could not
 * be ranked. Only a ranked quote can be awarded; the server refuses the others.
 */
function ComparisonTable({
  comparison,
  onAward,
  awarding,
  onConfirmScope,
  confirmingScope,
  bidderName,
  t,
}: {
  comparison: ComparisonResponse;
  onAward: (bidId: string) => void;
  awarding: boolean;
  onConfirmScope: (bidId: string) => void;
  confirmingScope: boolean;
  bidderName: BidderName;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  const showScore = comparison.ranked.some((q) => q.total_score != null);

  return (
    <div className="space-y-4">
      {comparison.ranked.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-border-light">
          <table className="oe-table">
            <thead>
              <tr className="bg-surface-secondary text-content-secondary">
                <th>
                  {t('rfq_bidding.col_rank', { defaultValue: 'Rank' })}
                </th>
                <th>
                  {t('rfq_bidding.col_bidder', { defaultValue: 'Bidder' })}
                </th>
                <th className="text-right">
                  {t('rfq_bidding.col_coverage', { defaultValue: 'Scope covered' })}
                </th>
                {showScore && (
                  <th className="text-right">
                    {t('rfq_bidding.col_score', { defaultValue: 'Score' })}
                  </th>
                )}
                <th className="text-right">
                  {t('rfq_bidding.total', { defaultValue: 'Total' })} ({comparison.basis_currency})
                </th>
                <th />
              </tr>
            </thead>
            <tbody>
              {comparison.ranked.map((quote) => (
                <RankedQuoteRow
                  key={quote.bid_id}
                  quote={quote}
                  basisCurrency={comparison.basis_currency}
                  recommended={quote.bid_id === comparison.recommended_bid_id}
                  showScore={showScore}
                  onAward={onAward}
                  awarding={awarding}
                  bidderName={bidderName}
                  t={t}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {comparison.excluded.length > 0 && (
        <div className="rounded-xl border border-border-light">
          <div className="border-b border-border-light bg-surface-secondary px-4 py-2.5">
            <p className="text-sm font-medium text-content-primary">
              {t('rfq_bidding.excluded_title', { defaultValue: 'Not comparable' })}
            </p>
            <p className="text-xs text-content-tertiary">
              {t('rfq_bidding.excluded_desc', {
                defaultValue: 'These quotes could not be put on the RFQ basis, so they are not ranked and cannot be awarded.',
              })}
            </p>
          </div>
          <ul className="divide-y divide-border-light">
            {comparison.excluded.map((quote) => (
              <ExcludedQuoteRow
                key={quote.bid_id}
                quote={quote}
                bidderName={bidderName}
                onConfirmScope={onConfirmScope}
                confirmingScope={confirmingScope}
                t={t}
              />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** One quote kept out of the ranking, with its reasons and, for an unconfirmed lump sum, the way back in. */
export function ExcludedQuoteRow({
  quote,
  bidderName,
  onConfirmScope,
  confirmingScope,
  t,
}: {
  quote: QuoteComparison;
  bidderName: BidderName;
  onConfirmScope: (bidId: string) => void;
  confirmingScope: boolean;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  const needsScope = quote.reasons.includes('lump_sum_scope_unconfirmed');
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-2 px-4 py-2.5 text-sm">
      <span className="font-medium text-content-primary">{bidderName(quote.bidder_contact_id)}</span>
      <span className="text-xs text-content-tertiary">
        {quote.reasons.map((r) => exclusionReason(r, t)).join('; ')}
      </span>
      {needsScope && (
        <div className="flex w-full flex-wrap items-center justify-between gap-2">
          <p className="max-w-xl text-xs text-content-secondary">
            {t('rfq_bidding.scope_confirm_hint', {
              defaultValue:
                'This quote gives one lump sum and no line prices, so the comparison cannot tell what it covers. Confirm only if the bidder has stated that the sum covers the whole scope. The quote then joins the ranking, and your confirmation is logged.',
            })}
          </p>
          <button
            type="button"
            disabled={confirmingScope}
            onClick={() => onConfirmScope(quote.bid_id)}
            className="rounded-lg border border-border-light px-3 py-1.5 text-xs font-medium text-content-primary hover:bg-surface-secondary disabled:opacity-50"
          >
            {t('rfq_bidding.scope_confirm_btn', { defaultValue: 'Confirm full scope' })}
          </button>
        </div>
      )}
    </li>
  );
}

/** The comparison's exclusion codes (REASON_* in rfq_bidding/comparison.py), in words. */
function exclusionReason(code: string, t: (k: string, o?: Record<string, unknown>) => string): string {
  const labels: Record<string, string> = {
    withdrawn: t('rfq_bidding.reason_withdrawn', { defaultValue: 'Withdrawn by the bidder' }),
    disqualified: t('rfq_bidding.reason_disqualified', { defaultValue: 'Disqualified' }),
    late_not_admitted: t('rfq_bidding.reason_late_not_admitted', { defaultValue: 'Late and not admitted' }),
    amount_unreadable: t('rfq_bidding.reason_amount_unreadable', { defaultValue: 'Amount could not be read' }),
    currency_not_converted: t('rfq_bidding.reason_currency_not_converted', {
      defaultValue: 'Other currency with no exchange rate recorded',
    }),
    adjustment_unreadable: t('rfq_bidding.reason_adjustment_unreadable', {
      defaultValue: 'An adjustment could not be read',
    }),
    adjustment_currency_not_converted: t('rfq_bidding.reason_adjustment_currency_not_converted', {
      defaultValue: 'An adjustment is in a currency with no exchange rate',
    }),
    unit_not_convertible: t('rfq_bidding.reason_unit_not_convertible', {
      defaultValue: 'A line unit does not convert to the RFQ unit',
    }),
    scope_not_covered: t('rfq_bidding.reason_scope_not_covered', { defaultValue: 'Part of the scope is not priced' }),
    normalised_total_not_positive: t('rfq_bidding.reason_normalised_total_not_positive', {
      defaultValue: 'Restated total is zero or negative',
    }),
    lump_sum_scope_unconfirmed: t('rfq_bidding.reason_lump_sum_scope_unconfirmed', {
      defaultValue: 'Lump sum only: scope coverage not confirmed',
    }),
    technical_score_missing: t('rfq_bidding.reason_technical_score_missing', {
      defaultValue: 'No technical score recorded',
    }),
  };
  return labels[code] ?? code;
}

function RankedQuoteRow({
  quote,
  basisCurrency,
  recommended,
  showScore,
  onAward,
  awarding,
  bidderName,
  t,
}: {
  quote: QuoteComparison;
  basisCurrency: string;
  recommended: boolean;
  showScore: boolean;
  onAward: (bidId: string) => void;
  awarding: boolean;
  bidderName: BidderName;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  const name = bidderName(quote.bidder_contact_id);
  const plugs = quote.plugs_applied ? (quote.plug_sources ?? []) : [];
  return (
    <>
    <tr className={clsx('border-t border-border-light', recommended && 'bg-semantic-success/5')}>
      <td className="px-4 py-2.5 tabular-nums text-content-secondary">{quote.rank ?? '-'}</td>
      <td className="px-4 py-2.5 text-content-primary">
        <div className="flex flex-wrap items-center gap-2">
          <span>{name}</span>
          {recommended && (
            <Badge variant="success" size="sm">
              {t('rfq_bidding.recommended', { defaultValue: 'Recommended' })}
            </Badge>
          )}
          {plugs.length > 0 && (
            <Badge variant="warning" size="sm">
              {t('rfq_bidding.plugged_badge', { defaultValue: 'Plugged' })}
            </Badge>
          )}
        </div>
      </td>
      <td className="px-4 py-2.5 text-right tabular-nums text-content-secondary">
        {quote.lines_covered}/{quote.lines_required}
      </td>
      {showScore && (
        <td className="px-4 py-2.5 text-right tabular-nums text-content-secondary">{quote.total_score ?? '-'}</td>
      )}
      <td
        className={clsx(
          'px-4 py-2.5 text-right font-semibold tabular-nums',
          recommended ? 'text-semantic-success' : 'text-content-primary',
        )}
      >
        {quote.normalised_amount != null ? (
          <MoneyDisplay amount={quote.normalised_amount} currency={basisCurrency} />
        ) : (
          <span className="text-content-tertiary">-</span>
        )}
        {plugs.length > 0 && quote.raw_total != null && quote.plug_total != null && (
          <div className="mt-0.5 text-xs font-normal text-content-tertiary">
            {t('rfq_bidding.plug_quoted', { defaultValue: 'Quoted' })}{' '}
            <MoneyDisplay amount={quote.raw_total} currency={basisCurrency} /> +{' '}
            {t('rfq_bidding.plug_added', { defaultValue: 'Plugs' })}{' '}
            <MoneyDisplay amount={quote.plug_total} currency={basisCurrency} />
          </div>
        )}
      </td>
      <td className="px-4 py-2.5 text-right">
        <button
          onClick={() => onAward(quote.bid_id)}
          disabled={awarding}
          className="inline-flex items-center gap-1 rounded-lg border border-border-light px-3 py-1.5 text-xs
            font-medium text-content-secondary hover:border-semantic-success/40 hover:text-semantic-success
            disabled:opacity-40 transition-colors"
          aria-label={`${t('rfq_bidding.award_action', { defaultValue: 'Award to' })} ${name}`}
        >
          <Award className="h-3 w-3" aria-hidden />
          {t('rfq_bidding.award', { defaultValue: 'Award' })}
        </button>
      </td>
    </tr>
    {plugs.length > 0 && (
      <tr className="bg-semantic-warning/5">
        <td />
        <td colSpan={showScore ? 5 : 4} className="px-4 pb-3 pt-1 text-xs text-content-secondary">
          <p className="mb-1 font-medium">
            {t('rfq_bidding.plug_heading', {
              defaultValue: 'Lines this quote left out, priced so the ranking is fair',
            })}
          </p>
          <ul className="space-y-0.5">
            {plugs.map((p) => (
              <li key={p.line_id} className="flex flex-wrap justify-between gap-x-3">
                <span>
                  {p.line} ({plugReason(p.reason, t)})
                </span>
                <span className={clsx('tabular-nums', p.source === 'none' && 'text-semantic-error')}>
                  {plugSource(p.source, t)}: <MoneyDisplay amount={p.amount} currency={basisCurrency} />
                </span>
              </li>
            ))}
          </ul>
        </td>
      </tr>
    )}
    </>
  );
}

/** Where a plug came from (plug sources of bid_management/plugs.py), in words. */
function plugSource(code: string, t: (k: string, o?: Record<string, unknown>) => string): string {
  const labels: Record<string, string> = {
    median: t('rfq_bidding.plug_src_median', { defaultValue: 'Median of other quotes' }),
    median_of_2: t('rfq_bidding.plug_src_median_of_2', { defaultValue: 'Market of 2 (mean of two quotes)' }),
    estimate: t('rfq_bidding.plug_src_estimate', { defaultValue: 'Estimate rate' }),
    single_bid: t('rfq_bidding.plug_src_single_bid', { defaultValue: 'One other quote' }),
    none: t('rfq_bidding.plug_src_none', { defaultValue: 'No basis, counted as 0' }),
  };
  return labels[code] ?? code;
}

function plugReason(code: string, t: (k: string, o?: Record<string, unknown>) => string): string {
  return code === 'excluded'
    ? t('rfq_bidding.plug_reason_excluded', { defaultValue: 'excluded' })
    : t('rfq_bidding.plug_reason_missing', { defaultValue: 'not priced' });
}

/* ── Awards panel ─────────────────────────────────────────────────────── */

function AwardsPanel({
  rfqs,
  bidderName,
  orderFor,
  focusRfqId,
  t,
}: {
  rfqs: RFQ[];
  bidderName: BidderName;
  orderFor: RfqOrderLookup;
  focusRfqId: string | null;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  useScrollToFocused(focusRfqId, rfqs.length);

  if (rfqs.length === 0) {
    return (
      <EmptyState
        icon={<Award className="h-5 w-5" />}
        title={t('rfq_bidding.no_awards', { defaultValue: 'No awards yet' })}
        description={t('rfq_bidding.no_awards_desc', {
          defaultValue: 'Awards will appear here once you select winning bids from the comparison view.',
        })}
      />
    );
  }

  return (
    <div className="space-y-3">
      {rfqs.map((rfq) => {
        const winningBid = (rfq.bids ?? []).find((b) => b.is_awarded);
        return (
          <div
            key={rfq.id}
            id={rfqCardId(rfq.id)}
            data-focused={rfq.id === focusRfqId ? 'true' : undefined}
            className={clsx(
              'rounded-xl border border-border-light bg-surface-elevated/90 px-4 py-4 shadow-xs transition-shadow duration-normal ease-oe hover:shadow-sm',
              rfq.id === focusRfqId && 'ring-2 ring-oe-blue/60',
            )}
          >
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 text-semantic-success" aria-hidden />
                  <span className="text-sm font-semibold text-content-primary">{designRecordName(t, rfq.title)}</span>
                  <Badge variant="success" dot size="sm">
                    {statusLabel(rfq.status, t)}
                  </Badge>
                </div>
              </div>
              {winningBid && (
                <div className="shrink-0 text-right">
                  <p className="text-xs font-medium text-content-secondary">
                    {bidderName(winningBid.bidder_contact_id)}
                  </p>
                  <p className="mt-0.5 text-sm font-semibold tabular-nums text-semantic-success">
                    <MoneyDisplay amount={winningBid.bid_amount} currency={winningBid.currency_code} />
                  </p>
                </div>
              )}
            </div>
            {winningBid?.notes && (
              <p className="mt-2 text-xs text-content-secondary">{winningBid.notes}</p>
            )}
            <AwardOrderLink rfq={rfq} lookup={orderFor(rfq.id)} t={t} />
          </div>
        );
      })}
    </div>
  );
}

/** The DOM id of an RFQ's row or award card, so a deep link can scroll to it. */
function rfqCardId(rfqId: string): string {
  return `rfq-card-${rfqId}`;
}

/**
 * Scroll the RFQ a deep link named into view once its row is on screen. Runs
 * again when the row count changes, because the list may render empty first.
 */
function useScrollToFocused(focusRfqId: string | null, rowCount: number) {
  const scrolledRef = useRef<string | null>(null);
  useEffect(() => {
    if (!focusRfqId || scrolledRef.current === focusRfqId) return;
    const el = document.getElementById(rfqCardId(focusRfqId));
    if (!el) return;
    scrolledRef.current = focusRfqId;
    el.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
  }, [focusRfqId, rowCount]);
}

/* ── The order an award drafted ───────────────────────────────────────── */

const AWARD_STRIP_CLASS = 'mt-3 flex flex-wrap items-center gap-2 border-t border-border-light pt-2 text-xs';

/**
 * Where an award went next. Awarding drafts a purchase order for the winning
 * supplier (`procurement/rfq_award.py`); this names it and links to it. The
 * register is read rather than trusted to hold the draft, so each state of the
 * lookup is drawn for what it is:
 *
 * - found: the order, by number, opened in Procurement;
 * - loading: the read, or the draft of an award made on this screen, is on
 *   its way;
 * - absent: the register was read in full and no order came from this award
 *   (an award from before drafting existed, or one the draft was refused for),
 *   so the order is still the buyer's to raise;
 * - unknown: the register could not be read in full, so nothing is claimed
 *   and the reader is sent to look.
 *
 * Once the RFQ has moved past `awarded` only a found order is shown: the order
 * step is behind it.
 */
function AwardOrderLink({
  rfq,
  lookup,
  t,
}: {
  rfq: RFQ;
  lookup: AwardLookup<AwardOrderLite>;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  if (lookup.state === 'found') {
    const po = lookup.record;
    return (
      <div className={AWARD_STRIP_CLASS} data-testid="rfq-award-order">
        <span className="text-content-tertiary">
          {po.status === 'draft'
            ? t('rfq_bidding.award_po_drafted', { defaultValue: 'Draft purchase order created:' })
            : t('rfq_bidding.award_po', { defaultValue: 'Purchase order:' })}
        </span>
        <RelatedRecordLink
          to={purchaseOrderDeepLink(po.id)}
          icon={<FileText className="h-3 w-3" aria-hidden />}
          title={t('rfq_bidding.award_po_open_hint', {
            defaultValue: 'Open this purchase order in Procurement to review and approve it',
          })}
        >
          {po.po_number}
        </RelatedRecordLink>
      </div>
    );
  }
  if (rfq.status !== 'awarded') return null;
  if (lookup.state === 'loading') {
    return (
      <div className={clsx(AWARD_STRIP_CLASS, 'text-content-tertiary')} role="status">
        <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
        {t('rfq_bidding.award_po_pending', { defaultValue: 'Looking for the draft purchase order...' })}
      </div>
    );
  }
  if (lookup.state === 'unknown') {
    return (
      <div className={AWARD_STRIP_CLASS}>
        <span className="text-content-tertiary">{t('rfq_bidding.award_po', { defaultValue: 'Purchase order:' })}</span>
        <RelatedRecordLink
          to={PROCUREMENT_LINK}
          title={t('rfq_bidding.award_po_find_hint', {
            defaultValue:
              'The purchase order register could not be read in full here. Look for this award in Procurement.',
          })}
        >
          {t('rfq_bidding.award_po_find', { defaultValue: 'Find it in Procurement' })}
        </RelatedRecordLink>
      </div>
    );
  }
  return (
    <div className={AWARD_STRIP_CLASS}>
      <span className="text-content-tertiary">{t('rfq_bidding.award_next', { defaultValue: 'Next step:' })}</span>
      <Link
        to={PROCUREMENT_LINK}
        className="inline-flex items-center gap-1 rounded-lg border border-border-light px-2 py-1 text-content-secondary hover:text-oe-blue hover:border-oe-blue transition-colors"
        title={t('rfq_bidding.award_raise_po_hint', {
          defaultValue: 'Open Procurement to raise the purchase order for the awarded vendor',
        })}
      >
        {t('rfq_bidding.award_raise_po', { defaultValue: 'Raise purchase order' })}
      </Link>
    </div>
  );
}

/** Every chosen vendor has the RFQ in the mail, now or from before. */
function everyoneMailed(mail: RFQEmailResult): boolean {
  const open = [mail.failed, mail.without_email, mail.not_allowed, mail.in_progress];
  return mail.configured && open.every((ids) => ids.length === 0);
}

/** What happened to the e-mails, in words; never claims a mail that did not go out. */
export function emailSummary(
  mail: RFQEmailResult,
  t: (k: string, o?: Record<string, unknown>) => string,
): string {
  if (!mail.configured) {
    return t('rfq_bidding.email_not_configured', {
      defaultValue: 'No e-mail was sent: no mail server is set up. Pass the RFQ on to the vendors yourself.',
    });
  }
  if (mail.refusal) return mail.refusal;
  const parts = [t('rfq_bidding.email_result', {
    defaultValue: 'E-mails sent: {{sent}}. Sent earlier: {{earlier}}. Failed: {{failed}}. Without an address: {{missing}}.',
    sent: mail.sent.length,
    earlier: mail.already_sent.length,
    failed: mail.failed.length,
    missing: mail.without_email.length,
  })];
  if (mail.not_allowed.length > 0) {
    parts.push(t('rfq_bidding.email_not_allowed', {
      defaultValue: 'Not sent, contact not available to you: {{total}}.',
      total: mail.not_allowed.length,
    }));
  }
  if (mail.in_progress.length > 0) {
    parts.push(t('rfq_bidding.email_in_progress', {
      defaultValue: 'Being sent right now: {{total}}.',
      total: mail.in_progress.length,
    }));
  }
  return parts.join(' ');
}

/* ── Create RFQ dialog ────────────────────────────────────────────────── */

function CreateRFQDialog({
  projectId,
  editing,
  onSubmit,
  onUpdate,
  onClose,
  loading,
  t,
}: {
  projectId: string;
  /** Set to edit this RFQ instead of creating one; its lines are saved by their own calls. */
  editing?: RFQ;
  onSubmit: (payload: RFQCreatePayload) => void;
  onUpdate?: (payload: RFQUpdatePayload) => void;
  onClose: () => void;
  loading: boolean;
  t: (k: string, o?: Record<string, unknown>) => string;
}) {
  const [title, setTitle] = useState(editing?.title ?? '');
  const [description, setDescription] = useState(editing?.description ?? '');
  const [scopeOfWork, setScopeOfWork] = useState(editing?.scope_of_work ?? '');
  const [currency, setCurrency] = useState(editing?.currency_code ?? '');
  const [method, setMethod] = useState(editing?.evaluation_method ?? 'lowest_price');
  const [weight, setWeight] = useState(editing?.technical_weight ?? '0');
  const [dueDate, setDueDate] = useState((editing?.submission_deadline ?? '').slice(0, 10));
  const [scopeSource, setScopeSource] = useState<'empty' | 'boq'>('empty');
  const [boqId, setBoqId] = useState('');
  const [selectedResources, setSelectedResources] = useState<Set<string>>(new Set());
  const [invitees, setInvitees] = useState<string[]>(editing?.issued_to_contacts ?? []);
  const saveLines = useRef<(() => Promise<boolean>) | null>(null);
  const [savingLines, setSavingLines] = useState(false);
  const fromBoq = scopeSource === 'boq';
  const canSubmit = !!title.trim() && (!fromBoq || selectedResources.size > 0);

  const handleSubmit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!canSubmit || savingLines) return;
      if (editing) {
        // Saving the header closes the dialog, so the lines go first and a refused one keeps it open.
        setSavingLines(true);
        const linesSaved = (await saveLines.current?.()) ?? true;
        setSavingLines(false);
        if (!linesSaved) return;
        onUpdate?.({
          title: title.trim(),
          description: description.trim() || null,
          submission_deadline: dueDate || null,
          issued_to_contacts: invitees,
          // What the vendors price is frozen once the RFQ is out; the server
          // refuses these fields then, so they travel only from a draft.
          ...(editing.status === 'draft'
            ? {
                scope_of_work: scopeOfWork.trim() || null,
                ...(currency ? { currency_code: currency } : {}),
                evaluation_method: method,
                technical_weight: method === 'best_value' ? weight.trim() || '0' : '0',
              }
            : {}),
        });
        return;
      }
      onSubmit({
        project_id: projectId,
        title: title.trim(),
        description: description.trim() || undefined,
        submission_deadline: dueDate || undefined,
        ...(invitees.length > 0 ? { issued_to_contacts: invitees } : {}),
        ...(fromBoq ? { boq_id: boqId, boq_resource_keys: [...selectedResources] } : {}),
      });
    },
    [projectId, editing, title, description, scopeOfWork, currency, method, weight, dueDate, invitees, onSubmit, onUpdate, canSubmit, savingLines, fromBoq, boqId, selectedResources],
  );

  return (
    <WideModal
      open
      onClose={onClose}
      size={fromBoq || editing ? 'lg' : 'sm'}
      busy={loading || savingLines}
      title={
        editing
          ? t('rfq_bidding.edit_dialog_title', { defaultValue: 'Edit RFQ' })
          : t('rfq_bidding.create_dialog_title', { defaultValue: 'Create RFQ' })
      }
      footer={
        <>
          <Button variant="ghost" onClick={onClose} type="button">
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" type="submit" form="rfq-create-form" disabled={!canSubmit || loading || savingLines} loading={loading || savingLines}>
            {editing
              ? t('common.save', { defaultValue: 'Save' })
              : t('rfq_bidding.create_submit', { defaultValue: 'Create RFQ' })}
          </Button>
        </>
      }
    >
        <form id="rfq-create-form" onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="oe-label">
              {t('rfq_bidding.field_title', { defaultValue: 'Title' })}
              <span className="text-semantic-error"> *</span>
            </label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={t('rfq_bidding.field_title_placeholder', { defaultValue: 'e.g. Concrete supply for Block A' })}
              required
              autoFocus
              className="oe-input"
            />
          </div>

          <div>
            <label className="oe-label">
              {t('rfq_bidding.field_description', { defaultValue: 'Description' })}
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              placeholder={t('rfq_bidding.field_description_placeholder', {
                defaultValue: 'Describe the scope and requirements...',
              })}
              className="oe-textarea resize-none"
            />
          </div>

          <div>
            <label className="oe-label">
              {t('rfq_bidding.field_due_date', { defaultValue: 'Due Date' })}
            </label>
            <input
              type="date"
              value={dueDate}
              onChange={(e) => setDueDate(e.target.value)}
              className="oe-input"
            />
          </div>

          {editing?.status === 'draft' && (
            <>
              <div>
                <label className="oe-label" htmlFor="rfq-scope-of-work">
                  {t('costs.scope_of_work', { defaultValue: 'Scope of work' })}
                </label>
                <textarea
                  id="rfq-scope-of-work"
                  value={scopeOfWork}
                  onChange={(e) => setScopeOfWork(e.target.value)}
                  rows={3}
                  className="oe-textarea resize-none"
                />
              </div>
              <div className="flex flex-wrap gap-3">
               <div>
                <label className="oe-label" htmlFor="rfq-currency">
                  {t('common.currency', { defaultValue: 'Currency' })}
                </label>
                <input
                  id="rfq-currency"
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value.toUpperCase().slice(0, 3))}
                  className="oe-input w-24"
                />
               </div>
               <div>
                <label className="oe-label" htmlFor="rfq-method">
                  {t('rfq_bidding.evaluation_method', { defaultValue: 'Ranking' })}
                </label>
                <select id="rfq-method" value={method} onChange={(e) => setMethod(e.target.value)} className="oe-select">
                  <option value="lowest_price">
                    {t('procurement_concept.ui.evaluation.lowest_price', { defaultValue: 'Lowest price' })}
                  </option>
                  <option value="best_value">
                    {t('procurement_concept.ui.evaluation.best_value', {
                      defaultValue: 'Best value: price and quality weighed',
                    })}
                  </option>
                </select>
               </div>
               {method === 'best_value' && (
               <div>
                <label className="oe-label" htmlFor="rfq-weight">
                  {t('rfq_bidding.technical_weight', { defaultValue: 'Technical weight, %' })}
                </label>
                <input
                  id="rfq-weight"
                  inputMode="decimal"
                  value={weight}
                  onChange={(e) => setWeight(e.target.value)}
                  className="oe-input w-24"
                />
               </div>
               )}
              </div>
            </>
          )}

          {editing && <RfqLinesEditor rfq={editing} saveRef={saveLines} t={t} />}

          <RfqInviteePicker selected={invitees} onChange={setInvitees} t={t} />

          {!editing && (
          <fieldset>
            <legend className="oe-label">
              {t('rfq_bidding.scope_source_label', { defaultValue: 'Scope' })}
            </legend>
            <div className="flex flex-wrap gap-4 text-sm text-content-primary">
              <label className="flex items-center gap-1.5">
                <input
                  type="radio"
                  name="rfq-scope-source"
                  checked={!fromBoq}
                  onChange={() => setScopeSource('empty')}
                />
                {t('rfq_bidding.scope_source_empty', { defaultValue: 'Empty, I will add lines later' })}
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="radio"
                  name="rfq-scope-source"
                  checked={fromBoq}
                  onChange={() => setScopeSource('boq')}
                />
                {t('rfq_bidding.scope_source_boq', { defaultValue: 'From BOQ resources' })}
              </label>
            </div>
          </fieldset>
          )}

          {fromBoq && (
            <BoqResourcePicker
              projectId={projectId}
              boqId={boqId}
              onBoqChange={setBoqId}
              selected={selectedResources}
              onSelectedChange={setSelectedResources}
              t={t}
            />
          )}

          {fromBoq && selectedResources.size === 0 && (
            <p className="text-xs text-content-tertiary">
              {t('rfq_bidding.boq_pick_at_least_one', { defaultValue: 'Select at least one resource.' })}
            </p>
          )}
        </form>
    </WideModal>
  );
}
