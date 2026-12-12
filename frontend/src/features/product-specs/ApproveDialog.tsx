// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Badge, Button, MoneyDisplay, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import type { Candidate, ProductSpec } from './api';
import { approvalNeeds, canSubmitApproval, isValidFxRate, needsFxRate, RESULT_VARIANT, rateDeltaPct } from './logic';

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
          {t('product_specs.approve.missing_evidence', { defaultValue: 'Missing or expired evidence: {{list}}', list: missing.join(', ') })}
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
