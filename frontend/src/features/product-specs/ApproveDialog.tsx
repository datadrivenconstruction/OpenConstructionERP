// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Badge, Button, MoneyDisplay, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import { productSpecsApi, type Candidate, type ProductSpec } from './api';
import { approvalNeeds, canSubmitApproval, isValidFxRate, moneyFlow, needsFxRate, RESULT_VARIANT, rateDeltaPct } from './logic';
import { fmtFixed, fmtList, fmtNumber } from '@/shared/lib/formatters';

/** Benchmark held -> committed -> variance, FX and client sign-off: the approval's money in one glance. */
function MoneyFlowPanel({ spec, candidate, fxRate }: { spec: ProductSpec; candidate: Candidate; fxRate: string }) {
  const { t } = useTranslation();
  const qtyQ = useQuery({ queryKey: ['product-specs', spec.project_id, 'derived', spec.id], queryFn: () => productSpecsApi.derived(spec.id) });
  const settingsQ = useQuery({ queryKey: ['product-specs', spec.project_id, 'settings'], queryFn: () => productSpecsApi.settings(spec.project_id) });
  const f = moneyFlow(spec, candidate, qtyQ.data?.parent_quantity ?? null, fxRate || null, settingsQ.data?.client_approval_threshold_pct ?? 3);
  const step = (label: string, amount: number | null, extra?: string) => (
    <div className="flex flex-col">
      <span className="text-xs text-content-tertiary">{label}</span>
      <span className="font-medium tabular-nums"><MoneyDisplay amount={amount} currency={spec.currency} /></span>
      {extra && <span className="text-xs text-content-tertiary">{extra}</span>}
    </div>
  );
  const signOff = spec.client_approval === 'approved'
    ? t('product_specs.client.approved', { defaultValue: 'Client approved' })
    : f.clientSignOff
      ? t('product_specs.flow.client_needed', { defaultValue: 'Client sign-off needed before ordering' })
      : t('product_specs.flow.client_not_needed', { defaultValue: 'No client sign-off needed' });
  return (
    <section aria-label={t('product_specs.flow.title', { defaultValue: 'Money flow' })} className="mb-3 rounded-md border border-border p-3 text-sm">
      <h3 className="mb-2 text-xs font-semibold uppercase text-content-tertiary">{t('product_specs.flow.title', { defaultValue: 'Money flow' })}</h3>
      <div className="flex flex-wrap items-center gap-3">
        {step(t('product_specs.flow.held', { defaultValue: 'Held at benchmark' }), f.held)}
        <span aria-hidden="true" className="text-content-tertiary">→</span>
        {step(
          t('product_specs.flow.committed', { defaultValue: 'Committed' }),
          f.committed,
          f.previous != null ? t('product_specs.flow.was', { defaultValue: 'was {{amount}}', amount: fmtNumber(f.previous) }) : undefined,
        )}
        <span aria-hidden="true" className="text-content-tertiary">=</span>
        {step(
          f.variance != null && f.variance > 0
            ? t('product_specs.flow.over', { defaultValue: 'Over the allowance' })
            : t('product_specs.flow.released', { defaultValue: 'Released back' }),
          f.variance != null ? Math.abs(f.variance) : null,
        )}
      </div>
      <p className="mt-2 flex flex-wrap gap-3 text-xs text-content-secondary">
        {needsFxRate(spec, candidate) && (
          <span>
            {f.rate != null
              ? <span dir="ltr" className="tabular-nums">{`${candidate.unit_rate} ${candidate.currency} × ${fxRate} = ${fmtFixed(f.rate, 2)} ${spec.currency}/${spec.unit}`}</span>
              : t('product_specs.flow.fx_pending', { defaultValue: 'Enter the exchange rate to see the commitment' })}
          </span>
        )}
        <Badge variant={f.clientSignOff && spec.client_approval !== 'approved' ? 'warning' : 'neutral'} size="sm">{signOff}</Badge>
      </p>
    </section>
  );
}

interface ApproveDialogProps {
  spec: ProductSpec;
  candidate: Candidate;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (overrideReason: string, changeReason: string, fxRate: string | null) => void;
}

/** Human approval of one candidate; reasons are required exactly where the backend requires them. */
export function ApproveDialog({ spec, candidate, busy, error, onClose, onSubmit }: ApproveDialogProps) {
  const { t } = useTranslation();
  const [overrideReason, setOverrideReason] = useState('');
  const [changeReason, setChangeReason] = useState('');
  const [fxRate, setFxRate] = useState('');
  const needsFx = needsFxRate(spec, candidate);
  const missing = candidate.missing_evidence ?? [];
  const need = approvalNeeds(spec, candidate);
  const overall = candidate.compliance?.overall ?? 'unknown';
  const delta = rateDeltaPct(candidate.unit_rate, spec.benchmark_unit_rate);
  const needsOverride = need === 'override' || need === 'override_and_change';
  const needsChange = need === 'change' || need === 'override_and_change';

  return (
    <WideModal
      open
      onClose={onClose}
      size="md"
      busy={busy}
      title={t('product_specs.approve.title', { defaultValue: 'Approve {{item}} for {{code}}', item: candidate.item_name || candidate.item_sku, code: spec.code })}
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={busy || !canSubmitApproval(need, overrideReason, changeReason) || (needsFx && !isValidFxRate(fxRate))}
            onClick={() => onSubmit(overrideReason.trim(), changeReason.trim(), needsFx ? fxRate.trim().replace(',', '.') : null)}
          >
            {t('product_specs.approve.submit', { defaultValue: 'Approve' })}
          </Button>
        </>
      }
    >
      <MoneyFlowPanel spec={spec} candidate={candidate} fxRate={needsFx ? fxRate.trim().replace(',', '.') : ''} />
      <WideModalSection columns={2}>
        <WideModalField label={t('product_specs.approve.compliance', { defaultValue: 'Compliance' })}>
          <Badge variant={RESULT_VARIANT[overall]}>{t(`product_specs.result.${overall}`, { defaultValue: overall })}</Badge>
        </WideModalField>
        <WideModalField label={t('product_specs.approve.rate_vs_benchmark', { defaultValue: 'Rate vs benchmark' })}>
          <span className="tabular-nums">
            <MoneyDisplay amount={candidate.unit_rate} currency={candidate.currency || spec.currency} />
            {delta !== null && <span className="ms-2 text-content-tertiary">({delta > 0 ? '+' : ''}{delta}%)</span>}
          </span>
        </WideModalField>
      </WideModalSection>
      {missing.length > 0 && (
        <p className="mb-3 text-sm text-semantic-warning">
          {t('product_specs.approve.missing_evidence', { defaultValue: 'Missing or expired evidence: {{list}}', list: fmtList(missing) })}
        </p>
      )}
      {spec.spec_type === 'proprietary' && (
        <p className="mb-3 text-sm text-content-secondary">
          {t('product_specs.approve.client_note', { defaultValue: 'A named product without "or equal" also needs client approval.' })}
        </p>
      )}
      {needsChange && (
        <p className="mb-3 text-sm text-content-secondary">
          {t('product_specs.approve.change_note', { defaultValue: 'BOQ positions and the model stay linked; only the product changes. The previous approval stays in the history.' })}
        </p>
      )}
      <WideModalSection columns={1}>
        {needsFx && (
          <WideModalField
            label={t('product_specs.approve.fx_rate', { defaultValue: 'Exchange rate: {{to}} per 1 {{from}}', from: candidate.currency, to: spec.currency })}
            hint={t('product_specs.approve.fx_hint', { defaultValue: 'The candidate is quoted in another currency. The rate you enter is recorded with the approval.' })}
            required
            htmlFor="ps-fx"
          >
            <input id="ps-fx" inputMode="decimal" className="w-40 rounded-md border border-border bg-surface-primary p-2 text-sm tabular-nums" value={fxRate} onChange={(e) => setFxRate(e.target.value)} />
          </WideModalField>
        )}
        {needsOverride && (
          <WideModalField label={t('product_specs.approve.override_reason', { defaultValue: 'Why approve despite failing or unverified parameters?' })} required htmlFor="ps-override">
            <textarea id="ps-override" className="w-full rounded-md border border-border bg-surface-primary p-2 text-sm" rows={3} value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)} />
          </WideModalField>
        )}
        {needsChange && (
          <WideModalField label={t('product_specs.approve.change_reason', { defaultValue: 'Reason for change' })} required htmlFor="ps-change">
            <textarea id="ps-change" className="w-full rounded-md border border-border bg-surface-primary p-2 text-sm" rows={3} value={changeReason} onChange={(e) => setChangeReason(e.target.value)} />
          </WideModalField>
        )}
      </WideModalSection>
      <div aria-live="polite" className="text-sm text-semantic-error">{error}</div>
    </WideModal>
  );
}
