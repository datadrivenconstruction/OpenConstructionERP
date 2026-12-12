// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Product specs: price what you need now, pick the product later.
 *
 * List with status pills and the cost-exposure band, a detail card with tabs
 * (requirements, candidate comparison matrix, positions, history) and the
 * human approval dialog. Nothing here approves on its own.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Boxes, Plus } from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  DateDisplay,
  DismissibleInfo,
  EmptyState,
  ErrorState,
  KpiBand,
  MoneyDisplay,
  SkeletonText,
  TabBar,
  WideModal,
  WideModalField,
  WideModalSection,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import { getErrorMessage } from '@/shared/lib/api';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import { ApproveDialog } from './ApproveDialog';
import { ClientApprovalBanner, DerivedRulesEditor, DerivedRulesPanel, EvidencePanel } from './SpecExtras';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import { productSpecsApi, type Candidate, type Constraint, type ProductSpec, type RequiredParam } from './api';
import { checkFor, formatActual, formatRequired, isUnconfirmed, needsFxRate, RESULT_VARIANT, rateDeltaPct, STATUS_VARIANT } from './logic';
import { fmtList } from '@/shared/lib/formatters';

type DetailTab = 'requirements' | 'candidates' | 'positions' | 'history';
const APPROVER_ROLES = new Set(['admin', 'manager']);
const CONSTRAINTS: Constraint[] = ['min', 'max', 'equals', 'in', 'between', 'exists'];

function StatusPill({ status }: { status: ProductSpec['status'] }) {
  const { t } = useTranslation();
  return (
    <span title={isUnconfirmed(status) ? t('product_specs.status.unconfirmed_hint', { defaultValue: 'Not confirmed: priced at the benchmark rate' }) : undefined}>
      <Badge variant={STATUS_VARIANT[status]} dot>
        {t(`product_specs.status.${status}`, { defaultValue: status })}
      </Badge>
    </span>
  );
}

export function ProductSpecsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { specId } = useParams<{ specId?: string }>();
  const projectId = useProjectContextStore((s) => s.activeProjectId) ?? '';
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState('');

  const specsQ = useQuery({
    queryKey: ['product-specs', projectId],
    queryFn: () => productSpecsApi.list(projectId),
    enabled: !!projectId,
  });
  const exposureQ = useQuery({
    queryKey: ['product-specs', 'exposure', projectId],
    queryFn: () => productSpecsApi.exposure(projectId),
    enabled: !!projectId,
  });

  const specs = specsQ.data ?? [];
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return q ? specs.filter((s) => `${s.code} ${s.name}`.toLowerCase().includes(q)) : specs;
  }, [specs, search]);
  const selected = specs.find((s) => s.id === specId) ?? null;
  const buckets = exposureQ.data?.by_currency ?? [];
  const counts = exposureQ.data?.status_counts;

  return (
    <div className="space-y-4">
      <Breadcrumb items={[{ label: t('product_specs.title', { defaultValue: 'Product specs' }), to: '/product-specs' }, ...(selected ? [{ label: selected.code }] : [])]} />
      <PageHeader
        srTitle={t('product_specs.title', { defaultValue: 'Product specs' })}
        subtitle={t('product_specs.subtitle', { defaultValue: 'Price on a neutral spec, approve a product later.' })}
        actions={
          <Button variant="primary" size="sm" disabled={!projectId} onClick={() => setCreating(true)}>
            <Plus size={14} className="me-1" />
            {t('product_specs.new', { defaultValue: 'New spec' })}
          </Button>
        }
      />
      <DismissibleInfo storageKey="product_specs" title={t('product_specs.intro_title', { defaultValue: 'How product specs work' })}>
        {t('product_specs.intro_body', { defaultValue: 'Describe what a product must achieve and price it at a benchmark rate. Compare equivalent catalogue products parameter by parameter, then a manager approves one. The model stays neutral; supplier changes are kept in the history.' })}
      </DismissibleInfo>

      {!projectId ? (
        <RequiresProject>{null}</RequiresProject>
      ) : specsQ.isLoading ? (
        <Card className="p-4"><SkeletonText lines={6} /></Card>
      ) : specsQ.isError ? (
        <ErrorState title={t('product_specs.load_error', { defaultValue: 'Product specs could not be loaded' })} hint={getErrorMessage(specsQ.error)} onRetry={() => specsQ.refetch()} />
      ) : (
        <>
          {(buckets.length ? buckets : [null]).map((b, i) => (
            <KpiBand
              key={b?.currency ?? i}
              columns={4}
              items={[
                { key: 'unconfirmed', label: t('product_specs.kpi.unconfirmed', { defaultValue: 'Unconfirmed' }), value: (counts?.placeholder ?? 0) + (counts?.candidates ?? 0), sub: b && b.unpriced_count ? t('product_specs.kpi.unpriced', { defaultValue: '{{count}} without benchmark', count: b.unpriced_count }) : undefined, tone: 'warning' },
                { key: 'bench', label: t('product_specs.kpi.at_benchmark', { defaultValue: 'At benchmark' }), value: <MoneyDisplay amount={b?.unconfirmed_at_benchmark ?? 0} currency={b?.currency} />, sub: b && Number(b.allowance_held ?? 0) !== 0 ? t('product_specs.kpi.allowance', { defaultValue: 'Allowance {{held}}, drawn {{drawn}}', held: b.allowance_held, drawn: b.allowance_drawn ?? '0' }) : undefined },
                { key: 'approved', label: t('product_specs.kpi.approved', { defaultValue: 'Approved cost' }), value: <MoneyDisplay amount={b?.approved_cost ?? 0} currency={b?.currency} />, sub: t('product_specs.kpi.approved_count', { defaultValue: '{{count}} approved or ordered', count: (counts?.approved ?? 0) + (counts?.procured ?? 0) }) },
                { key: 'variance', label: t('product_specs.kpi.variance', { defaultValue: 'Variance to benchmark' }), value: <MoneyDisplay amount={b?.variance ?? 0} currency={b?.currency} />, sub: b && Number(b.swap_variance) !== 0 ? t('product_specs.kpi.swap_variance', { defaultValue: 'Supplier changes: {{amount}}', amount: b.swap_variance }) : undefined },
              ]}
            />
          ))}

          {selected ? (
            <SpecDetail spec={selected} onBack={() => navigate('/product-specs')} />
          ) : specs.length === 0 ? (
            <EmptyState
              icon={<Boxes size={28} />}
              title={t('product_specs.empty.title', { defaultValue: 'No product specs yet.' })}
              description={t('product_specs.empty.body', { defaultValue: 'Create one for a product you have not chosen yet, or open the demo project to see one through every status.' })}
              action={<Button variant="primary" size="sm" onClick={() => setCreating(true)}>{t('product_specs.new', { defaultValue: 'New spec' })}</Button>}
            />
          ) : (
            <Card className="overflow-x-auto p-0">
              <div className="border-b border-border p-3">
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={t('product_specs.search', { defaultValue: 'Search code or name' })}
                  aria-label={t('product_specs.search', { defaultValue: 'Search code or name' })}
                  className="w-full max-w-xs rounded-md border border-border bg-surface-primary px-2 py-1 text-sm"
                />
              </div>
              <table className="w-full text-sm">
                <thead className="text-start text-xs text-content-tertiary">
                  <tr>
                    <th scope="col" className="px-3 py-2 text-start">{t('product_specs.col.code', { defaultValue: 'Code' })}</th>
                    <th scope="col" className="px-3 py-2 text-start">{t('product_specs.col.name', { defaultValue: 'Name' })}</th>
                    <th scope="col" className="px-3 py-2 text-start">{t('product_specs.col.status', { defaultValue: 'Status' })}</th>
                    <th scope="col" className="px-3 py-2 text-end">{t('product_specs.col.positions', { defaultValue: 'Positions' })}</th>
                    <th scope="col" className="px-3 py-2 text-end">{t('product_specs.col.benchmark', { defaultValue: 'Benchmark' })}</th>
                    <th scope="col" className="px-3 py-2 text-end">{t('product_specs.col.approved', { defaultValue: 'Approved' })}</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((s) => (
                    <tr
                      key={s.id}
                      tabIndex={0}
                      className="cursor-pointer border-t border-border hover:bg-surface-secondary focus:bg-surface-secondary"
                      onClick={() => navigate(`/product-specs/${s.id}`)}
                      onKeyDown={(e) => { if (e.key === 'Enter') navigate(`/product-specs/${s.id}`); }}
                    >
                      <td className="px-3 py-2 font-medium">{s.code}</td>
                      <td className="px-3 py-2">{s.name}</td>
                      <td className="px-3 py-2"><StatusPill status={s.status} /></td>
                      <td className="px-3 py-2 text-end tabular-nums">{s.position_ids.length}</td>
                      <td className="px-3 py-2 text-end"><MoneyDisplay amount={s.benchmark_unit_rate} currency={s.currency} /> <span className="text-content-tertiary">/{s.unit}</span></td>
                      <td className="px-3 py-2 text-end">{s.approved_unit_rate ? <MoneyDisplay amount={s.approved_unit_rate} currency={s.currency} /> : '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
        </>
      )}
      {creating && <CreateSpecDialog projectId={projectId} onClose={() => setCreating(false)} />}
    </div>
  );
}

function useInvalidate(projectId: string) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ['product-specs', projectId] });
    void qc.invalidateQueries({ queryKey: ['product-specs', 'exposure', projectId] });
    void qc.invalidateQueries({ queryKey: ['product-specs', 'events'] });
  };
}

function SpecDetail({ spec, onBack }: { spec: ProductSpec; onBack: () => void }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<DetailTab>('candidates');
  const [approving, setApproving] = useState<Candidate | null>(null);
  const [approveError, setApproveError] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState<Candidate | null>(null);
  const [picking, setPicking] = useState(false);
  const role = useAuthStore((s) => s.userRole);
  const canApprove = APPROVER_ROLES.has(role ?? '');
  const addToast = useToastStore((s) => s.addToast);
  const invalidate = useInvalidate(spec.project_id);
  const dq = useDisplayQuantity();
  const benchShown = spec.benchmark_unit_rate != null ? String(dq.convertRate(Number(spec.benchmark_unit_rate), spec.unit)) : null;

  const approveM = useMutation({
    mutationFn: (v: { candidate: Candidate; override: string; change: string; fx: string | null }) =>
      productSpecsApi.approve(spec.id, { candidate_id: v.candidate.id, override_reason: v.override || null, change_reason: v.change || null, fx_rate: v.fx }),
    onSuccess: () => {
      setApproving(null);
      invalidate();
      addToast({ type: 'success', title: t('product_specs.approved_toast', { defaultValue: 'Product approved' }) });
    },
    onError: (e) => setApproveError(getErrorMessage(e)),
  });
  const procureM = useMutation({
    mutationFn: () => productSpecsApi.procure(spec.id),
    onSuccess: invalidate,
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });

  const tabs = [
    { id: 'requirements' as const, label: t('product_specs.tab.requirements', { defaultValue: 'Requirements' }) },
    { id: 'candidates' as const, label: t('product_specs.tab.candidates', { defaultValue: 'Candidates' }), badge: spec.candidates.length || undefined },
    { id: 'positions' as const, label: t('product_specs.tab.positions', { defaultValue: 'Positions & elements' }) },
    { id: 'history' as const, label: t('product_specs.tab.history', { defaultValue: 'History' }) },
  ];

  return (
    <Card className="space-y-4 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <button type="button" className="text-xs text-content-tertiary hover:underline" onClick={onBack}>
            {t('product_specs.back', { defaultValue: 'All specs' })}
          </button>
          <h2 className="text-lg font-semibold">{spec.code} <span className="font-normal">{spec.name}</span></h2>
          <div className="mt-1 flex flex-wrap items-center gap-3 text-sm text-content-secondary">
            <StatusPill status={spec.status} />
            <span>{t(`product_specs.type.${spec.spec_type}`, { defaultValue: spec.spec_type })}</span>
            <span>{t('product_specs.benchmark', { defaultValue: 'Benchmark' })}: <MoneyDisplay amount={benchShown} currency={spec.currency} />/{dq.unitFor(spec.unit)}</span>
            {spec.rate_source && <span className="text-content-tertiary">{spec.rate_source}</span>}
            {spec.submittal_id && (
              <Link to="/submittals" className="text-xs text-oe-blue hover:underline">
                {t('product_specs.submittal.linked', { defaultValue: 'Submittal linked' })}
              </Link>
            )}
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" onClick={() => setPicking(true)}>{t('product_specs.add_candidate', { defaultValue: 'Add candidate' })}</Button>
          {spec.status === 'approved' && (
            <Button variant="primary" size="sm" disabled={!canApprove || procureM.isPending} title={canApprove ? undefined : t('product_specs.needs_manager', { defaultValue: 'Needs manager role' })} onClick={() => procureM.mutate()}>
              {t('product_specs.mark_ordered', { defaultValue: 'Mark ordered' })}
            </Button>
          )}
        </div>
      </div>
      <ClientApprovalBanner spec={spec} canApprove={canApprove} />
      <TabBar tabs={tabs} activeId={tab} onChange={setTab} ariaLabel={t('product_specs.tabs_label', { defaultValue: 'Spec sections' })} />
      {tab === 'requirements' && <RequirementsTab spec={spec} />}
      {tab === 'candidates' && (
        <>
          <CandidatesMatrix
            spec={spec}
            canApprove={canApprove}
            onApprove={(c) => { setApproveError(null); setApproving(c); }}
            onReject={setRejecting}
          />
          <EvidencePanel spec={spec} />
        </>
      )}
      {tab === 'positions' && (
        <>
          <PositionsTab spec={spec} />
          <DerivedRulesPanel spec={spec} />
          <DerivedRulesEditor spec={spec} />
        </>
      )}
      {tab === 'history' && <HistoryTab spec={spec} />}
      {approving && (
        <ApproveDialog
          spec={spec}
          candidate={approving}
          busy={approveM.isPending}
          error={approveError}
          onClose={() => setApproving(null)}
          onSubmit={(override, change, fx) => approveM.mutate({ candidate: approving, override, change, fx })}
        />
      )}
      {rejecting && <RejectDialog spec={spec} candidate={rejecting} onClose={() => setRejecting(null)} />}
      {picking && <CatalogPicker spec={spec} onClose={() => setPicking(false)} />}
    </Card>
  );
}

function RequirementsTab({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const dq = useDisplayQuantity();
  // Numeric scalars follow the user's measurement system; storage stays as entered.
  const shown = (p: RequiredParam) => {
    const n = typeof p.value === 'number' || (typeof p.value === 'string' && p.value.trim() !== '') ? Number(p.value) : NaN;
    if (!p.unit || !Number.isFinite(n) || dq.system !== 'imperial') return { value: formatRequired(p), unit: p.unit };
    const d = dq.convert(n, p.unit);
    return { value: String(Math.round(d.value * 1000) / 1000), unit: d.unit };
  };
  if (spec.required_params.length === 0) {
    return <p className="text-sm text-content-secondary">{t('product_specs.req.empty', { defaultValue: 'Add the parameters a product must meet, e.g. thickness min 12.5 mm.' })}</p>;
  }
  return (
    <table className="w-full text-sm">
      <thead className="text-xs text-content-tertiary">
        <tr>
          <th scope="col" className="py-1 text-start">{t('product_specs.req.parameter', { defaultValue: 'Parameter' })}</th>
          <th scope="col" className="py-1 text-start">{t('product_specs.req.rule', { defaultValue: 'Rule' })}</th>
          <th scope="col" className="py-1 text-start">{t('product_specs.req.value', { defaultValue: 'Value' })}</th>
          <th scope="col" className="py-1 text-start">{t('product_specs.req.unit', { defaultValue: 'Unit' })}</th>
          <th scope="col" className="py-1 text-start">{t('product_specs.req.evidence', { defaultValue: 'Evidence' })}</th>
        </tr>
      </thead>
      <tbody>
        {spec.required_params.map((p) => (
          <tr key={p.name} className="border-t border-border">
            <td className="py-1">{p.name}{p.mandatory === false && <span className="ms-1 text-content-tertiary">({t('product_specs.req.optional', { defaultValue: 'optional' })})</span>}</td>
            <td className="py-1">{t(`product_specs.constraint.${p.constraint}`, { defaultValue: p.constraint })}</td>
            <td className="py-1 tabular-nums" dir="ltr">{shown(p).value}</td>
            <td className="py-1">{shown(p).unit}</td>
            <td className="py-1">{p.evidence_type || '-'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function CandidatesMatrix({ spec, canApprove, onApprove, onReject }: { spec: ProductSpec; canApprove: boolean; onApprove: (c: Candidate) => void; onReject: (c: Candidate) => void }) {
  const { t } = useTranslation();
  if (spec.candidates.length === 0) {
    return <p className="text-sm text-content-secondary">{t('product_specs.cand.empty', { defaultValue: 'No candidates yet. Add equivalent products from the supplier catalogue to compare them.' })}</p>;
  }
  const resultLabel = (r: string) => t(`product_specs.result.${r}`, { defaultValue: r });
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="text-xs text-content-tertiary">
          <tr>
            <th scope="col" className="px-2 py-1 text-start">{t('product_specs.req.parameter', { defaultValue: 'Parameter' })}</th>
            <th scope="col" className="px-2 py-1 text-start">{t('product_specs.cand.required', { defaultValue: 'Required' })}</th>
            {spec.candidates.map((c) => (
              <th key={c.id} scope="col" className="px-2 py-1 text-start">
                <div className="font-medium text-content-primary">{c.item_name || c.item_sku}</div>
                <div>{c.item_sku}</div>
                {c.decision !== 'pending' && <Badge variant={c.decision === 'accepted' ? 'success' : 'neutral'} size="sm">{t(`product_specs.decision.${c.decision}`, { defaultValue: c.decision })}</Badge>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spec.required_params.map((p) => (
            <tr key={p.name} className="border-t border-border">
              <th scope="row" className="px-2 py-1 text-start font-normal">{p.name}</th>
              <td className="px-2 py-1">{t(`product_specs.constraint.${p.constraint}`, { defaultValue: p.constraint })} {formatRequired(p)} {p.unit}</td>
              {spec.candidates.map((c) => {
                const row = checkFor(c, p.name);
                const result = row?.result ?? 'unknown';
                return (
                  <td key={c.id} className="px-2 py-1" aria-label={`${p.name}, ${c.item_sku}: ${resultLabel(result)}, ${formatActual(row?.actual)}`}>
                    <span className="tabular-nums">{formatActual(row?.actual) || '-'}</span>{' '}
                    <Badge variant={RESULT_VARIANT[result]} size="sm">{resultLabel(result)}</Badge>
                  </td>
                );
              })}
            </tr>
          ))}
          <tr className="border-t border-border font-medium">
            <th scope="row" className="px-2 py-1 text-start">{t('product_specs.cand.unit_rate', { defaultValue: 'Unit rate' })}</th>
            <td className="px-2 py-1"><MoneyDisplay amount={spec.benchmark_unit_rate} currency={spec.currency} /></td>
            {spec.candidates.map((c) => {
              const d = rateDeltaPct(c.unit_rate, spec.benchmark_unit_rate);
              return (
                <td key={c.id} className="px-2 py-1">
                  <MoneyDisplay amount={c.unit_rate} currency={c.currency || spec.currency} />
                  {d !== null && <span className="ms-1 text-xs text-content-tertiary">({d > 0 ? '+' : ''}{d}%)</span>}
                </td>
              );
            })}
          </tr>
          <tr className="border-t border-border">
            <th scope="row" className="px-2 py-1 text-start font-normal">{t('product_specs.cand.overall', { defaultValue: 'Overall' })}</th>
            <td />
            {spec.candidates.map((c) => {
              const overall = c.compliance?.overall ?? 'unknown';
              const isApproved = spec.approved_candidate_id === c.id;
              return (
                <td key={c.id} className="space-y-1 px-2 py-1">
                  <Badge variant={RESULT_VARIANT[overall]}>{resultLabel(overall)}</Badge>
                  {c.confidence && <div className="text-xs text-content-tertiary">{t('product_specs.cand.suggested', { defaultValue: 'Suggested, confidence {{value}}', value: c.confidence })}</div>}
                  {!isApproved && c.decision !== 'rejected' && (
                    <div className="flex flex-wrap gap-1">
                      <Button size="sm" variant="secondary" disabled={!canApprove} title={canApprove ? undefined : t('product_specs.needs_manager', { defaultValue: 'Needs manager role' })} onClick={() => onApprove(c)}>
                        {t('product_specs.approve.action', { defaultValue: 'Approve...' })}
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => onReject(c)}>{t('product_specs.reject.action', { defaultValue: 'Reject...' })}</Button>
                      {!spec.submittal_id && <SendForApprovalButton spec={spec} candidate={c} />}
                    </div>
                  )}
                  {isApproved && needsFxRate(spec, c) && (
                    <Button size="sm" variant="ghost" disabled={!canApprove} onClick={() => onApprove(c)}>
                      {t('product_specs.approve.change_rate', { defaultValue: 'Change rate...' })}
                    </Button>
                  )}
                  {c.decision === 'rejected' && c.decision_reason && <div className="text-xs text-content-tertiary">{c.decision_reason}</div>}
                </td>
              );
            })}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** Opens a product-data submittal for the candidate, so the review runs in Submittals. */
function SendForApprovalButton({ spec, candidate }: { spec: ProductSpec; candidate: Candidate }) {
  const { t } = useTranslation();
  const invalidate = useInvalidate(spec.project_id);
  const addToast = useToastStore((s) => s.addToast);
  const m = useMutation({
    mutationFn: () => productSpecsApi.sendForApproval(spec.id, candidate.id),
    onSuccess: () => {
      invalidate();
      addToast({ type: 'success', title: t('product_specs.submittal.sent', { defaultValue: 'Submittal created and linked' }) });
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  return (
    <Button size="sm" variant="ghost" disabled={m.isPending} onClick={() => m.mutate()}>
      {t('product_specs.submittal.send', { defaultValue: 'Send for approval' })}
    </Button>
  );
}

function PositionsTab({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const elementsQ = useQuery({
    queryKey: ['product-specs', 'elements', spec.id, spec.position_ids],
    queryFn: async () => Promise.all(spec.position_ids.map((id) => productSpecsApi.positionElements(id))),
    enabled: spec.position_ids.length > 0,
  });
  if (spec.position_ids.length === 0) {
    return <p className="text-sm text-content-secondary">{t('product_specs.pos.empty', { defaultValue: 'No BOQ position is priced on this spec yet.' })}</p>;
  }
  const stable = Array.from(new Set((elementsQ.data ?? []).flatMap((r) => r.stable_ids)));
  return (
    <div className="space-y-2 text-sm">
      <p>{t('product_specs.pos.count', { defaultValue: '{{count}} linked BOQ positions', count: spec.position_ids.length })}</p>
      <p className="text-content-secondary">
        {t('product_specs.pos.elements', { defaultValue: 'Model elements through these positions: {{count}}', count: stable.length })}
        {stable.length > 0 && <span className="ms-1 text-content-tertiary">{fmtList(stable.slice(0, 12))}</span>}
      </p>
    </div>
  );
}

function HistoryTab({ spec }: { spec: ProductSpec }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ['product-specs', 'events', spec.id], queryFn: () => productSpecsApi.events(spec.id) });
  const events = q.data ?? [];
  if (q.isLoading) return <SkeletonText lines={3} />;
  if (events.length === 0) return <p className="text-sm text-content-secondary">{t('product_specs.hist.empty', { defaultValue: 'Nothing approved yet.' })}</p>;
  return (
    <ol className="space-y-2 text-sm">
      {events.map((e) => (
        <li key={e.id} className="border-s-2 border-border ps-3">
          <div className="flex flex-wrap gap-2">
            <DateDisplay value={e.created_at} format="datetime" />
            <span className="font-medium">{t(`product_specs.event.${e.action}`, { defaultValue: e.action })}</span>
            {e.unit_rate && <MoneyDisplay amount={e.unit_rate} currency={spec.currency} />}
            {e.payload?.variance_pct && <span className="text-content-tertiary">{t('product_specs.hist.variance', { defaultValue: 'Variance {{pct}}%', pct: e.payload.variance_pct })}</span>}
          </div>
          {e.reason && <div className="text-content-secondary">{e.reason}</div>}
        </li>
      ))}
    </ol>
  );
}

function RejectDialog({ spec, candidate, onClose }: { spec: ProductSpec; candidate: Candidate; onClose: () => void }) {
  const { t } = useTranslation();
  const [reason, setReason] = useState('');
  const invalidate = useInvalidate(spec.project_id);
  const m = useMutation({ mutationFn: () => productSpecsApi.reject(spec.id, candidate.id, reason.trim()), onSuccess: () => { invalidate(); onClose(); } });
  return (
    <WideModal
      open
      onClose={onClose}
      size="sm"
      busy={m.isPending}
      title={t('product_specs.reject.title', { defaultValue: 'Reject {{item}}', item: candidate.item_name || candidate.item_sku })}
      footer={<Button variant="danger" size="sm" disabled={!reason.trim() || m.isPending} onClick={() => m.mutate()}>{t('product_specs.reject.submit', { defaultValue: 'Reject' })}</Button>}
    >
      <WideModalField label={t('product_specs.reject.reason', { defaultValue: 'Reason' })} required htmlFor="ps-reject">
        <textarea id="ps-reject" rows={3} className="w-full rounded-md border border-border bg-surface-primary p-2 text-sm" value={reason} onChange={(e) => setReason(e.target.value)} />
      </WideModalField>
      <div aria-live="polite" className="text-sm text-semantic-error">{m.isError ? getErrorMessage(m.error) : null}</div>
    </WideModal>
  );
}

function CatalogPicker({ spec, onClose }: { spec: ProductSpec; onClose: () => void }) {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const invalidate = useInvalidate(spec.project_id);
  const hits = useQuery({ queryKey: ['product-specs', 'catalog', q], queryFn: () => productSpecsApi.searchCatalog(q), enabled: q.trim().length >= 2 });
  const add = useMutation({ mutationFn: (itemId: string) => productSpecsApi.addCandidate(spec.id, itemId), onSuccess: () => { invalidate(); onClose(); } });
  return (
    <WideModal open onClose={onClose} size="md" busy={add.isPending} title={t('product_specs.add_candidate', { defaultValue: 'Add candidate' })}>
      <input
        type="search"
        autoFocus
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={t('product_specs.catalog_search', { defaultValue: 'Search the supplier catalogue' })}
        aria-label={t('product_specs.catalog_search', { defaultValue: 'Search the supplier catalogue' })}
        className="mb-3 w-full rounded-md border border-border bg-surface-primary px-2 py-1 text-sm"
      />
      <ul className="max-h-80 space-y-1 overflow-y-auto text-sm">
        {(hits.data?.items ?? []).map((item) => (
          <li key={item.id} className="flex items-center justify-between gap-2 border-b border-border py-1">
            <span>{item.name} <span className="text-content-tertiary">{item.sku}</span></span>
            <Button size="sm" variant="secondary" disabled={add.isPending || spec.candidates.some((c) => c.catalog_item_id === item.id)} onClick={() => add.mutate(item.id)}>
              {t('product_specs.add', { defaultValue: 'Add' })}
            </Button>
          </li>
        ))}
      </ul>
      <div aria-live="polite" className="text-sm text-semantic-error">{add.isError ? getErrorMessage(add.error) : null}</div>
    </WideModal>
  );
}

function CreateSpecDialog({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const invalidate = useInvalidate(projectId);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [unit, setUnit] = useState('m2');
  const [rate, setRate] = useState('');
  const [currency, setCurrency] = useState('');
  const [params, setParams] = useState<RequiredParam[]>([{ name: '', constraint: 'min', value: '', unit: '' }]);
  const m = useMutation({
    mutationFn: () =>
      productSpecsApi.create({
        project_id: projectId,
        code: code.trim(),
        name: name.trim(),
        spec_type: 'performance',
        unit: unit.trim(),
        benchmark_unit_rate: rate.trim() || null,
        currency: currency.trim(),
        required_params: params.filter((p) => p.name.trim()).map((p) => ({ ...p, value: p.constraint === 'in' || p.constraint === 'between' ? String(p.value).split(',').map((v) => v.trim()) : p.value })),
      }),
    onSuccess: (spec) => { invalidate(); onClose(); navigate(`/product-specs/${spec.id}`); },
  });
  const setParam = (i: number, patch: Partial<RequiredParam>) => setParams((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const input = 'w-full rounded-md border border-border bg-surface-primary px-2 py-1 text-sm';
  return (
    <WideModal
      open
      onClose={onClose}
      size="lg"
      busy={m.isPending}
      title={t('product_specs.new', { defaultValue: 'New spec' })}
      footer={<Button variant="primary" size="sm" disabled={!code.trim() || !name.trim() || m.isPending} onClick={() => m.mutate()}>{t('product_specs.create', { defaultValue: 'Create' })}</Button>}
    >
      <WideModalSection columns={3}>
        <WideModalField label={t('product_specs.col.code', { defaultValue: 'Code' })} required htmlFor="ps-code"><input id="ps-code" className={input} value={code} onChange={(e) => setCode(e.target.value)} /></WideModalField>
        <WideModalField label={t('product_specs.col.name', { defaultValue: 'Name' })} required span={2} htmlFor="ps-name"><input id="ps-name" className={input} value={name} onChange={(e) => setName(e.target.value)} /></WideModalField>
        <WideModalField label={t('product_specs.req.unit', { defaultValue: 'Unit' })} htmlFor="ps-unit"><input id="ps-unit" className={input} value={unit} onChange={(e) => setUnit(e.target.value)} /></WideModalField>
        <WideModalField label={t('product_specs.benchmark', { defaultValue: 'Benchmark' })} htmlFor="ps-rate"><input id="ps-rate" inputMode="decimal" className={input} value={rate} onChange={(e) => setRate(e.target.value)} /></WideModalField>
        <WideModalField label={t('product_specs.currency', { defaultValue: 'Currency' })} htmlFor="ps-cur"><input id="ps-cur" className={input} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} /></WideModalField>
      </WideModalSection>
      <WideModalSection title={t('product_specs.tab.requirements', { defaultValue: 'Requirements' })} columns={1}>
        {params.map((p, i) => (
          <div key={i} className="grid grid-cols-4 gap-2">
            <input aria-label={t('product_specs.req.parameter', { defaultValue: 'Parameter' })} placeholder={t('product_specs.req.parameter', { defaultValue: 'Parameter' })} className={input} value={p.name} onChange={(e) => setParam(i, { name: e.target.value })} />
            <select aria-label={t('product_specs.req.rule', { defaultValue: 'Rule' })} className={input} value={p.constraint} onChange={(e) => setParam(i, { constraint: e.target.value as Constraint })}>
              {CONSTRAINTS.map((c) => <option key={c} value={c}>{t(`product_specs.constraint.${c}`, { defaultValue: c })}</option>)}
            </select>
            <input aria-label={t('product_specs.req.value', { defaultValue: 'Value' })} placeholder={t('product_specs.req.value', { defaultValue: 'Value' })} className={input} value={String(p.value ?? '')} onChange={(e) => setParam(i, { value: e.target.value })} />
            <input aria-label={t('product_specs.req.unit', { defaultValue: 'Unit' })} placeholder={t('product_specs.req.unit', { defaultValue: 'Unit' })} className={input} value={p.unit} onChange={(e) => setParam(i, { unit: e.target.value })} />
          </div>
        ))}
        <Button variant="ghost" size="sm" onClick={() => setParams((ps) => [...ps, { name: '', constraint: 'min', value: '', unit: '' }])}>
          <Plus size={14} className="me-1" />{t('product_specs.req.add', { defaultValue: 'Add parameter' })}
        </Button>
      </WideModalSection>
      <div aria-live="polite" className="text-sm text-semantic-error">{m.isError ? getErrorMessage(m.error) : null}</div>
    </WideModal>
  );
}

export default ProductSpecsPage;
