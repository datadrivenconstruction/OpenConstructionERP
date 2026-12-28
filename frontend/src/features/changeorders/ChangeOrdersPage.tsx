// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useMemo, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { designRecordName, designRecordText } from '@/shared/lib/designRecordName';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { roleAtLeast, useRoleReason } from '@/shared/lib/permissionReason';
import { normalizeListResponse } from '@/shared/lib/apiHelpers';
import { resolvePartyName } from '@/shared/lib/partyName';
import {
  FileDiff,
  FileText,
  Minus,
  Pencil,
  Plus,
  Send,
  CheckCircle2,
  CheckCheck,
  XCircle,
  ChevronRight,
  ArrowLeft,
  ArrowUp,
  ArrowDown,
  Coins,
  Clock,
  AlertTriangle,
  Trash2,
  Sparkles,
  ShoppingCart,
  HelpCircle,
  GitBranch,
  Lock,
  Info,
  Table2,
  Wallet,
} from 'lucide-react';
import { STATUS_ICON } from '@/shared/ui/icons/conceptIcons';
import { Button, Card, Badge, EmptyState, Breadcrumb, InfoHint, DismissibleInfo, IntroRichText, ConfirmDialog, RecoveryCard, SkeletonTable, SkeletonCard, ModuleGuideButton } from '@/shared/ui';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { SubcontractChangesPanel } from '@/features/subcontractors/SubcontractChangesPanel';
import { PageHeader } from '@/shared/ui/PageHeader';
import { RegisterExportButton, RecordPdfButton } from '@/shared/ui/RegisterExport';
import { IssueDocumentButton } from '@/features/doc-templates/IssueDocumentButton';
import { useLayoutCustomizer } from '@/features/doc-templates';
import type { DocumentExportItem } from '@/shared/ui/DocumentExportMenu';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import {
  WideModal,
  WideModalSection,
  WideModalField,
} from '@/shared/ui/WideModal';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { apiGet, apiPost, apiPatch, apiDelete, ApiError } from '@/shared/lib/api';
import { fetchProjectList } from '@/shared/lib/projectList';
import { fmtList, fmtDate } from '@/shared/lib/formatters';
import { formatCurrency as fmtMoney } from '@/shared/lib/money';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { listContracts } from '@/features/contracts/api';
import { createLinkedCO } from '@/features/variations/api';
import { contractDeepLink, linkedVariationDeepLink, variationOrderDeepLink } from '@/shared/lib/changeChainLinks';
import { boqDeepLink, changeOrderWriteback, FINANCE_BUDGETS_LINK } from '@/shared/lib/awardChainLinks';
import { matchesSearch } from '@/shared/lib/highlightMatch';
import { ProvabilityGauge, EvidenceThreadPanel } from '@/features/claims-evidence';
import { ApprovalTimeline } from './ApprovalTimeline';
import { changedItemFields, itemsAreEditable, itemsLockedReason } from './itemsGate';
import { ChangeOrderAllocations, type CommitmentAllocation } from './ChangeOrderAllocations';
import { ChangeOrderBondPremium } from './ChangeOrderBondPremium';
import { ImpactSimulator, type SavedScenario } from './ImpactSimulator';
import { changeOrderSource } from './changeOrderSource';
import { useAiEnabled } from '@/shared/hooks/useAiEnabled';
import { AIDraftModal } from './AIDraftModal';
import { RecordExternalApprovalDialog } from './RecordExternalApprovalDialog';
import { changeordersGuide } from './changeordersGuide';
import {
  advanceApproval,
  downloadChangeOrderPdf,
  downloadChangeOrderRegister,
  fetchStandalonePreflight,
  getApprovals,
  isWritebackRefusal,
  startApprovalChain,
  type ApprovalRow,
  type ExternalApproval,
  type StandalonePreflightRow,
} from './api';
import { InsightsPanel, InsightsToggleButton, useModuleInsights } from '@/features/insights';
import { buildChangeordersInsights } from './changeordersInsights';
import { getNumberLocale, usePreferencesStore } from '@/stores/usePreferencesStore';
import { CostLinePicker } from '@/features/costmodel/CostLinePicker';
import { AccountChooser, overrideReason } from '@/features/costmodel/AccountChooser';
import { OverrideReasonDialog } from '@/features/costmodel/OverrideReasonDialog';
import { problemOf } from '@/features/costmodel/structureApi';
import { VideoHint } from '@/features/videos/VideoHint';
import { DisabledGroup } from '@/shared/ui/DisabledGroup';
import { DocumentChatPanel } from '@/features/erp-chat/DocumentChat/DocumentChatPanel';

/* ── Types ─────────────────────────────────────────────────────────────── */

interface Project {
  id: string;
  name: string;
  currency: string;
}

interface ChangeOrderItem {
  id: string;
  change_order_id: string;
  description: string;
  change_type: string;
  // Money / quantity fields are serialized by the backend as canonical
  // decimal STRINGS (NUMERIC(18,6) / String(50)) — never JS numbers. Typing
  // them as `string` here forces every use site to coerce explicitly with
  // `Number(...)` before arithmetic / `.toFixed`, which is the root-cause
  // fix for the Export-CSV crash and any future blended math.
  original_quantity: string;
  new_quantity: string;
  original_rate: string;
  new_rate: string;
  cost_delta: string;
  unit: string;
  sort_order: number;
  /** The cost line the item is costed on, and where it came from. */
  cost_line_id?: string | null;
  cost_line_source?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

interface ChangeOrder {
  id: string;
  project_id: string;
  code: string;
  title: string;
  description: string;
  reason_category: string;
  status: string;
  submitted_by: string | null;
  // Who ``submitted_by`` names. The three audit columns are free text and the
  // demo estate writes a user id into all of them, so the card under
  // "Submitted" used to read 3f2b8c1e-9a44-... on the one screen whose job is
  // to show who signed off a cost change. The API resolves what it can; a null
  // here means "print the raw value", never "nobody submitted it".
  submitted_by_name?: string | null;
  approved_by: string | null;
  approved_by_name?: string | null;
  // BUG-351: rejection now has its own audit columns on the backend. A CO
  // rejected straight from 'submitted' populates only these — gating the
  // audit card on approved_at hid the rejection entirely.
  rejected_by: string | null;
  rejected_by_name?: string | null;
  submitted_at: string | null;
  approved_at: string | null;
  rejected_at: string | null;
  /** Set when the order was approved outside the platform and only recorded here. */
  external_approval?: ExternalApproval | null;
  // Backend emits cost_impact as a canonical decimal string (see schemas.py
  // ChangeOrderResponse.cost_impact:str). Coerce with Number(...) at use.
  cost_impact: string;
  schedule_impact_days: number;
  currency: string;
  metadata: Record<string, unknown>;
  item_count: number;
  created_at: string;
  updated_at: string;
  // T3: construction-management-platform-style approval chain + commitment / RFI links.
  linked_po_ids?: string[];
  linked_rfi_ids?: string[];
  commitment_allocations?: CommitmentAllocation[];
  current_approval_step?: number | null;
}

/**
 * Decode the ``sub`` (subject / user id) claim from a JWT access token.
 *
 * Backend ``CurrentUserId`` reads the same claim, so matching against it
 * client-side is the cleanest way to tell whether the logged-in user is
 * the active approver. Returns ``null`` on any decoding error.
 */
function decodeUserIdFromToken(token: string | null): string | null {
  if (!token) return null;
  try {
    const parts = token.split('.');
    if (parts.length !== 3) return null;
    const payload = parts[1]!.replace(/-/g, '+').replace(/_/g, '/');
    const padded = payload + '='.repeat((4 - (payload.length % 4)) % 4);
    const json = JSON.parse(atob(padded)) as { sub?: string };
    return typeof json.sub === 'string' ? json.sub : null;
  } catch {
    return null;
  }
}

interface ChangeOrderWithItems extends ChangeOrder {
  items: ChangeOrderItem[];
}

interface Summary {
  total_orders: number;
  draft_count: number;
  submitted_count: number;
  approved_count: number;
  rejected_count: number;
  // Decimal string from the backend (ChangeOrderSummary.total_cost_impact:str).
  total_cost_impact: string;
  total_schedule_impact_days: number;
  // The project BASE currency — the only currency total_cost_impact is in.
  currency: string;
  // Approved COs in a foreign currency with no FX rate, grouped by ISO code
  // as decimal strings, e.g. { USD: '5000.00' }. These are NOT folded into
  // total_cost_impact (no blending currencies without conversion).
  unconverted_by_currency?: Record<string, string>;
}

/* ── Helpers ───────────────────────────────────────────────────────────── */

// Status vocabulary mirrors the backend FSM exactly
// (service.VALID_TRANSITIONS: draft -> submitted -> approved -> executed,
// with rejected as a terminal branch). There is no 'under_review' state on
// the backend, so it is intentionally absent here.
const STATUS_COLORS: Record<string, 'neutral' | 'blue' | 'success' | 'warning' | 'error'> = {
  draft: 'neutral',
  submitted: 'blue',
  approved: 'success',
  executed: 'success',
  rejected: 'error',
};

function getReasonLabels(t: (key: string, opts?: Record<string, unknown>) => string): Record<string, string> {
  return {
    client_request: t('changeorders.reason_client_request', { defaultValue: 'Client Request' }),
    design_change: t('changeorders.reason_design_change', { defaultValue: 'Design Change' }),
    unforeseen: t('changeorders.reason_unforeseen', { defaultValue: 'Unforeseen Conditions' }),
    regulatory: t('changeorders.reason_regulatory', { defaultValue: 'Regulatory' }),
    error: t('changeorders.reason_error', { defaultValue: 'Error/Omission' }),
    non_conformance: t('changeorders.reason_non_conformance', { defaultValue: 'Non-Conformance' }),
    value_engineering: t('changeorders.reason_value_engineering', { defaultValue: 'Value Engineering' }),
  };
}

function translateStatus(status: string, t: (key: string, opts?: Record<string, unknown>) => string): string {
  const map: Record<string, string> = {
    draft: t('changeorders.status_draft', { defaultValue: 'Draft' }),
    submitted: t('changeorders.status_submitted', { defaultValue: 'Submitted' }),
    approved: t('changeorders.status_approved', { defaultValue: 'Approved' }),
    executed: t('changeorders.status_executed', { defaultValue: 'Executed' }),
    rejected: t('changeorders.status_rejected', { defaultValue: 'Rejected' }),
  };
  return map[status] || status;
}

// Change-order amounts keep cents (a 1250.50 impact must not collapse to
// "1,251"), so we pass no fraction override and let the shared formatter
// apply each currency's natural minor-unit count (2 EUR/USD, 0 JPY, 3 KWD…).
// Delegating to the shared money helper also gives us the Decimal-as-string
// coercion and the never-fall-back-to-EUR policy (task #217) for free.
function formatCurrency(amount: string | number, currency?: string): string {
  return fmtMoney(amount, currency);
}

/**
 * A cost impact with its sign, written as one number rather than as a sign and
 * a number.
 *
 * The register used to write `{impact >= 0 ? '+' : ''}{formatCurrency(...)}`,
 * which puts the mark in front of every reader's figure whatever their own
 * language does with it. Asking the formatter for the sign fixes that, and
 * leaves the hand-rolled fallback path something to keep when `Intl` is
 * unusable.
 *
 * It is not what stopped the wrap on the published frame. `+` and the currency
 * symbol are both prefix-numeric characters, and the line-breaking algorithm
 * allows only one of those to open an unbreakable numeric run, so the browser
 * may break between them whether the cell holds one string or two - and in a
 * squeezed column it did, leaving a bare `+` on the line above the figure it
 * belonged to. The `whitespace-nowrap` on the enclosing element is what
 * forbids it.
 *
 * Zero keeps its plus, which is what the hand-written `>= 0` test did.
 */
function formatSignedCurrency(amount: string | number, currency?: string): string {
  return fmtMoney(amount, currency, undefined, { signDisplay: 'always' });
}

/**
 * Format a numeric quantity stored as a NUMERIC(18,6) decimal string.
 *
 * The backend serializes quantities verbatim ('5.000000'), so rendering
 * them raw reads as '5.000000 m2'. We trim trailing zeros (up to 6
 * fraction digits) so a clean integer reads '5 m2' while a genuine
 * fractional quantity (e.g. '5.250000') still shows as '5.25 m2'.
 */
function formatQuantity(value: string | number): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  return n.toLocaleString(getNumberLocale(), { maximumFractionDigits: 6 });
}

function formatDate(iso: string | null): string {
  if (!iso) return '-';
  try {
    // The app-wide date formatter, so this register renders dates exactly like
    // the variations and claims-evidence screens next to it.
    return fmtDate(iso);
  } catch {
    return iso;
  }
}

/* ── Create Dialog ─────────────────────────────────────────────────────── */

function CreateDialog({
  projectId,
  currency,
  onClose,
  onCreated,
}: {
  projectId: string;
  currency: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [reason, setReason] = useState('client_request');
  const [scheduleDays, setScheduleDays] = useState(0);
  // Optional link to a commercial contract. Stored as metadata.contract_id
  // (the CO create schema has a free-form `metadata: dict`); on approval the
  // backend subscriber revises the linked contract's total_value.
  const [contractId, setContractId] = useState('');
  const addToast = useToastStore((s) => s.addToast);
  // Before a standalone order is saved the author sees the project's active
  // variation orders. It is a check, not a block: linking and continuing as
  // standalone are both one click, and continuing is recorded with who and when.
  const [checkRows, setCheckRows] = useState<StandalonePreflightRow[] | null>(null);
  const [checking, setChecking] = useState(false);

  const contractsQ = useQuery({
    queryKey: ['changeorders', 'contract-options', projectId],
    queryFn: () => listContracts({ project_id: projectId, limit: 200 }),
    enabled: Boolean(projectId),
  });
  const contracts = contractsQ.data?.items ?? [];
  // Change orders are only valid on commercially-live contracts (same
  // amendability rule as the contracts module: active / suspended).
  const linkableContracts = useMemo(
    () => contracts.filter((c) => c.status === 'active' || c.status === 'suspended'),
    [contracts],
  );

  const mutation = useMutation({
    mutationFn: (acknowledged: boolean) =>
      apiPost<ChangeOrder>('/v1/changeorders/', {
        project_id: projectId,
        title,
        description,
        reason_category: reason,
        schedule_impact_days: scheduleDays,
        currency,
        ...(contractId || acknowledged
          ? {
              metadata: {
                ...(contractId ? { contract_id: contractId } : {}),
                ...(acknowledged ? { standalone_overlap_acknowledged: true } : {}),
              },
            }
          : {}),
      }),
    onSuccess: () => {
      onCreated();
      onClose();
      addToast({
        type: 'success',
        title: t('changeorders.created', { defaultValue: 'Change order created' }),
      });
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message });
    },
  });

  const linkMutation = useMutation({
    mutationFn: (voId: string) => createLinkedCO(voId),
    onSuccess: (vo) => {
      onCreated();
      onClose();
      addToast({
        type: 'success',
        title: t('changeorders.preflight_linked', {
          defaultValue: 'Change order created and linked to {{code}}',
          code: vo.code,
        }),
      });
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message });
    },
  });

  const onCreateClick = async () => {
    setChecking(true);
    try {
      const rows = await fetchStandalonePreflight(projectId);
      if (rows.length > 0) {
        setCheckRows(rows);
        return;
      }
    } catch {
      // The check is advisory: if it cannot run, saving goes ahead.
    } finally {
      setChecking(false);
    }
    mutation.mutate(false);
  };

  const busy = mutation.isPending || linkMutation.isPending || checking;

  const fieldCls =
    'w-full';

  if (checkRows) {
    return (
      <WideModal
        open
        onClose={onClose}
        title={t('changeorders.preflight_title', { defaultValue: 'Check before saving a standalone change order' })}
        size="lg"
        busy={busy}
        footer={
          <>
            <Button variant="ghost" onClick={() => setCheckRows(null)} disabled={busy}>
              {t('changeorders.preflight_back', { defaultValue: 'Back to the form' })}
            </Button>
            <Button variant="primary" disabled={busy} onClick={() => mutation.mutate(true)}>
              {t('changeorders.preflight_continue', { defaultValue: 'Continue as standalone' })}
            </Button>
          </>
        }
      >
        <p className="text-sm text-content-secondary">
          {t('changeorders.preflight_intro', {
            defaultValue:
              'This project has active variation orders. This is only a check and nothing is blocked. If your change order covers the same scope, link it to one of them. Otherwise continue as standalone.',
          })}
        </p>
        <ul className="mt-3 space-y-2">
          {checkRows.map((r) => (
            <li
              key={r.id}
              className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface-secondary px-3 py-2 text-sm"
            >
              <a
                href={variationOrderDeepLink(r.id)}
                target="_blank"
                rel="noreferrer"
                className="font-mono text-oe-blue hover:underline"
              >
                {r.code}
              </a>
              <span className="min-w-0 flex-1 truncate text-content-primary">{r.title}</span>
              <Badge variant="neutral">{r.status}</Badge>
              {r.can_link ? (
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => linkMutation.mutate(r.id)}>
                  {t('changeorders.preflight_link', { defaultValue: 'Link to this variation' })}
                </Button>
              ) : (
                <span className="text-xs text-content-tertiary">
                  {t('changeorders.preflight_link_unavailable', {
                    defaultValue: 'Already has a live change order',
                  })}
                </span>
              )}
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-content-tertiary">
          {t('changeorders.preflight_ack_note', {
            defaultValue: 'If you continue, your choice is recorded with your name and the time.',
          })}
        </p>
      </WideModal>
    );
  }

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('changeorders.new', { defaultValue: 'New Change Order' })}
      size="lg"
      busy={busy}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            disabled={!title.trim() || busy}
            onClick={() => void onCreateClick()}
          >
            {busy
              ? t('common.creating', { defaultValue: 'Creating...' })
              : t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField
          label={t('common.title')}
          required
          span={2}
          htmlFor="co-title"
        >
          <input
            id="co-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={t('changeorders.title_placeholder', { defaultValue: 'e.g. Additional foundation work' })}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('common.description')}
          span={2}
          htmlFor="co-description"
        >
          <textarea
            id="co-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            className="oe-textarea w-full resize-none"
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.reason', { defaultValue: 'Reason' })}
          htmlFor="co-reason"
        >
          <select
            id="co-reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className={`oe-select-lg ${fieldCls}`}
          >
            {Object.entries(getReasonLabels(t)).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </WideModalField>
        <WideModalField
          label={t('changeorders.schedule_days', { defaultValue: 'Schedule Impact (days)' })}
          htmlFor="co-schedule-days"
        >
          <input
            id="co-schedule-days"
            type="number"
            min={0}
            value={scheduleDays}
            onChange={(e) => setScheduleDays(parseInt(e.target.value) || 0)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        {linkableContracts.length > 0 && (
          <WideModalField
            label={t('changeorders.apply_to_contract', { defaultValue: 'Apply to contract (optional)' })}
            hint={t('changeorders.apply_to_contract_hint', {
              defaultValue: 'On approval, the cost impact also revises the selected contract value.',
            })}
            span={2}
            htmlFor="co-contract"
          >
            <select
              id="co-contract"
              value={contractId}
              onChange={(e) => setContractId(e.target.value)}
              className={`oe-select-lg ${fieldCls}`}
            >
              <option value="">
                {t('changeorders.apply_to_contract_none', { defaultValue: 'None - project budget only' })}
              </option>
              {linkableContracts.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} - {c.title}
                </option>
              ))}
            </select>
            {/* Driven by the server page rather than by `linkableContracts`.
                The active/suspended rule is applied here after the fetch, so
                it shortens the list without the server knowing, and only the
                envelope can say whether a contract the user is looking for was
                never sent. A picker that quietly lacks the row someone wants
                reads as the contract not existing. */}
            {contractsQ.data && (
              <TruncationNotice page={contractsQ.data} className="mt-1.5" />
            )}
          </WideModalField>
        )}
      </WideModalSection>
    </WideModal>
  );
}

/* ── Add / edit item dialog ───────────────────────────────────────────────────── */

function AddItemDialog({
  orderId,
  projectId,
  currency,
  item,
  onClose,
  onCreated,
}: {
  orderId: string;
  // CONN-45: needed to list the project's BOQs in the "Pick from BOQ" flow.
  projectId: string;
  currency: string;
  /** The line being edited; absent when a new one is added. */
  item?: ChangeOrderItem;
  onClose: () => void;
  onCreated: () => void;
}) {
  const { t } = useTranslation();
  const [desc, setDesc] = useState(item?.description ?? '');
  const [changeType, setChangeType] = useState(item?.change_type ?? 'modified');
  const [origQty, setOrigQty] = useState(Number(item?.original_quantity ?? 0));
  const [newQty, setNewQty] = useState(Number(item?.new_quantity ?? 0));
  const [origRate, setOrigRate] = useState(Number(item?.original_rate ?? 0));
  const [newRate, setNewRate] = useState(Number(item?.new_rate ?? 0));
  const [unit, setUnit] = useState(item?.unit ?? '');
  const imperial = usePreferencesStore((st) => st.measurementSystem) === 'imperial';
  // CONN-45: provenance of a picked BOQ position, stamped onto item metadata
  // so the change order line stays traceable back to the estimate it amends.
  const [boqSource, setBoqSource] = useState<BoqPositionPick | null>(null);
  const [showBoqPicker, setShowBoqPicker] = useState(false);
  // Empty takes the cost line from the bill position or the contract; a
  // different one is an override the server asks a reason for.
  const [costLineId, setCostLineId] = useState('');
  const [askReason, setAskReason] = useState(false);
  const canCost = useHasPermission('costmodel.write');
  const canCostReason = useRoleReason(canCost, 'editor');
  const addToast = useToastStore((s) => s.addToast);

  // Pre-fill the form from a chosen BOQ position. The position's quantity/rate
  // become the ORIGINAL (pre-change) values; the New Qty defaults to the same
  // so a pure rate change or quantity change is one edit away.
  const applyBoqPick = (pick: BoqPositionPick) => {
    setBoqSource(pick);
    setDesc(pick.description);
    setUnit(pick.unit);
    setOrigQty(pick.quantity);
    setNewQty(pick.quantity);
    setOrigRate(pick.unit_rate);
    setNewRate(pick.unit_rate);
    setShowBoqPicker(false);
  };

  const clearBoqSource = () => setBoqSource(null);

  const mutation = useMutation({
    mutationFn: (reason?: string) => {
      if (item) {
        return apiPatch<ChangeOrderItem>(`/v1/changeorders/${orderId}/items/${item.id}`, changedItemFields(item, {
          description: desc,
          change_type: changeType,
          original_quantity: origQty,
          new_quantity: newQty,
          original_rate: origRate,
          new_rate: newRate,
          unit,
        }));
      }
      return apiPost<ChangeOrderItem>(`/v1/changeorders/${orderId}/items/`, {
        ...(costLineId ? { cost_line_id: costLineId } : {}),
        ...(reason ? { cost_line_reason: reason } : {}),
        description: desc,
        change_type: changeType,
        original_quantity: origQty,
        new_quantity: newQty,
        original_rate: origRate,
        new_rate: newRate,
        unit,
        // Stamp BOQ provenance when the line was seeded from an estimate
        // position. The backend item schema already accepts a free-form
        // metadata dict, so no model/schema change is needed.
        ...(boqSource
          ? {
              metadata: {
                boq_id: boqSource.boqId,
                boq_position_id: boqSource.id,
                boq_position_ordinal: boqSource.ordinal,
              },
            }
          : {}),
      });
    },
    onSuccess: () => {
      setAskReason(false);
      onCreated();
      onClose();
      addToast({
        type: 'success',
        title: item
          ? t('changeorders.item_updated', { defaultValue: 'Item updated' })
          : t('changeorders.item_added', { defaultValue: 'Item added' }),
      });
    },
    onError: (err: Error, reason) => {
      if (problemOf(err)?.problem === 'override_reason_required' && !reason) {
        setAskReason(true);
        return;
      }
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message });
    },
  });

  const costDelta = (newQty * newRate) - (origQty * origRate);

  const fieldCls =
    'w-full';

  return (
    <>
    <WideModal
      open
      onClose={onClose}
      title={
        item
          ? t('changeorders.edit_item', { defaultValue: 'Edit item' })
          : t('changeorders.add_item', { defaultValue: 'Add Item' })
      }
      size="xl"
      busy={mutation.isPending}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            disabled={!desc.trim() || mutation.isPending}
            onClick={() => mutation.mutate(undefined)}
          >
            {item
              ? t('common.save', { defaultValue: 'Save' })
              : mutation.isPending
                ? t('common.adding', { defaultValue: 'Adding...' })
                : t('changeorders.add_item', { defaultValue: 'Add Item' })}
          </Button>
        </>
      }
    >
      <WideModalSection
        title={t('changeorders.section_basic', { defaultValue: 'Item details' })}
        columns={2}
      >
        {/* CONN-45: seed this line from a BOQ position so the original
            quantity and rate come straight from the estimate being amended,
            instead of being re-keyed by hand. A line already written keeps
            the position it came from. */}
        {!item && <div className="sm:col-span-2">
          {boqSource ? (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-blue-200 bg-blue-50 dark:bg-blue-950/20 dark:border-blue-800 px-3 py-2 text-xs">
              <span className="flex min-w-0 items-center gap-2 text-blue-700 dark:text-blue-300">
                <FileText size={14} className="shrink-0" />
                <span className="truncate">
                  {t('changeorders.boq_source_label', {
                    position: boqSource.ordinal || boqSource.id.slice(0, 8),
                  })}
                </span>
              </span>
              <button
                type="button"
                onClick={clearBoqSource}
                className="shrink-0 text-content-tertiary hover:text-semantic-error"
                aria-label={t('changeorders.boq_source_clear', { defaultValue: 'Clear BOQ link' })}
              >
                <XCircle size={14} />
              </button>
            </div>
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => setShowBoqPicker(true)}
            >
              <FileText size={14} className="mr-1.5" />
              {t('changeorders.pick_from_boq', { defaultValue: 'Pick from BOQ' })}
            </Button>
          )}
        </div>}
        <WideModalField
          label={t('common.description', { defaultValue: 'Description' })}
          required
          span={2}
          htmlFor="item-description"
        >
          <input
            id="item-description"
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.change_type', { defaultValue: 'Change Type' })}
          htmlFor="item-change-type"
        >
          <select
            id="item-change-type"
            value={changeType}
            onChange={(e) => setChangeType(e.target.value)}
            className={`oe-select-lg ${fieldCls}`}
          >
            <option value="added">{t('changeorders.type_added', { defaultValue: 'Added' })}</option>
            <option value="removed">{t('changeorders.type_removed', { defaultValue: 'Removed' })}</option>
            <option value="modified">{t('changeorders.type_modified', { defaultValue: 'Modified' })}</option>
          </select>
        </WideModalField>
        <WideModalField
          label={t('common.unit')}
          htmlFor="item-unit"
        >
          <input
            id="item-unit"
            value={unit}
            onChange={(e) => setUnit(e.target.value)}
            placeholder={
              imperial
                ? t('changeorders.unit_placeholder_imperial', { defaultValue: 'sq ft, cu yd, ea...' })
                : t('changeorders.unit_placeholder', { defaultValue: 'm2, m3, pcs...' })
            }
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        {/* An existing line's account is changed on its row, with its reason. */}
        {!item && <DisabledGroup reason={canCostReason}>
          <WideModalField
            label={t('changeorders.cost_line', { defaultValue: 'Cost line' })}
            span={2}
            htmlFor="item-cost-line"
          >
            <CostLinePicker
              id="item-cost-line"
              projectId={projectId}
              value={costLineId}
              onChange={setCostLineId}
              allowEmpty
              emptyLabel={t('changeorders.cost_line_inherit', {
                defaultValue: 'Take it from the bill position or the contract',
              })}
              placeholder={t('changeorders.cost_line_inherit', {
                defaultValue: 'Take it from the bill position or the contract',
              })}
              data-testid="co-item-cost-line"
            />
          </WideModalField>
        </DisabledGroup>}
      </WideModalSection>

      <WideModalSection
        title={t('changeorders.section_quantities', { defaultValue: 'Quantities & rates' })}
        columns={2}
      >
        <WideModalField
          label={t('changeorders.orig_qty', { defaultValue: 'Original Qty' })}
          htmlFor="item-orig-qty"
        >
          <input
            id="item-orig-qty"
            type="number"
            min={0}
            step="any"
            value={origQty}
            onChange={(e) => setOrigQty(parseFloat(e.target.value) || 0)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.new_qty', { defaultValue: 'New Qty' })}
          htmlFor="item-new-qty"
        >
          <input
            id="item-new-qty"
            type="number"
            min={0}
            step="any"
            value={newQty}
            onChange={(e) => setNewQty(parseFloat(e.target.value) || 0)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.orig_rate', { defaultValue: 'Original Rate' })}
          htmlFor="item-orig-rate"
        >
          <input
            id="item-orig-rate"
            type="number"
            min={0}
            step="any"
            value={origRate}
            onChange={(e) => setOrigRate(parseFloat(e.target.value) || 0)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.new_rate', { defaultValue: 'New Rate' })}
          htmlFor="item-new-rate"
        >
          <input
            id="item-new-rate"
            type="number"
            min={0}
            step="any"
            value={newRate}
            onChange={(e) => setNewRate(parseFloat(e.target.value) || 0)}
            className={`oe-input-lg ${fieldCls}`}
          />
        </WideModalField>
        <div className="sm:col-span-2 rounded-lg bg-surface-secondary p-3 text-sm">
          <span className="text-content-secondary">{t('changeorders.cost_delta', { defaultValue: 'Cost Delta' })}:</span>{' '}
          <span className={`whitespace-nowrap ${costDelta >= 0 ? 'font-semibold text-semantic-error' : 'font-semibold text-semantic-success'}`}>
            {formatSignedCurrency(costDelta, currency)}
          </span>
        </div>
      </WideModalSection>
    </WideModal>
    {showBoqPicker && (
      <BoqPositionPickerDialog
        projectId={projectId}
        currency={currency}
        onClose={() => setShowBoqPicker(false)}
        onPick={applyBoqPick}
      />
    )}
    <OverrideReasonDialog
      open={askReason}
      busy={mutation.isPending}
      onCancel={() => setAskReason(false)}
      onConfirm={(reason) => mutation.mutate(reason)}
    />
    </>
  );
}

/* ── BOQ position picker (CONN-45) ─────────────────────────────────────── */

/** A BOQ position chosen in the picker, flattened to just the fields a
 *  change-order line seeds from plus enough provenance to deep-link back. */
interface BoqPositionPick {
  id: string;
  boqId: string;
  ordinal: string;
  description: string;
  unit: string;
  quantity: number;
  unit_rate: number;
}

interface BoqListItem {
  id: string;
  name: string;
  /** A locked bill takes no writes, so it is never a candidate for an
   *  approved change order's scope. Optional because older callers of the
   *  same endpoint only ever read the id and the name. */
  is_locked?: boolean;
}

interface BoqPositionRow {
  id: string;
  boq_id: string;
  parent_id: string | null;
  ordinal: string;
  description: string;
  unit: string;
  quantity: number;
  unit_rate: number;
}

interface BoqWithPositions {
  positions: BoqPositionRow[];
}

/**
 * Two-step picker: choose one of the project's BOQs, then a leaf position
 * within it. Picking a position pre-fills the change-order line's
 * description, unit and original quantity/rate. Sections (rows with a 0 rate
 * and 0 quantity that carry children) are still selectable but the buyer
 * normally picks a priced leaf.
 */
function BoqPositionPickerDialog({
  projectId,
  currency,
  onClose,
  onPick,
}: {
  projectId: string;
  currency: string;
  onClose: () => void;
  onPick: (pick: BoqPositionPick) => void;
}) {
  const { t } = useTranslation();
  const [boqId, setBoqId] = useState('');
  const [search, setSearch] = useState('');

  const { data: boqs = [], isLoading: boqsLoading } = useQuery({
    queryKey: ['changeorders', 'boqs', projectId],
    queryFn: () => apiGet<BoqListItem[]>(`/v1/boq/boqs/?project_id=${projectId}`),
    select: (d): BoqListItem[] => normalizeListResponse(d),
    enabled: !!projectId,
  });

  const { data: boqDetail, isLoading: posLoading } = useQuery({
    queryKey: ['changeorders', 'boq-positions', boqId],
    queryFn: () => apiGet<BoqWithPositions>(`/v1/boq/boqs/${boqId}`),
    enabled: !!boqId,
  });

  const positions = useMemo(() => {
    const rows = boqDetail?.positions ?? [];
    const filtered = search.trim()
      ? rows.filter((p) => matchesSearch(search, p.description, p.ordinal))
      : rows;
    return filtered.slice(0, 300);
  }, [boqDetail, search]);

  const fieldCls =
    'w-full';

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('changeorders.boq_picker_title', { defaultValue: 'Pick from BOQ' })}
      size="lg"
      footer={
        <Button variant="ghost" onClick={onClose}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
      }
    >
      <WideModalSection columns={1}>
        <WideModalField
          label={t('changeorders.boq_picker_boq', { defaultValue: 'BOQ' })}
          htmlFor="boq-picker-boq"
          span={1}
        >
          <select
            id="boq-picker-boq"
            value={boqId}
            onChange={(e) => setBoqId(e.target.value)}
            disabled={boqsLoading}
            className={`oe-select-lg ${fieldCls}`}
          >
            <option value="">
              {boqsLoading
                ? t('common.loading', { defaultValue: 'Loading...' })
                : boqs.length > 0
                  ? t('common.select_boq', { defaultValue: 'Select BOQ...' })
                  : t('boq.no_boqs', { defaultValue: 'No BOQs found' })}
            </option>
            {boqs.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        </WideModalField>

        {boqId && (
          <WideModalField
            label={t('common.search', { defaultValue: 'Search' })}
            htmlFor="boq-picker-search"
            span={1}
          >
            <input
              id="boq-picker-search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t('changeorders.boq_picker_search_placeholder', {
                defaultValue: 'Filter by description or ordinal…',
              })}
              className={`oe-input-lg ${fieldCls}`}
              autoComplete="off"
            />
          </WideModalField>
        )}

        {boqId && (
          posLoading ? (
            <SkeletonTable rows={6} columns={3} />
          ) : positions.length === 0 ? (
            <p className="rounded-lg border border-dashed border-border px-3 py-6 text-center text-xs text-content-tertiary">
              {t('changeorders.boq_picker_empty', {
                defaultValue: 'No positions match. Pick another BOQ or clear the filter.',
              })}
            </p>
          ) : (
            <div className="max-h-80 overflow-y-auto rounded-lg border border-border">
              <table className="oe-table w-full">
                <thead className="sticky top-0">
                  <tr>
                    <th>
                      {t('changeorders.boq_picker_ordinal', { defaultValue: 'Ord.' })}
                    </th>
                    <th>
                      {t('common.description', { defaultValue: 'Description' })}
                    </th>
                    <th className="text-right">
                      {t('changeorders.boq_picker_qty', { defaultValue: 'Qty' })}
                    </th>
                    <th className="text-right">
                      {t('changeorders.boq_picker_rate', { defaultValue: 'Rate' })}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {positions.map((p) => (
                    <tr
                      key={p.id}
                      onClick={() =>
                        onPick({
                          id: p.id,
                          boqId: p.boq_id || boqId,
                          ordinal: p.ordinal,
                          description: p.description,
                          unit: p.unit,
                          quantity: Number(p.quantity) || 0,
                          unit_rate: Number(p.unit_rate) || 0,
                        })
                      }
                      className="cursor-pointer"
                    >
                      <td className="font-mono text-content-secondary whitespace-nowrap">
                        {p.ordinal}
                      </td>
                      <td>{p.description}</td>
                      <td className="text-right tabular-nums text-content-secondary">
                        {formatQuantity(p.quantity)} {p.unit}
                      </td>
                      <td className="text-right tabular-nums text-content-secondary">
                        {formatCurrency(Number(p.unit_rate) || 0, currency)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}
      </WideModalSection>
    </WideModal>
  );
}

/* ── Approval Chain Builder ────────────────────────────────────────────── */

interface DirectoryUser {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
}

/** Friendly display name for a directory user. */
function userLabel(u: DirectoryUser): string {
  return (u.full_name || '').trim() || u.email || u.id;
}

/**
 * Approver picker — searches the user directory by name/email and lets the
 * admin add approvers in step order (reorder + remove). This replaces the
 * old raw-UUID textarea so a real PM can build the chain by name.
 *
 * If the directory cannot be loaded (e.g. the caller lacks the users.list
 * permission), it degrades to a paste-UUID textarea so the feature still
 * works rather than dead-ending.
 */
function ApprovalChainBuilderDialog({
  onClose,
  onConfirm,
  busy,
}: {
  onClose: () => void;
  onConfirm: (approverUserIds: string[]) => void;
  busy: boolean;
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  // Ordered approver list (step 1 first). Holds the full user object so the
  // chip can show a name without a second lookup.
  const [chosen, setChosen] = useState<DirectoryUser[]>([]);
  // Fallback textarea state (only used when the directory query failed).
  const [raw, setRaw] = useState('');

  const canListUsers = useHasPermission('users.list');
  const { data: users = [], isError: dirError } = useQuery({
    queryKey: ['users-directory'],
    queryFn: () => apiGet<DirectoryUser[]>('/v1/users/?limit=200&is_active=true'),
    staleTime: 60_000,
    enabled: canListUsers,
  });

  const chosenIds = useMemo(() => new Set(chosen.map((u) => u.id)), [chosen]);
  const matches = useMemo(() => {
    const pool = users.filter((u) => !chosenIds.has(u.id));
    if (!search.trim()) return pool.slice(0, 8);
    return pool
      .filter((u) => matchesSearch(search, userLabel(u), u.email, u.role))
      .slice(0, 8);
  }, [users, chosenIds, search]);

  const addUser = (u: DirectoryUser) => {
    if (chosen.length >= 20 || chosenIds.has(u.id)) return;
    setChosen((prev) => [...prev, u]);
    setSearch('');
  };
  const removeAt = (idx: number) =>
    setChosen((prev) => prev.filter((_, i) => i !== idx));
  const moveUp = (idx: number) =>
    setChosen((prev) => {
      if (idx <= 0) return prev;
      const next = [...prev];
      [next[idx - 1], next[idx]] = [next[idx]!, next[idx - 1]!];
      return next;
    });
  const moveDown = (idx: number) =>
    setChosen((prev) => {
      if (idx >= prev.length - 1) return prev;
      const next = [...prev];
      [next[idx + 1], next[idx]] = [next[idx]!, next[idx + 1]!];
      return next;
    });

  // Fallback parsing (raw textarea).
  const rawIds = useMemo(
    () =>
      raw
        .split(/[\s,;]+/)
        .map((x) => x.trim())
        .filter((x) => x.length > 0),
    [raw],
  );
  const rawLooksValid =
    rawIds.length > 0 &&
    rawIds.length <= 20 &&
    rawIds.every((id) => /^[0-9a-f-]{32,36}$/i.test(id));

  // A role without users.list never loads the directory, which is the same
  // situation as a failed load: fall back to pasting ids.
  const usePicker = canListUsers && !dirError;
  const canSubmit = usePicker ? chosen.length > 0 : rawLooksValid;
  const handleConfirm = () =>
    onConfirm(usePicker ? chosen.map((u) => u.id) : rawIds);

  const fieldCls =
    'oe-input-lg w-full';

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('changeorders.approval_chain_builder_title', {
        defaultValue: 'Start approval chain',
      })}
      size="md"
      busy={busy}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            disabled={!canSubmit || busy}
            onClick={handleConfirm}
          >
            {busy
              ? t('common.saving', { defaultValue: 'Saving…' })
              : t('changeorders.approval_chain_start_action', {
                  defaultValue: 'Start chain',
                })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={1}>
        <p className="text-xs text-content-tertiary">
          {t('changeorders.approver_user_ids_hint', {
            defaultValue:
              'Steps run sequentially: step 1 acts first, then step 2, etc. Each approver only sees the change order when their step becomes active.',
          })}
        </p>

        {usePicker ? (
          <>
            <WideModalField
              label={t('changeorders.approver_search_label', {
                defaultValue: 'Add approver (search by name or email)',
              })}
              htmlFor="approver-search"
              span={1}
            >
              <input
                id="approver-search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                disabled={busy}
                placeholder={t('changeorders.approver_search_placeholder', {
                  defaultValue: 'Start typing a name…',
                })}
                className={fieldCls}
                autoComplete="off"
              />
            </WideModalField>

            {/* Suggestion list */}
            {matches.length > 0 && (
              <ul className="max-h-44 overflow-y-auto rounded-lg border border-border divide-y divide-border-light">
                {matches.map((u) => (
                  <li key={u.id}>
                    <button
                      type="button"
                      onClick={() => addUser(u)}
                      disabled={busy || chosen.length >= 20}
                      className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-surface-secondary disabled:opacity-50"
                    >
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-content-primary">{userLabel(u)}</span>
                        <span className="block truncate text-xs text-content-tertiary">{u.email} · {u.role}</span>
                      </span>
                      <Plus size={14} className="shrink-0 text-content-tertiary" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {search.trim() && matches.length === 0 && (
              <p className="text-xs text-content-tertiary">
                {t('changeorders.approver_no_match', { defaultValue: 'No matching active users.' })}
              </p>
            )}

            {/* Chosen approvers, in step order */}
            {chosen.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border px-3 py-4 text-center text-xs text-content-tertiary">
                {t('changeorders.approver_chain_empty', {
                  defaultValue: 'No approvers added yet. Search above and add them in the order they should sign off.',
                })}
              </p>
            ) : (
              <ol className="space-y-2">
                {chosen.map((u, idx) => (
                  <li
                    key={u.id}
                    className="flex items-center gap-2 rounded-lg border border-border bg-surface-secondary/40 px-3 py-2"
                  >
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-oe-blue-subtle text-2xs font-semibold text-oe-blue-text">
                      {idx + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-content-primary">{userLabel(u)}</span>
                      <span className="block truncate text-xs text-content-tertiary">{u.email}</span>
                    </span>
                    <button
                      type="button"
                      onClick={() => moveUp(idx)}
                      disabled={busy || idx === 0}
                      aria-label={t('changeorders.approver_move_up', { defaultValue: 'Move up' })}
                      className="text-content-tertiary hover:text-content-primary disabled:opacity-30"
                    >
                      <ArrowUp size={14} />
                    </button>
                    <button
                      type="button"
                      onClick={() => moveDown(idx)}
                      disabled={busy || idx === chosen.length - 1}
                      aria-label={t('changeorders.approver_move_down', { defaultValue: 'Move down' })}
                      className="text-content-tertiary hover:text-content-primary disabled:opacity-30"
                    >
                      <ArrowDown size={14} />
                    </button>
                    <button
                      type="button"
                      onClick={() => removeAt(idx)}
                      disabled={busy}
                      aria-label={t('changeorders.approver_remove', { defaultValue: 'Remove approver' })}
                      className="text-content-tertiary hover:text-semantic-error"
                    >
                      <Trash2 size={14} />
                    </button>
                  </li>
                ))}
              </ol>
            )}
          </>
        ) : (
          // Directory unavailable (no users.list permission) — fall back to
          // pasting UUIDs so the feature is never a dead end.
          <WideModalField
            label={t('changeorders.approver_user_ids_label', {
              defaultValue: 'Approver user ids (one per line, in step order)',
            })}
            htmlFor="approver-user-ids"
            span={1}
          >
            <textarea
              id="approver-user-ids"
              value={raw}
              onChange={(e) => setRaw(e.target.value)}
              rows={5}
              disabled={busy}
              placeholder={'b1f7e8e2-…\n5c0a9d1f-…\n8e4f1a32-…'}
              className="oe-textarea w-full font-mono"
            />
            <p className="mt-1 text-xs text-content-tertiary">
              {t('changeorders.approver_directory_unavailable', {
                defaultValue: 'The user directory is unavailable, so paste approver ids one per line in step order.',
              })}
            </p>
          </WideModalField>
        )}
      </WideModalSection>
    </WideModal>
  );
}

/* ── Workflow Stepper ─────────────────────────────────────────────────── */

function WorkflowStepper({ status, t }: { status: string; t: (key: string, opts?: Record<string, unknown>) => string }) {
  const steps = [
    { key: 'draft', label: t('changeorders.status_draft', { defaultValue: 'Draft' }) },
    { key: 'submitted', label: t('changeorders.status_submitted', { defaultValue: 'Submitted' }) },
    { key: 'approved', label: t('changeorders.status_approved', { defaultValue: 'Approved' }) },
    { key: 'executed', label: t('changeorders.status_executed', { defaultValue: 'Executed' }) },
  ];

  // Map status to step index — mirrors the backend FSM. A rejected CO sits on
  // the step it was rejected from (submitted) so the cross renders in place.
  const statusIndex: Record<string, number> = { draft: 0, submitted: 1, approved: 2, executed: 3, rejected: 1 };
  const currentIdx = statusIndex[status] ?? 0;
  const isRejected = status === 'rejected';

  return (
    <div className="flex items-center gap-0 mb-6" role="list" aria-label={t('changeorders.workflow', { defaultValue: 'Workflow' })}>
      {steps.map((step, i) => {
        const isActive = i === currentIdx;
        const isCompleted = i < currentIdx;
        const isLast = i === steps.length - 1;
        // A rejected CO marks the step it stalled on (currentIdx) with a cross
        // rather than the final step, so the workflow reads truthfully.
        const showRejected = isRejected && i === currentIdx;

        return (
          <div key={step.key} className="flex items-center" role="listitem">
            <div className="flex flex-col items-center">
              <div className={`flex h-8 w-8 items-center justify-center rounded-full border-2 text-xs font-semibold transition-colors ${
                showRejected
                  ? 'border-semantic-error bg-semantic-error-bg text-semantic-error'
                  : isCompleted
                    ? 'border-semantic-success bg-semantic-success-bg text-semantic-success'
                    : isActive
                      ? 'border-oe-blue bg-oe-blue-subtle text-oe-blue-text'
                      : 'border-border-light bg-surface-secondary text-content-tertiary'
              }`}>
                {showRejected ? '\u2715' : isCompleted ? '\u2713' : i + 1}
              </div>
              <span className={`mt-1.5 text-2xs font-medium ${
                showRejected ? 'text-semantic-error' : isActive ? 'text-oe-blue' : isCompleted ? 'text-semantic-success' : 'text-content-tertiary'
              }`}>
                {showRejected ? t('changeorders.status_rejected', { defaultValue: 'Rejected' }) : step.label}
              </span>
            </div>
            {!isLast && (
              <div className={`h-0.5 w-12 mx-2 rounded ${
                isCompleted ? 'bg-semantic-success' : 'bg-border-light'
              }`} />
            )}
          </div>
        );
      })}
    </div>
  );
}

/* ── Detail View ───────────────────────────────────────────────────────── */

/**
 * The person on one audit milestone.
 *
 * The three audit columns are free text: a name someone typed, a contact id
 * and a user id are all legitimate, and the demo estate writes an id. The card
 * used to print whichever it got. An id that resolved to nobody stays visible
 * as unknown rather than vanishing, because the order WAS submitted and a
 * blank line says it was not.
 */
function PartyLine({ raw, name }: { raw: string | null; name?: string | null }) {
  const { t } = useTranslation();
  const party = resolvePartyName(raw, name);
  if (party.kind === 'none') return null;
  return (
    <p className="mt-0.5 text-xs text-content-tertiary">
      {party.kind === 'named' ? party.name : t('common.unknown', { defaultValue: 'Unknown' })}
    </p>
  );
}

function DetailView({
  orderId,
  onBack,
}: {
  orderId: string;
  onBack: () => void;
}) {
  const { t } = useTranslation();
  const orderLayout = useLayoutCustomizer(
    'changeorders.change_order',
    t('changeorders.document_title', { defaultValue: 'Change order' }),
  );
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const userRole = useAuthStore((s) => s.userRole);
  const accessToken = useAuthStore((s) => s.accessToken);
  const { confirm, ...confirmProps } = useConfirm();
  const [showAddItem, setShowAddItem] = useState(false);
  const [editingItem, setEditingItem] = useState<ChangeOrderItem | null>(null);
  const [showChainBuilder, setShowChainBuilder] = useState(false);
  const [showExternal, setShowExternal] = useState(false);

  // Only admins and managers can approve/reject change orders (backend
  // `changeorders.approve`). Everyone sees the buttons; below manager they are
  // disabled with the reason, so nobody clicks into a 403.
  const canApprove = roleAtLeast(userRole, 'manager');
  const approveReason = useRoleReason(canApprove, 'manager');
  // Line items need changeorders.update (editor).
  const editReason = useRoleReason(roleAtLeast(userRole, 'editor'), 'editor');
  // Marking a CO executed is editor-level (changeorders.update), like the line items.
  const currentUserId = useMemo(
    () => decodeUserIdFromToken(accessToken),
    [accessToken],
  );

  const { data: order, isLoading, isError } = useQuery({
    queryKey: ['changeorder', orderId],
    queryFn: () => apiGet<ChangeOrderWithItems>(`/v1/changeorders/${orderId}`),
    refetchOnWindowFocus: true,
  });
  // Four-eyes: the submitter cannot decide their own change order, so the buttons say so before a click.
  const isSubmitter = !!order?.submitted_by && !!currentUserId && String(order.submitted_by) === String(currentUserId);
  const decideReason =
    approveReason ||
    (isSubmitter ? t('changeorders.four_eyes_reason', { defaultValue: 'Another user must approve: you submitted this change order.' }) : undefined);

  const submitMut = useMutation({
    mutationFn: () => apiPost<ChangeOrder>(`/v1/changeorders/${orderId}/submit/`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      addToast({ type: 'success', title: t('changeorders.submitted', { defaultValue: 'Change order submitted' }) });
    },
    onError: (err: Error) => addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message }),
  });

  const approveMut = useMutation({
    // The approved scope is written into a bill of quantities. `boq_id` names
    // which one; the backend accepts the omission only where there is exactly
    // one unlocked bill and refuses with 409 where there are several, rather
    // than writing real money into a bill nobody chose.
    mutationFn: (boqId?: string) =>
      apiPost<ChangeOrder>(
        `/v1/changeorders/${orderId}/approve/${boqId ? `?boq_id=${encodeURIComponent(boqId)}` : ''}`,
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
      // Approval may revise a linked contract's total via the backend
      // subscriber - refresh contract views so the bumped value shows.
      queryClient.invalidateQueries({ queryKey: ['contracts'] });
      queryClient.invalidateQueries({ queryKey: ['schedule', 'approved-changes'] });
      addToast({ type: 'success', title: t('changeorders.approved', { defaultValue: 'Change order approved' }) });
    },
    onError: (err: Error) => {
      // Any of the four refusals says the same thing about this screen: the
      // bill list it was built from is out of date. A bill opened between load
      // and click makes the project ambiguous, a bill locked in that window
      // makes the named one unusable. Refetch either way, so the next attempt
      // is offered the bills that exist now.
      if (err instanceof ApiError && err.status === 409 && isWritebackRefusal(err.body)) {
        queryClient.invalidateQueries({ queryKey: ['changeorder-target-boqs', order?.project_id] });
      }
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message });
    },
  });

  const rejectMut = useMutation({
    mutationFn: () => apiPost<ChangeOrder>(`/v1/changeorders/${orderId}/reject/`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      addToast({ type: 'success', title: t('changeorders.rejected', { defaultValue: 'Change order rejected' }) });
    },
    onError: (err: Error) => addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message }),
  });

  // Terminal FSM step approved -> executed: the work has actually been carried
  // out on site. Needs changeorders.update (editor level) on the backend; the
  // button is shown to admins/managers/editors so a controller can close it out.
  const executeMut = useMutation({
    mutationFn: () => apiPost<ChangeOrder>(`/v1/changeorders/${orderId}/execute/`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
      addToast({ type: 'success', title: t('changeorders.executed', { defaultValue: 'Change order marked as executed' }) });
    },
    onError: (err: Error) => addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message }),
  });

  const canCostItems = useHasPermission('costmodel.write');
  const deleteItemMut = useMutation({
    mutationFn: (itemId: string) => apiDelete(`/v1/changeorders/${orderId}/items/${itemId}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      addToast({ type: 'success', title: t('changeorders.item_deleted', { defaultValue: 'Item deleted' }) });
    },
    onError: (err: Error) => addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message }),
  });

  // ── T3: construction-management-platform-style approval chain ──────────
  // Fetched alongside the order detail so the timeline is always in sync
  // with the cursor. Cheap query — typically 1-5 rows.
  const { data: approvals = [] } = useQuery<ApprovalRow[]>({
    queryKey: ['changeorder-approvals', orderId],
    queryFn: () => getApprovals(orderId),
    refetchOnWindowFocus: true,
  });

  // ── Which bill the approved scope lands in ────────────────────────────
  // The register never asked: it let the backend work the target out, which
  // was fine while the backend guessed the oldest unlocked bill and is not
  // fine now that it refuses to guess. On a project holding several unlocked
  // bills the approver names one here, and the approval carries that name.
  const { data: projectBoqs = [] } = useQuery({
    queryKey: ['changeorder-target-boqs', order?.project_id],
    queryFn: () => apiGet<BoqListItem[]>(`/v1/boq/boqs/?project_id=${order?.project_id}`),
    select: (d): BoqListItem[] => normalizeListResponse(d),
    enabled: Boolean(order?.project_id) && (order?.status === 'submitted' || showExternal),
  });
  // A locked bill takes no writes, so it is not a candidate - the same filter
  // the backend applies, for the same reason.
  const targetBoqs = useMemo(() => projectBoqs.filter((b) => !b.is_locked), [projectBoqs]);
  const mustNameBoq = targetBoqs.length > 1;
  const [targetBoqId, setTargetBoqId] = useState('');

  // The chain authorises by name, not by role: `advance_approval` carries no
  // role dependency, and the timeline below hands its decision buttons to
  // whoever sits at the cursor regardless of `canApprove`. An approver who is
  // neither admin nor manager still gets the refusal, so the picker follows
  // the rule the timeline follows instead of the role gate the single-step
  // path uses - otherwise that approver is asked a question with no field to
  // answer it in.
  const isActiveChainApprover = useMemo(() => {
    const step = order?.current_approval_step;
    if (!currentUserId || !step) return false;
    const active = approvals.find((r) => r.step_order === step);
    return !!active && active.decision === 'pending' && active.approver_user_id === currentUserId;
  }, [approvals, currentUserId, order?.current_approval_step]);

  // Resolve approver UUIDs to display names for the timeline. Best-effort:
  // if the directory is unavailable (no users.list permission) the timeline
  // falls back to the id snippet on its own.
  const canListUsers = useHasPermission('users.list');
  const { data: directory = [] } = useQuery<DirectoryUser[]>({
    queryKey: ['users-directory'],
    queryFn: () => apiGet<DirectoryUser[]>('/v1/users/?limit=200&is_active=true'),
    staleTime: 60_000,
    enabled: approvals.length > 0 && canListUsers,
  });
  const approverNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const u of directory) map[u.id] = userLabel(u);
    return map;
  }, [directory]);

  const startChainMut = useMutation({
    mutationFn: (approverUserIds: string[]) =>
      startApprovalChain(orderId, approverUserIds),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({
        queryKey: ['changeorder-approvals', orderId],
      });
      setShowChainBuilder(false);
      addToast({
        type: 'success',
        title: t('changeorders.approval_chain_started', {
          defaultValue: 'Approval chain started',
        }),
      });
    },
    onError: (err: Error) =>
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: err.message,
      }),
  });

  const advanceMut = useMutation({
    mutationFn: (input: {
      decision: 'approved' | 'rejected';
      comments: string;
    }) =>
      advanceApproval(orderId, {
        decision: input.decision,
        comments: input.comments || undefined,
        // Only the final step writes into a bill, and the backend ignores the
        // field on every earlier one, so it is sent whenever a bill has been
        // named rather than gated on a step count computed twice.
        boq_id: targetBoqId || undefined,
      }),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({
        queryKey: ['changeorder-approvals', orderId],
      });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
      // The last step approves the order, with the same effects as the single-step path.
      queryClient.invalidateQueries({ queryKey: ['contracts'] });
      queryClient.invalidateQueries({ queryKey: ['schedule', 'approved-changes'] });
      addToast({
        type: 'success',
        title:
          variables.decision === 'approved'
            ? t('changeorders.approval_step_approved', {
                defaultValue: 'Step approved',
              })
            : t('changeorders.approval_step_rejected', {
                defaultValue: 'Change order rejected',
              }),
      });
    },
    onError: (err: Error) => {
      // The final step runs the same writeback check the single-step path
      // does, so it earns the same refusals over the same stale list.
      if (err instanceof ApiError && err.status === 409 && isWritebackRefusal(err.body)) {
        queryClient.invalidateQueries({ queryKey: ['changeorder-target-boqs', order?.project_id] });
      }
      addToast({
        type: 'error',
        title: t('common.error', { defaultValue: 'Error' }),
        message: err.message,
      });
    },
  });

  if (isLoading || (!order && !isError)) {
    return <SkeletonCard className="my-6" />;
  }

  if (isError || !order) {
    return (
      <div>
        <button
          onClick={onBack}
          aria-label={t('changeorders.back_to_list', { defaultValue: 'Back to change orders list' })}
          className="inline-flex items-center gap-1.5 text-sm text-content-secondary hover:text-content-primary mb-3"
        >
          <ArrowLeft size={14} />
          {t('common.back', { defaultValue: 'Back' })}
        </button>
        <Card className="py-12">
          <EmptyState
            icon={<AlertTriangle size={28} strokeWidth={1.5} />}
            title={t('common.error', { defaultValue: 'Error' })}
            description={t('changeorders.load_error', { defaultValue: 'Failed to load change order. Please try again.' })}
          />
        </Card>
      </div>
    );
  }

  const canEdit = itemsAreEditable(order.status);
  const lockedKind = itemsLockedReason(order.status);
  const itemsLockedText =
    lockedKind === 'under_review'
      ? t('changeorders.items_locked_review', {
          defaultValue: 'Line items can only be changed while the change order is a draft; this one is under review.',
        })
      : lockedKind
        ? t('changeorders.items_locked_closed', {
            defaultValue: 'Line items are fixed once the change order is decided.',
          })
        : null;

  return (
    <div>
      {orderLayout.drawer}
      {/* Header */}
      <div className="mb-6">
        <nav className="flex items-center gap-1.5 text-sm mb-4" aria-label={t('common.breadcrumb', { defaultValue: 'Breadcrumb' })}>
          <button
            onClick={onBack}
            aria-label={t('changeorders.back_to_list', { defaultValue: 'Back to change orders list' })}
            className="text-content-secondary hover:text-oe-blue transition-colors"
          >
            {t('nav.change_orders', { defaultValue: 'Change Orders' })}
          </button>
          <ChevronRight size={12} className="text-content-tertiary" />
          <span className="text-content-primary font-medium">{order.code}</span>
        </nav>

        <WorkflowStepper status={order.status} t={t} />

        {/* Issue #435: warn when a standalone CO exists alongside active VOs */}
        {typeof (order.metadata as Record<string, unknown>)?.standalone_overlap_warning === 'string' && (
          <div className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning/5 p-3 text-sm text-content-secondary">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-semantic-warning" />
            <span>{(order.metadata as Record<string, string>).standalone_overlap_warning}</span>
          </div>
        )}

        {/* Issue #435 chunk 3: variation-source banner for COs auto-created
            from a variation order. The origin stamp and both ids come from
            metadata written by VariationsService.convert_vr_to_vo. */}
        {(() => {
          const meta = (order.metadata ?? {}) as {
            origin?: string;
            variation_order_id?: string;
            variation_request_id?: string;
          };
          if (meta.origin !== 'variations.convert_vr_to_vo') return null;
          // "VO-" and "VR-" stay untranslated on purpose. They are the series
          // prefixes the variations module stores in a record's code
          // (`VO-0001`, `VR-0001`), so a reader matches this reference to the
          // register by them in any language. The words that say what the
          // reference is are the translated labels rendered beside it.
          const voRef = meta.variation_order_id
            ? `VO-${meta.variation_order_id.slice(0, 8)}`
            : null;
          const vrRef = meta.variation_request_id
            ? `VR-${meta.variation_request_id.slice(0, 8)}`
            : null;
          const approvedValue = formatSignedCurrency(
            Number(order.cost_impact),
            order.currency,
          );
          return (
            <div className="mb-4 flex items-start gap-2 rounded-lg border border-oe-blue/25 bg-oe-blue/[0.06] dark:bg-oe-blue/[0.1] p-3 text-sm text-content-secondary">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-oe-blue" />
              <div className="min-w-0">
                <p className="font-medium text-content-primary">
                  {t('changeorders.variation_source_title', {
                    defaultValue: 'Generated from Variation Order',
                  })}
                </p>
                <p className="mt-0.5 text-content-secondary">
                  {voRef && (
                    <span className="font-mono text-xs">{voRef}</span>
                  )}
                  {voRef && vrRef && (
                    <span className="mx-1.5 text-content-tertiary">/</span>
                  )}
                  {vrRef && (
                    <>
                      {t('changeorders.variation_source_originating', {
                        defaultValue: 'Originating Request',
                      })}{' '}
                      <span className="font-mono text-xs">{vrRef}</span>
                    </>
                  )}
                  {(voRef || vrRef) && (
                    <span className="mx-1.5 text-content-tertiary">/</span>
                  )}
                  {t('changeorders.variation_source_approved_value', {
                    defaultValue: 'Approved commercial value:',
                  })}{' '}
                  <span className="font-semibold text-content-primary">{approvedValue}</span>
                </p>
              </div>
            </div>
          );
        })()}

        {/* A draft the platform raised from an answered RFI or a closed NCR
            with a cost impact. Says where it came from and that nothing has
            been applied, so a person reviews it rather than mistaking it for
            an instruction somebody already gave. Only while it is a draft. */}
        {(() => {
          const src = changeOrderSource(order.metadata as Record<string, unknown> | undefined);
          if (!src || !src.autoDrafted || order.status !== 'draft') return null;
          const label =
            src.number ||
            (src.kind === 'rfi'
              ? t('changeorders.source_kind_rfi', { defaultValue: 'RFI' })
              : src.kind === 'design_revision'
                ? t('changeorders.source_kind_design', { defaultValue: 'Design revision' })
                : t('changeorders.source_kind_ncr', { defaultValue: 'NCR' }));
          return (
            <div
              className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning/5 p-3 text-sm text-content-secondary"
              data-testid="co-auto-draft-banner"
            >
              <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-semantic-warning" />
              <div className="min-w-0 flex-1">
                <p className="font-medium text-content-primary">
                  {t('changeorders.auto_draft_title', {
                    defaultValue: 'Drafted automatically from {{source}}',
                    source: label,
                  })}
                </p>
                <p className="mt-0.5">
                  {t('changeorders.auto_draft_body', {
                    defaultValue:
                      'Nothing has been applied to the budget or the contract. Check the amount, the days and the scope, then submit it for approval or reject it.',
                  })}
                </p>
              </div>
              <Button variant="secondary" size="sm" onClick={() => navigate(src.to)}>
                {t('changeorders.auto_draft_open_source', {
                  defaultValue: 'Open {{source}}',
                  source: label,
                })}
              </Button>
            </div>
          );
        })()}

        {/* The NCR wrote its cost in a way that is not one clear amount, so
            the order carries 0. Show what was written so the reviewer enters
            the amount instead of approving the zero. Drafts only, by hand or
            automatic alike. */}
        {(() => {
          const src = changeOrderSource(order.metadata as Record<string, unknown> | undefined);
          if (!src?.amountUnread || order.status !== 'draft') return null;
          return (
            <div
              className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning/5 p-3 text-sm text-content-secondary"
              data-testid="co-amount-unread"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-semantic-warning" />
              <p className="min-w-0 flex-1">
                {t('changeorders.amount_unread', {
                  defaultValue:
                    'The NCR gives the cost as "{{written}}", which could not be read as one amount. The amount stays at 0 until you enter it.',
                  written: src.amountUnread,
                })}
              </p>
            </div>
          );
        })()}

        <div className="flex items-start justify-between">
          <div>
            <div className="flex items-center gap-3">
              {/* Single semantic <h1> for the detail sub-view (the list view
                  gets its <h1> from PageHeader's srTitle); style class keeps
                  the prior visual size so nothing shifts. */}
              <h1 className="text-xl font-semibold text-content-primary">{order.code}</h1>
              <Badge variant={STATUS_COLORS[order.status] || 'neutral'} icon={STATUS_ICON[order.status]}>{translateStatus(order.status, t)}</Badge>
              {order.external_approval && (
                <Badge variant="warning">{t('changeorders.external_badge', { defaultValue: 'Approved outside' })}</Badge>
              )}
            </div>
            <h2 className="mt-1 text-lg text-content-secondary">{designRecordName(t, order.title)}</h2>
            {order.description && (
              <p className="mt-2 text-sm text-content-tertiary max-w-2xl whitespace-pre-line">{designRecordText(t, order.description)}</p>
            )}
          </div>

          <div className="flex gap-2 items-center">
            {/* The printed form with its line items, in any status. Open to
                every reader, unlike the workflow actions beside it. */}
            <RecordPdfButton
              download={(locale) => downloadChangeOrderPdf(order.id, locale, order.code)}
              testId="changeorder-pdf"
              onCustomize={orderLayout.open({ recordId: order.id, projectId: order.project_id })}
            />
            <IssueDocumentButton
              kind="changeorders.change_order"
              recordId={order.id}
              fallbackName={order.code || 'change-order'}
              testId="changeorder-document"
            />
            {order.status === 'draft' && (
              <Button variant="primary" size="sm" onClick={async () => {
                const ok = await confirm({
                  title: t('changeorders.submit_confirm_title', { defaultValue: 'Submit change order?' }),
                  message: t('changeorders.submit_confirm', { defaultValue: 'Submit this change order for review? This cannot be undone.' }),
                  confirmLabel: t('changeorders.submit', { defaultValue: 'Submit' }),
                  variant: 'warning',
                });
                if (ok) submitMut.mutate();
              }} disabled={submitMut.isPending}>
                <Send size={14} className="mr-1.5" />
                {t('changeorders.submit', { defaultValue: 'Submit' })}
              </Button>
            )}
            {order.status === 'draft' && (
              <Button variant="secondary" size="sm" disabledReason={approveReason} onClick={() => setShowExternal(true)}>
                {t('changeorders.external_action', { defaultValue: 'Record as approved outside' })}
              </Button>
            )}
            {/* Several unlocked bills on the project means the approval has a
                question to answer, and the backend refuses it rather than
                guessing. The picker is what answers it - it is shown for the
                chain path too, where the last approver drives the same
                writeback from the timeline below. Rendering it only next to
                the Approve button would leave that path with a refusal and no
                field to reply in. */}
            {order.status === 'submitted' && (canApprove || isActiveChainApprover) && mustNameBoq && (
              <select
                id="co-approve-target-boq"
                value={targetBoqId}
                onChange={(e) => setTargetBoqId(e.target.value)}
                aria-label={t('changeorders.approve_boq_label', {
                  defaultValue: 'Bill of quantities to receive the approved scope',
                })}
                className="oe-select"
              >
                <option value="">{t('common.select_boq', { defaultValue: 'Select BOQ...' })}</option>
                {targetBoqs.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            )}
            {/* Single-step Approve/Reject only applies to PLAIN change orders
                (no multi-step approval chain). Once an admin starts a chain,
                `approve_order` rejects this legacy path with HTTP 409 — so we
                hide these buttons and drive the decision through the
                ApprovalTimeline instead. */}
            {order.status === 'submitted' &&
              !order.current_approval_step &&
              approvals.length === 0 && (
              <>
                {!canApprove && (
                  <div className="flex items-center gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg px-3 py-1.5">
                    <CheckCircle2 size={14} className="text-semantic-warning" />
                    <p className="text-xs font-medium text-semantic-warning">
                      {t('changeorders.pending_approval', { defaultValue: 'Awaiting approval' })}
                    </p>
                  </div>
                )}
                  <Button variant="primary" size="sm" disabledReason={decideReason} onClick={async () => {
                    const ok = await confirm({
                      title: t('changeorders.approve_confirm_title', { defaultValue: 'Approve change order?' }),
                      message: t('changeorders.approve_confirm', { defaultValue: 'Approve this change order? Cost impact will be applied to the project budget.' }),
                      confirmLabel: t('changeorders.approve', { defaultValue: 'Approve' }),
                      variant: 'warning',
                    });
                    if (ok) approveMut.mutate(targetBoqId || undefined);
                  }} disabled={approveMut.isPending || (mustNameBoq && !targetBoqId)}>
                    <CheckCircle2 size={14} className="mr-1.5" />
                    {t('changeorders.approve', { defaultValue: 'Approve' })}
                  </Button>
                  <Button variant="ghost" size="sm" disabledReason={decideReason} onClick={async () => {
                    const ok = await confirm({
                      title: t('changeorders.reject_confirm_title', { defaultValue: 'Reject change order?' }),
                      message: t('changeorders.reject_confirm', { defaultValue: 'Reject this change order?' }),
                      confirmLabel: t('changeorders.reject', { defaultValue: 'Reject' }),
                      variant: 'warning',
                    });
                    if (ok) rejectMut.mutate();
                  }} disabled={rejectMut.isPending}>
                    <XCircle size={14} className="mr-1.5" />
                    {t('changeorders.reject', { defaultValue: 'Reject' })}
                  </Button>
              </>
            )}
            {/* Terminal step: an approved CO whose work has been done on site.
                Moves it approved -> executed so dashboards can tell committed
                from realised scope. */}
            {order.status === 'approved' && (
              <Button variant="secondary" size="sm" disabledReason={editReason} onClick={async () => {
                const ok = await confirm({
                  title: t('changeorders.execute_confirm_title', { defaultValue: 'Mark as executed?' }),
                  message: t('changeorders.execute_confirm', { defaultValue: 'Mark this change order as executed? This records that the scope change has been carried out on site. It cannot be undone.' }),
                  confirmLabel: t('changeorders.mark_executed', { defaultValue: 'Mark as executed' }),
                  variant: 'warning',
                });
                if (ok) executeMut.mutate();
              }} disabled={executeMut.isPending}>
                <CheckCheck size={14} className="mr-1.5" />
                {t('changeorders.mark_executed', { defaultValue: 'Mark as executed' })}
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Info cards */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
        <Card className="p-4">
          <p className="text-xs text-content-tertiary uppercase tracking-wide">
            {t('changeorders.reason', { defaultValue: 'Reason' })}
          </p>
          <p className="mt-1 text-sm font-medium text-content-primary">
            {t(`changeorders.reason_${order.reason_category}`, {
              defaultValue: getReasonLabels(t)[order.reason_category] || order.reason_category,
            })}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-content-tertiary uppercase tracking-wide flex items-center gap-1">
            {t('changeorders.cost_impact', { defaultValue: 'Cost Impact' })}
            {(order.metadata as Record<string, unknown>)?.origin === 'variations.convert_vr_to_vo' && (
              <span
                className="inline-flex items-center gap-0.5 rounded bg-oe-blue/10 px-1 py-px text-2xs font-medium text-oe-blue-text"
                title={t('changeorders.cost_inherited_hint', {
                  defaultValue: 'This value was inherited from the source variation order. You may override it if needed.',
                })}
              >
                <Lock size={9} />
                {t('changeorders.cost_inherited', { defaultValue: 'inherited' })}
              </span>
            )}
          </p>
          {(() => {
            const impact = Number(order.cost_impact);
            return (
              <p className={`mt-1 text-sm font-semibold whitespace-nowrap ${impact >= 0 ? 'text-semantic-error' : 'text-semantic-success'}`}>
                {formatSignedCurrency(impact, order.currency)}
              </p>
            );
          })()}
          <p className="mt-1 text-2xs text-content-tertiary leading-snug">
            {order.status === 'approved'
              ? t('changeorders.cost_impact_applied', {
                  defaultValue: 'Applied to the project budget (revised budget).',
                })
              : t('changeorders.cost_impact_pending', {
                  defaultValue: 'Applied to the project budget once approved.',
                })}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-content-tertiary uppercase tracking-wide">
            {t('changeorders.schedule_impact', { defaultValue: 'Schedule Impact' })}
          </p>
          <p className="mt-1 text-sm font-medium text-content-primary">
            {order.schedule_impact_days} {t('common.days', { defaultValue: 'days' })}
          </p>
        </Card>
        <Card className="p-4">
          <p className="text-xs text-content-tertiary uppercase tracking-wide">
            {t('common.created', { defaultValue: 'Created' })}
          </p>
          <p className="mt-1 text-sm font-medium text-content-primary">{formatDate(order.created_at)}</p>
        </Card>
      </div>

      {/* Claims evidence: how provable this change is from the contemporaneous
          record, and the reconciled evidence thread assembled around it, ready
          to export for a claim. Both self-fetch and degrade to empty states. */}
      <div className="grid gap-4 lg:grid-cols-2 mb-6">
        <ProvabilityGauge projectId={order.project_id} subjectKind="change_order" subjectId={orderId} />
        <EvidenceThreadPanel projectId={order.project_id} subjectType="change_order" subjectId={orderId} />
      </div>

      {/* What-If impact simulator (TOP-30 #11). Hidden once a CO is rejected:
          there is nothing left to forecast. Publishing a scenario is allowed
          while the CO can still change (draft / submitted); the backend also
          enforces the changeorders.update permission. */}
      {order.status !== 'rejected' && (
        <ImpactSimulator
          orderId={orderId}
          status={order.status}
          defaultCost={order.cost_impact}
          defaultDays={order.schedule_impact_days}
          canPublish={order.status === 'draft' || order.status === 'submitted'}
          savedScenarios={
            Array.isArray((order.metadata as { simulations?: unknown[] })?.simulations)
              ? ((order.metadata as { simulations: SavedScenario[] }).simulations)
              : []
          }
        />
      )}

      {/* Audit trail. Each milestone has its own dedicated card keyed on its
          own timestamp column — a CO rejected straight from 'submitted' has
          only rejected_at, so reusing approved_at (BUG-351) used to hide the
          rejection entirely. */}
      {(order.submitted_at || order.approved_at || order.rejected_at) && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
          {order.submitted_at && (
            <Card className="p-4">
              <p className="text-xs text-content-tertiary uppercase tracking-wide">
                {t('changeorders.submitted_at', { defaultValue: 'Submitted' })}
              </p>
              <p className="mt-1 text-sm font-medium text-content-primary">{formatDate(order.submitted_at)}</p>
              <PartyLine raw={order.submitted_by} name={order.submitted_by_name} />
            </Card>
          )}
          {order.approved_at && (
            <Card className="p-4">
              <p className="text-xs text-content-tertiary uppercase tracking-wide">
                {order.external_approval
                  ? t('changeorders.external_badge', { defaultValue: 'Approved outside' })
                  : t('changeorders.approved_at', { defaultValue: 'Approved' })}
              </p>
              <p className="mt-1 text-sm font-medium text-content-primary">{formatDate(order.approved_at)}</p>
              {order.external_approval ? (
                <p className="mt-0.5 text-xs text-content-tertiary">{order.external_approval.party}</p>
              ) : (
                <PartyLine raw={order.approved_by} name={order.approved_by_name} />
              )}
            </Card>
          )}
          {order.rejected_at && (
            <Card className="p-4">
              <p className="text-xs text-semantic-error uppercase tracking-wide">
                {t('changeorders.rejected_at', { defaultValue: 'Rejected' })}
              </p>
              <p className="mt-1 text-sm font-medium text-content-primary">{formatDate(order.rejected_at)}</p>
              <PartyLine raw={order.rejected_by} name={order.rejected_by_name} />
            </Card>
          )}
        </div>
      )}

      {order.external_approval && (
        <Card className="mb-6 p-4" data-testid="co-external-approval">
          <p className="text-sm font-medium text-content-primary">
            {t('changeorders.external_recorded', {
              defaultValue: 'Approved outside, recorded by {{name}} on {{date}}',
              name: order.external_approval.recorded_by_name || t('common.unknown', { defaultValue: 'Unknown' }),
              date: formatDate(order.external_approval.recorded_at),
            })}
          </p>
          <dl className="mt-2 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {[
              [t('changeorders.external_approved_on', { defaultValue: 'Original approval date' }), formatDate(order.external_approval.approved_on)],
              [t('changeorders.external_effective_on', { defaultValue: 'Effective date' }), order.external_approval.effective_on ? formatDate(order.external_approval.effective_on) : ''],
              [t('changeorders.external_party', { defaultValue: 'Approved by (person or authority)' }), order.external_approval.party],
              [t('changeorders.external_reference', { defaultValue: 'External reference' }), order.external_approval.reference],
              [t('changeorders.external_evidence', { defaultValue: 'Evidence documents' }), fmtList(order.external_approval.documents.map((d) => d.name))],
              [t('changeorders.external_no_evidence', { defaultValue: 'Reason why there is no document' }), order.external_approval.no_evidence_reason],
            ]
              .filter(([, value]) => value)
              .map(([label, value]) => (
                <div key={label}>
                  <dt className="text-xs text-content-tertiary">{label}</dt>
                  <dd className="break-words text-content-primary">{value}</dd>
                </div>
              ))}
          </dl>
        </Card>
      )}

      <ChangeOrderAllocations
        orderId={order.id}
        poIds={order.linked_po_ids ?? []}
        allocations={order.commitment_allocations ?? []}
        amount={order.cost_impact}
        currency={order.currency}
        canEdit={order.status !== 'rejected'}
      />
      <ChangeOrderBondPremium key={`premium-${order.id}`} orderId={order.id} />

      {/* Related records — the commitment (PO) and RFI links the CO ties to,
          plus the source variation when this CO was mirrored from a variation
          order (service stamps origin + variation ids onto metadata). All ids
          are already on the GET /{id} payload; we just turn them into chips. */}
      {(() => {
        const poIds = order.linked_po_ids ?? [];
        const rfiIds = order.linked_rfi_ids ?? [];
        const meta = (order.metadata ?? {}) as {
          origin?: string;
          variation_order_id?: string;
          variation_request_id?: string;
          contract_id?: string;
        };
        // The variation this order mirrors, as the record itself (Issue
        // #435): the order where one exists, the request while it does not.
        // The bare variations register was the destination before, which
        // threw away the id that decided whether to draw the pill.
        const variationLink =
          meta.origin === 'variations.convert_vr_to_vo' ? linkedVariationDeepLink(meta) : null;
        const linkedContractId = meta.contract_id || '';
        // The RFI or NCR the order was raised from. An RFI already listed in
        // linked_rfi_ids gets its pill there, so it is not drawn twice.
        const sourceRecord = changeOrderSource(order.metadata as Record<string, unknown> | undefined);
        const sourcePill =
          sourceRecord && !(sourceRecord.kind === 'rfi' && rfiIds.includes(sourceRecord.id))
            ? sourceRecord
            : null;
        // Where the approval wrote the scope and the money. Stamped on the
        // order by the approval itself; an order approved before the stamp
        // existed carries none, and then no pill is drawn rather than one to
        // a bill the page would have to guess.
        // Execution is the normal end of an approved order and writes only
        // the status, so an executed order keeps both the stamp and the rows
        // it names; the pills stay with it.
        const writeback = changeOrderWriteback(order.metadata as Record<string, unknown> | undefined);
        const approvalLanded = order.status === 'approved' || order.status === 'executed';
        const landedInBoq = approvalLanded && !!writeback.boqId;
        const landedInBudget = approvalLanded && !!writeback.budgetRowId;
        if (
          poIds.length === 0 &&
          rfiIds.length === 0 &&
          !variationLink &&
          !linkedContractId &&
          !sourcePill &&
          !landedInBoq &&
          !landedInBudget
        ) {
          return null;
        }
        const chipCls =
          'flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 dark:bg-blue-950/20 dark:border-blue-800 px-2.5 py-1.5 text-xs text-blue-700 dark:text-blue-300 hover:bg-blue-100 transition-colors';
        return (
          <div className="mb-6">
            <h3 className="oe-section-title mb-3">
              {t('changeorders.related_records', { defaultValue: 'Related' })}
            </h3>
            <div className="flex flex-wrap items-center gap-2">
              {variationLink && (
                <button
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(variationLink)}
                  title={t('changeorders.from_variation_hint', {
                    defaultValue: 'Open the variation order this change order was created from',
                  })}
                >
                  <GitBranch size={12} />
                  {t('changeorders.from_variation', { defaultValue: 'From variation' })}
                </button>
              )}
              {sourcePill && (
                <button
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(sourcePill.to)}
                  title={
                    sourcePill.kind === 'rfi'
                      ? t('changeorders.source_hint_rfi', {
                          defaultValue: 'Open the RFI this change order was raised from',
                        })
                      : sourcePill.kind === 'design_revision'
                        ? t('changeorders.source_hint_design', {
                            defaultValue: 'Open the design revision this change order was raised from',
                          })
                        : t('changeorders.source_hint_ncr', {
                            defaultValue: 'Open the NCR this change order was raised from',
                          })
                  }
                >
                  {sourcePill.kind === 'rfi' ? (
                    <HelpCircle size={12} />
                  ) : sourcePill.kind === 'design_revision' ? (
                    <GitBranch size={12} />
                  ) : (
                    <AlertTriangle size={12} />
                  )}
                  {sourcePill.number ||
                    (sourcePill.kind === 'rfi'
                      ? t('changeorders.source_kind_rfi', { defaultValue: 'RFI' })
                      : sourcePill.kind === 'design_revision'
                        ? t('changeorders.source_kind_design', { defaultValue: 'Design revision' })
                        : t('changeorders.source_kind_ncr', { defaultValue: 'NCR' }))}
                </button>
              )}
              {linkedContractId && (
                <button
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(contractDeepLink(linkedContractId))}
                  title={linkedContractId}
                >
                  <FileText size={12} />
                  {t('changeorders.applies_to_contract', { defaultValue: 'Applies to contract' })}
                </button>
              )}
              {landedInBoq && writeback.boqId && (
                <button
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(boqDeepLink(writeback.boqId as string, writeback.boqSectionId))}
                  title={t('changeorders.written_into_boq_hint', {
                    defaultValue: 'Open the bill of quantities on the section this change order added',
                  })}
                >
                  <Table2 size={12} />
                  {t('changeorders.written_into_boq', { defaultValue: 'BOQ section' })}
                </button>
              )}
              {landedInBudget && (
                <button
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(FINANCE_BUDGETS_LINK)}
                  title={t('changeorders.revised_budget_hint', {
                    defaultValue: 'Open the budget lines, where this change order is recorded as a revised-budget row',
                  })}
                >
                  <Wallet size={12} />
                  {t('changeorders.revised_budget', { defaultValue: 'Revised budget' })}
                </button>
              )}
              {poIds.map((poId, i) => (
                <button
                  key={`po-${poId}`}
                  type="button"
                  className={chipCls}
                  onClick={() => navigate('/procurement')}
                  title={poId}
                >
                  <ShoppingCart size={12} />
                  {t('changeorders.linked_po', {
                    defaultValue: 'PO {{n}}',
                    n: i + 1,
                  })}
                </button>
              ))}
              {rfiIds.map((rfiId, i) => (
                <button
                  key={`rfi-${rfiId}`}
                  type="button"
                  className={chipCls}
                  onClick={() => navigate(`/rfi/${encodeURIComponent(rfiId)}`)}
                  title={rfiId}
                >
                  <HelpCircle size={12} />
                  {t('changeorders.linked_rfi', {
                    defaultValue: 'RFI {{n}}',
                    n: i + 1,
                  })}
                </button>
              ))}
            </div>
          </div>
        );
      })()}

      {/* T3: construction-management-platform-style approval chain. Shown when the CO has either
          a chain already or is in 'submitted' state (so an admin/manager
          can start one). Hidden on plain draft/approved/rejected COs with
          no chain to avoid cluttering simple workflows. */}
      {(approvals.length > 0 || order.status === 'submitted') && (
        <div className="mb-6">
          <div className="flex items-center justify-between mb-3">
            <h3 className="oe-section-title">
              {t('changeorders.approvals_section', {
                defaultValue: 'Approvals',
              })}
            </h3>
            {approvals.length === 0 &&
              order.status === 'submitted' && (
                <Button
                  variant="secondary"
                  size="sm"
                  disabledReason={approveReason}
                  onClick={() => setShowChainBuilder(true)}
                  disabled={startChainMut.isPending}
                >
                  {t('changeorders.start_approval_chain', {
                    defaultValue: 'Start approval chain',
                  })}
                </Button>
              )}
          </div>
          <InfoHint
            className="mb-3"
            text={
              approvals.length === 0
                ? t('changeorders.approval_chain_help_start', {
                    defaultValue:
                      'Optional: route this submitted change order through named approvers in sequence. Starting a chain replaces the single Approve/Reject buttons above - each approver then signs off step by step in the timeline below.',
                  })
                : t('changeorders.approval_chain_help_active', {
                    defaultValue:
                      'This change order is on a step-by-step approval chain. The single Approve/Reject buttons are disabled - the assigned approver records each decision in the timeline below, and a rejection at any step stops the chain.',
                  })
            }
          />
          <ApprovalTimeline
            rows={approvals}
            currentApprovalStep={order.current_approval_step ?? null}
            currentUserId={currentUserId}
            approverNames={approverNames}
            busy={advanceMut.isPending}
            onDecide={(decision, comments) =>
              advanceMut.mutate({ decision, comments })
            }
          />
        </div>
      )}

      {showExternal && order.status === 'draft' && (
        <RecordExternalApprovalDialog
          orderId={order.id}
          projectId={order.project_id}
          boqs={targetBoqs}
          onClose={() => setShowExternal(false)}
        />
      )}

      {showChainBuilder && (
        <ApprovalChainBuilderDialog
          onClose={() => setShowChainBuilder(false)}
          onConfirm={(ids) => startChainMut.mutate(ids)}
          busy={startChainMut.isPending}
        />
      )}

      <div className="mb-4">
        <SubcontractChangesPanel
          ownerType="change_order"
          ownerId={order.id}
          projectId={order.project_id}
          ownerTitle={order.title}
        />
      </div>

      {/* Items */}
      <div className="flex items-center justify-between mb-4">
        <h3 className="oe-section-title">
          {t('changeorders.items', { defaultValue: 'Line Items' })} ({order.items.length})
        </h3>
        {canEdit && (
          <Button variant="secondary" size="sm" disabledReason={editReason} onClick={() => setShowAddItem(true)}>
            <Plus size={14} className="mr-1.5" />
            {t('changeorders.add_item', { defaultValue: 'Add Item' })}
          </Button>
        )}
      </div>

      {itemsLockedText && (
        <p className="mb-3 text-xs text-content-tertiary" role="note" data-testid="co-items-locked">
          {itemsLockedText}
        </p>
      )}

      {order.items.length === 0 ? (
        <Card className="py-12">
          <EmptyState
            icon={<FileDiff size={20} />}
            title={t('changeorders.no_items', { defaultValue: 'No items yet' })}
            description={t('changeorders.no_items_desc', { defaultValue: 'Add line items to define the scope change' })}
            action={
              canEdit && !editReason
                ? { label: t('changeorders.add_item', { defaultValue: 'Add Item' }), onClick: () => setShowAddItem(true) }
                : undefined
            }
          />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="oe-table w-full" aria-label={t('changeorders.items_table_aria', { defaultValue: 'Change order line items' })}>
              <thead>
                <tr>
                  <th>
                    {t('common.description', { defaultValue: 'Description' })}
                  </th>
                  <th>
                    {t('changeorders.type', { defaultValue: 'Type' })}
                  </th>
                  <th className="text-right">
                    {t('changeorders.orig_qty', { defaultValue: 'Orig Qty' })}
                  </th>
                  <th className="text-right">
                    {t('changeorders.new_qty', { defaultValue: 'New Qty' })}
                  </th>
                  <th className="text-right">
                    {t('changeorders.cost_delta', { defaultValue: 'Cost Delta' })}
                  </th>
                  {canEdit && (
                    <th className="w-20" />
                  )}
                </tr>
              </thead>
              <tbody>
                {order.items.map((item) => {
                  const costDelta = Number(item.cost_delta);
                  return (
                  <tr key={item.id} className="last:border-0">
                    <td>
                      {designRecordText(t, item.description)}
                      <AccountChooser
                        compact
                        projectId={order.project_id}
                        kind="change_order_item"
                        targetId={item.id}
                        costLineId={item.cost_line_id}
                        source={item.cost_line_source}
                        reason={overrideReason(item.metadata)}
                        canEdit={canCostItems && !['executed', 'rejected'].includes(order.status)}
                        onSaved={() => queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] })}
                      />
                    </td>
                    <td>
                      <Badge variant={item.change_type === 'added' ? 'success' : item.change_type === 'removed' ? 'error' : 'neutral'} icon={item.change_type === 'added' ? Plus : item.change_type === 'removed' ? Minus : Pencil}>
                        {t(`changeorders.type_${item.change_type}`, { defaultValue: item.change_type })}
                      </Badge>
                    </td>
                    <td className="text-right text-content-secondary tabular-nums">
                      {formatQuantity(item.original_quantity)} {item.unit}
                    </td>
                    <td className="text-right text-content-secondary tabular-nums">
                      {formatQuantity(item.new_quantity)} {item.unit}
                    </td>
                    <td className={`px-4 py-3 text-right font-medium tabular-nums whitespace-nowrap ${costDelta >= 0 ? 'text-semantic-error' : 'text-semantic-success'}`}>
                      {formatSignedCurrency(costDelta, order.currency)}
                    </td>
                    {canEdit && (
                      <td className="text-center whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => setEditingItem(item)}
                          disabled={!!editReason}
                          className="mr-2 text-content-tertiary hover:text-oe-blue transition-colors disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-content-tertiary"
                          title={editReason ?? t('changeorders.edit_item', { defaultValue: 'Edit item' })}
                          aria-label={`${t('changeorders.edit_item', { defaultValue: 'Edit item' })}: ${item.description}`}
                        >
                          <Pencil size={14} />
                        </button>
                        <button
                          onClick={async () => {
                            const ok = await confirm({
                              title: t('changeorders.delete_item_confirm_title', { defaultValue: 'Delete item?' }),
                              message: t('changeorders.delete_item_confirm', { defaultValue: 'Delete this item?' }),
                            });
                            if (ok) deleteItemMut.mutate(item.id);
                          }}
                          disabled={!!editReason}
                          className="text-content-tertiary hover:text-semantic-error transition-colors disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-content-tertiary"
                          title={editReason ?? t('common.delete', { defaultValue: 'Delete' })}
                          aria-label={t('changeorders.delete_item_aria', {
                            defaultValue: 'Delete item: {{desc}}',
                            desc: item.description,
                          })}
                        >
                          <Trash2 size={14} />
                        </button>
                      </td>
                    )}
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {(showAddItem || editingItem) && canEdit && (
        <AddItemDialog
          key={editingItem?.id ?? 'new'}
          orderId={orderId}
          projectId={order.project_id}
          currency={order.currency}
          item={editingItem ?? undefined}
          onClose={() => {
            setShowAddItem(false);
            setEditingItem(null);
          }}
          onCreated={() => {
            queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
            queryClient.invalidateQueries({ queryKey: ['changeorders'] });
          }}
        />
      )}
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}

/* ── Main Page ─────────────────────────────────────────────────────────── */

export function ChangeOrdersPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const { confirm: confirmList, ...confirmListProps } = useConfirm();

  const [searchParams, setSearchParams] = useSearchParams();

  const [showCreate, setShowCreate] = useState(false);
  const [showAIDraft, setShowAIDraft] = useState(false);
  const aiEnabled = useAiEnabled();
  // Deep-link consumer: a Variation Order's "Change order" pill lands here as
  // /changeorders?highlight=<id> so the register opens on that record instead
  // of on a list the user then has to search by hand. Seeded once, on mount -
  // the param is a starting point, not a lock, so "Back" can still reach the
  // list. Back also drops the param so a later remount does not re-open the
  // record the user just closed.
  const highlightedOrderId = searchParams.get('highlight');
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(highlightedOrderId);
  const [statusFilter, setStatusFilter] = useState<string>('');

  const closeDetail = useCallback(() => {
    setSelectedOrderId(null);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('highlight');
        return next;
      },
      { replace: true },
    );
  }, [setSearchParams]);

  // Fetch projects
  const { data: projects = [] } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  const projectId = activeProjectId || projects[0]?.id || '';
  const project = useMemo(() => projects.find((p) => p.id === projectId), [projects, projectId]);

  // Fetch change orders
  const { data: orders = [], isLoading, isError, error, refetch } = useQuery({
    queryKey: ['changeorders', projectId],
    queryFn: () => apiGet<ChangeOrder[]>(`/v1/changeorders/?project_id=${projectId}`),
    select: (d): ChangeOrder[] => normalizeListResponse(d),
    enabled: !!projectId,
  });

  const filteredOrders = useMemo(() => {
    if (!statusFilter) return orders;
    return orders.filter((o) => o.status === statusFilter);
  }, [orders, statusFilter]);

  // Fetch summary
  const { data: summary } = useQuery({
    queryKey: ['changeorders-summary', projectId],
    queryFn: () => apiGet<Summary>(`/v1/changeorders/summary/?project_id=${projectId}`),
    enabled: !!projectId,
  });

  // Module Insights - the toggleable KPI/chart panel for this module. Its
  // charts are built client-side from the change orders already loaded; when
  // the project has none the panel draws nothing rather than inventing rows to
  // fill it. Declared here, above the detail-view early return further down, so
  // the hook order stays stable.
  const insights = useModuleInsights('changeorders');
  const { datasets: insightDatasets, builtins: insightBuiltins } = useMemo(
    () => buildChangeordersInsights(orders, project?.currency || summary?.currency || '', t),
    [orders, project, summary, t],
  );

  const deleteMut = useMutation({
    mutationFn: (id: string) => apiDelete(`/v1/changeorders/${id}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
      addToast({ type: 'success', title: t('changeorders.deleted', { defaultValue: 'Change order deleted' }) });
    },
    onError: (err: Error) => addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: err.message }),
  });

  const handleRefresh = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['changeorders'] });
    queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
  }, [queryClient]);

  const handleExportCSV = useCallback(() => {
    if (!filteredOrders.length) return;
    try {
      // Quote any field that may contain a comma / quote so a translated
      // reason label (some locales use commas) can't shift columns.
      const csvCell = (v: string) => `"${String(v).replace(/"/g, '""')}"`;
      const reasonLabels = getReasonLabels(t);
      const headers = [
        t('changeorders.code', { defaultValue: 'Code' }),
        t('common.title', { defaultValue: 'Title' }),
        t('common.status', { defaultValue: 'Status' }),
        t('changeorders.reason', { defaultValue: 'Reason' }),
        t('changeorders.cost_impact', { defaultValue: 'Cost Impact' }),
        t('changeorders.schedule_days', { defaultValue: 'Schedule Days' }),
        t('changeorders.items', { defaultValue: 'Line Items' }),
        t('common.created', { defaultValue: 'Created' }),
      ];
      const rows = filteredOrders.map((o) =>
        [
          csvCell(o.code),
          csvCell(o.title),
          csvCell(translateStatus(o.status, t)),
          csvCell(reasonLabels[o.reason_category] || o.reason_category),
          // cost_impact is a decimal STRING — coerce before toFixed or it
          // throws "toFixed is not a function" and aborts the whole export.
          Number(o.cost_impact).toFixed(2),
          String(o.schedule_impact_days),
          String(o.item_count),
          o.created_at?.slice(0, 10) || '',
        ].join(','),
      );
      const csv = [headers.map(csvCell).join(','), ...rows].join('\n');
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `change_orders_${project?.name || 'export'}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('changeorders.export_failed', { defaultValue: 'Export failed' }),
        message: err instanceof Error ? err.message : String(err),
      });
    }
  }, [filteredOrders, project, t, addToast]);

  // The register as a document. It is exported whole (the route takes no
  // filter); the CSV kept under it is the other thing, the rows on screen.
  const exportTargets = useMemo(
    () => [
      {
        id: 'register',
        download: (format: 'pdf' | 'xlsx', locale: string) =>
          downloadChangeOrderRegister(projectId, format, locale),
      },
    ],
    [projectId],
  );
  const exportExtras = useMemo<DocumentExportItem[]>(
    () => [
      {
        id: 'csv-view',
        label: t('changeorders.export_csv_view', { defaultValue: 'CSV of the rows shown' }),
        kind: 'other',
        disabled: filteredOrders.length === 0,
        run: () => handleExportCSV(),
      },
    ],
    [filteredOrders.length, handleExportCSV, t],
  );

  // Detail view
  if (selectedOrderId) {
    return (
      <div className="w-full">
        <DetailView orderId={selectedOrderId} onBack={closeDetail} />
        <DocumentChatPanel document={{ kind: 'change_order', id: selectedOrderId }} floating defaultOpen={false} />
      </div>
    );
  }

  // Empty when the project carries no currency — the backend resolves the
  // project's currency on create, and formatCurrency renders a symbol-less
  // number rather than mis-labelling amounts as EUR (task #217).
  const currency = project?.currency || summary?.currency || '';

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb items={[
        ...(project ? [{ label: project.name, to: `/projects/${project.id}` }] : []),
        { label: t('nav.change_orders', { defaultValue: 'Change Orders' }) },
      ]} />

      {/* Header — project selection lives in the global top bar; the page
          reads the shared project context and falls back to the first
          project, so no in-page project picker is rendered here. srTitle
          gives the page its single semantic <h1> (sr-only) for a11y. */}
      <PageHeader
        srTitle={t('nav.change_orders', { defaultValue: 'Change Orders' })}
        subtitle={t('changeorders.subtitle', { defaultValue: 'Track scope changes with cost and schedule impact' })}
        actions={
          <>
            <InsightsToggleButton open={insights.open} onClick={insights.toggle} />
            <ModuleGuideButton content={changeordersGuide} />
            <RegisterExportButton
              label={t('changeorders.export_register', { defaultValue: 'Export register' })}
              projectId={projectId}
              empty={!isLoading && !isError && orders.length === 0}
              targets={exportTargets}
              extraItems={exportExtras}
              size="md"
              testId="changeorders-export"
            />
            <Button variant="secondary" onClick={() => setShowAIDraft(true)} disabled={!projectId || !aiEnabled} title={aiEnabled ? undefined : t('ai_badge.off_note', { defaultValue: 'AI features are switched off by your administrator.' })}>
              <Sparkles size={16} className="mr-1.5" />
              {t('changeorders.ai_draft', { defaultValue: 'AI Draft' })}
            </Button>
            <VideoHint topic="change-order" className="self-center" />
            <Button variant="primary" onClick={() => setShowCreate(true)} disabled={!projectId}>
              <Plus size={16} className="mr-1.5" />
              {t('changeorders.new', { defaultValue: 'New Change Order' })}
            </Button>
          </>
        }
      />

      <InsightsPanel
        open={insights.open}
        title={t('changeorders.insights.title', { defaultValue: 'Change order insights' })}
        datasets={insightDatasets}
        builtins={insightBuiltins}
        custom={insights.custom}
        onAdd={insights.addCustom}
        onUpdate={insights.updateCustom}
        onRemove={insights.removeCustom}
        onCollapse={() => insights.setOpen(false)}
      />

      <DismissibleInfo
        storageKey="changeorders"
        title={t('changeorders.intro_title', {
          defaultValue: 'Price every scope change before you commit it',
        })}
        more={
          t('changeorders.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('changeorders.intro_more')} />
            : undefined
        }
        links={[
          {
            label: t('nav.finance', { defaultValue: 'Finance' }),
            onClick: () => navigate('/finance'),
          },
          {
            label: t('nav.variations', { defaultValue: 'Variations' }),
            onClick: () => navigate('/variations'),
          },
          {
            // CONN-48: the three change pipelines (MoC, Variations, Change
            // Orders) stay connected. An approved Management-of-Change item is
            // the upstream decision a change order commits; surface it here so
            // the trail is one click away in either direction.
            label: t('moc.title', { defaultValue: 'Management of Change' }),
            onClick: () => navigate('/moc'),
          },
        ]}
      >
        {t('changeorders.intro_body', {
          defaultValue:
            'Capture each scope change with its line items, original versus new quantities and rates, and the system computes the cost delta and schedule impact for you. Route it through Draft, Submitted, Approved and Executed, optionally via a named approval chain, and an approved order is applied to the project budget as a revised commitment.',
        })}
      </DismissibleInfo>

      {/* Summary cards */}
      {summary && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Card className="p-4">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-surface-secondary">
                <FileDiff size={16} className="text-content-tertiary" />
              </div>
              <div>
                <p className="text-2xs text-content-tertiary uppercase tracking-wide">
                  {t('changeorders.total', { defaultValue: 'Total Orders' })}
                </p>
                <p className="text-lg font-semibold text-content-primary">{summary.total_orders}</p>
              </div>
            </div>
          </Card>
          <Card className="p-4">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-surface-secondary">
                <Coins size={16} className="text-content-tertiary" />
              </div>
              <div>
                <p className="text-2xs text-content-tertiary uppercase tracking-wide">
                  {t('changeorders.approved_impact', { defaultValue: 'Approved Impact' })}
                </p>
                {(() => {
                  const totalImpact = Number(summary.total_cost_impact);
                  const unconverted = Object.entries(summary.unconverted_by_currency ?? {});
                  return (
                    <>
                      <p className={`text-lg font-semibold whitespace-nowrap ${totalImpact >= 0 ? 'text-semantic-error' : 'text-semantic-success'}`}>
                        {formatSignedCurrency(totalImpact, summary.currency || currency)}
                      </p>
                      {unconverted.length > 0 && (
                        <p
                          className="mt-0.5 text-2xs text-content-tertiary leading-snug"
                          title={t('changeorders.unconverted_hint', {
                            defaultValue:
                              'Approved in a currency with no exchange rate. Add the rate in Project Settings to include it in the total.',
                          })}
                        >
                          {t('changeorders.plus_unconverted', { defaultValue: 'plus' })}{' '}
                          {fmtList(unconverted
                            .map(([code, amount]) => `${formatCurrency(Number(amount), code)}`))}
                        </p>
                      )}
                    </>
                  );
                })()}
              </div>
            </div>
          </Card>
          <Card className="p-4">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-surface-secondary">
                <Clock size={16} className="text-content-tertiary" />
              </div>
              <div>
                <p className="text-2xs text-content-tertiary uppercase tracking-wide">
                  {t('changeorders.schedule_total', { defaultValue: 'Schedule Days' })}
                </p>
                <p className="text-lg font-semibold text-content-primary">
                  {summary.total_schedule_impact_days} {t('common.days', { defaultValue: 'days' })}
                </p>
              </div>
            </div>
          </Card>
          <Card className="p-4">
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-surface-secondary">
                <AlertTriangle size={16} className="text-content-tertiary" />
              </div>
              <div>
                <p className="text-2xs text-content-tertiary uppercase tracking-wide">
                  {t('changeorders.pending', { defaultValue: 'Pending' })}
                </p>
                <p className="text-lg font-semibold text-content-primary">
                  {summary.submitted_count + summary.draft_count}
                </p>
              </div>
            </div>
          </Card>
        </div>
      )}

      {/* Status filter */}
      <div className="flex items-center gap-2">
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="oe-select w-48"
          aria-label={t('changeorders.filter_status', { defaultValue: 'Filter by status' })}
        >
          <option value="">{t('changeorders.all_statuses', { defaultValue: 'All Statuses' })}</option>
          <option value="draft">{translateStatus('draft', t)}</option>
          <option value="submitted">{translateStatus('submitted', t)}</option>
          <option value="approved">{translateStatus('approved', t)}</option>
          <option value="rejected">{translateStatus('rejected', t)}</option>
        </select>
        <span className="whitespace-nowrap text-xs text-content-tertiary">
          {filteredOrders.length} {t('changeorders.of_total', { defaultValue: 'of' })} {orders.length}
        </span>
      </div>

      {/* Orders table */}
      <div>
        {!projectId ? (
          <RequiresProject
            emptyHint={t('changeorders.no_project_desc', { defaultValue: 'Open a project first to view and manage change orders.' })}
          >{null}</RequiresProject>
        ) : isLoading ? (
          <SkeletonTable rows={6} columns={5} />
        ) : isError ? (
          <Card className="py-12">
            <RecoveryCard error={error} onRetry={() => refetch()} />
          </Card>
        ) : orders.length === 0 ? (
          <Card>
            <EmptyState
              icon={<FileDiff size={20} />}
              title={t('changeorders.empty', { defaultValue: 'No change orders' })}
              description={t('changeorders.empty_desc', {
                defaultValue: 'Create a change order to track scope changes with cost and schedule impact',
              })}
              action={{
                label: t('changeorders.new', { defaultValue: 'New Change Order' }),
                onClick: () => setShowCreate(true),
              }}
            />
          </Card>
        ) : (
          <Card className="overflow-hidden">
            <div className="overflow-x-auto">
              <table className="oe-table w-full" aria-label={t('changeorders.table_aria', { defaultValue: 'Change orders list' })}>
                <thead>
                  <tr>
                    <th>
                      {t('changeorders.code', { defaultValue: 'Code' })}
                    </th>
                    <th>
                      {t('common.title')}
                    </th>
                    <th>
                      {t('common.status')}
                    </th>
                    <th>
                      {t('changeorders.reason', { defaultValue: 'Reason' })}
                    </th>
                    <th className="text-right">
                      {t('changeorders.cost_impact', { defaultValue: 'Cost Impact' })}
                    </th>
                    <th className="text-right">
                      {t('changeorders.schedule', { defaultValue: 'Schedule' })}
                    </th>
                    <th>
                      {t('common.date', { defaultValue: 'Date' })}
                    </th>
                    <th className="w-16" />
                  </tr>
                </thead>
                <tbody>
                  {filteredOrders.map((order) => {
                    const impact = Number(order.cost_impact);
                    return (
                    <tr
                      key={order.id}
                      className="last:border-0 cursor-pointer"
                      onClick={() => setSelectedOrderId(order.id)}
                    >
                      <td className="font-mono text-content-secondary whitespace-nowrap">{order.code}</td>
                      {/* The title is the one free-text column here. It was
                          capped at a flat 200px, so it cut at the same ~40
                          characters whether the window was 1120px or 1720px
                          wide. w-full + max-w-0 hands it whatever the seven
                          fixed columns do not use, and truncates only past
                          that. */}
                      <td className="font-medium w-full max-w-0 truncate" title={designRecordName(t, order.title)}>
                        {designRecordName(t, order.title)}
                      </td>
                      <td>
                        <Badge variant={STATUS_COLORS[order.status] || 'neutral'} icon={STATUS_ICON[order.status]}>{translateStatus(order.status, t)}</Badge>
                        {order.external_approval && (
                          <span className="mt-0.5 block text-2xs text-content-tertiary">
                            {t('changeorders.external_badge', { defaultValue: 'Approved outside' })}
                          </span>
                        )}
                      </td>
                      <td className="text-content-secondary">
                        {t(`changeorders.reason_${order.reason_category}`, {
                          defaultValue: getReasonLabels(t)[order.reason_category] || order.reason_category,
                        })}
                      </td>
                      <td className={`px-4 py-3 text-right font-medium tabular-nums whitespace-nowrap ${impact >= 0 ? 'text-semantic-error' : 'text-semantic-success'}`}>
                        {formatSignedCurrency(impact, order.currency)}
                      </td>
                      <td className="text-right text-content-secondary tabular-nums">
                        {order.schedule_impact_days > 0
                          ? `+${order.schedule_impact_days}d`
                          : order.schedule_impact_days === 0
                            ? '-'
                            : `${order.schedule_impact_days}d`}
                      </td>
                      <td className="text-content-tertiary whitespace-nowrap">{formatDate(order.created_at)}</td>
                      <td>
                        <div className="flex items-center gap-1">
                          {order.status === 'draft' && (
                            <button
                              onClick={async (e) => {
                                e.stopPropagation();
                                const ok = await confirmList({
                                  title: t('changeorders.delete_confirm_title', { defaultValue: 'Delete change order?' }),
                                  message: t('changeorders.delete_confirm', {
                                    defaultValue: 'Delete change order {{code}}? This cannot be undone.',
                                    code: order.code,
                                  }),
                                });
                                if (ok) deleteMut.mutate(order.id);
                              }}
                              className="text-content-tertiary hover:text-semantic-error transition-colors p-1"
                              title={t('common.delete', { defaultValue: 'Delete' })}
                              aria-label={t('changeorders.delete_order_aria', {
                                defaultValue: 'Delete change order {{code}}',
                                code: order.code,
                              })}
                            >
                              <Trash2 size={14} />
                            </button>
                          )}
                          <ChevronRight size={14} className="text-content-tertiary" />
                        </div>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        )}
      </div>

      {showCreate && projectId && (
        <CreateDialog
          projectId={projectId}
          currency={currency}
          onClose={() => setShowCreate(false)}
          onCreated={handleRefresh}
        />
      )}
      {showAIDraft && projectId && (
        <AIDraftModal
          projectId={projectId}
          currency={currency}
          onClose={() => setShowAIDraft(false)}
          onCreated={(orderId) => {
            setShowAIDraft(false);
            handleRefresh();
            setSelectedOrderId(orderId);
          }}
        />
      )}
      <ConfirmDialog {...confirmListProps} />
    </div>
  );
}

export default ChangeOrdersPage;
