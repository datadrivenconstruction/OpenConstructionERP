// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** What a bond was expected to cost next to what the surety charged. The two are entered apart and never mixed. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Button, Card, WideModalField } from '@/shared/ui';
import { isDecimalString, subtractDecimalStrings } from '@/shared/lib/exactDecimal';
import { fmtList } from '@/shared/lib/formatters';
import {
  fetchPremiumSources,
  normaliseDecimal,
  premiumFromEstimate,
  updateGuarantee,
  useGuaranteeMutation,
  type Guarantee,
  type GuaranteeUpdate,
} from './api';
import { sourceLabel } from './labels';
import { Money, inputCls, selectCls } from './ui';

export function GuaranteePremiumCard({ guarantee: g, onError }: { guarantee: Guarantee; onError: (err: unknown) => void }) {
  const { t } = useTranslation();
  const was = { estimated: g.premium_estimated ?? '', actual: g.premium_actual ?? '' };
  const [form, setForm] = useState(was);
  const [markupId, setMarkupId] = useState('');
  const save = useGuaranteeMutation((body: GuaranteeUpdate) => updateGuarantee(g.project_id, g.id, body));
  const take = useGuaranteeMutation((id: string) => premiumFromEstimate(g.project_id, g.id, id));
  // Only a bond we give costs us a premium, and a figure already there is never replaced from a bill.
  const canTake = g.direction === 'given' && !g.premium_estimated;
  const sources = useQuery({
    queryKey: ['guarantees', 'premium-sources', g.project_id],
    queryFn: () => fetchPremiumSources(g.project_id),
    enabled: canTake,
  });
  const free = canTake ? (sources.data ?? []).filter((s) => !s.used_by && s.currency === g.currency) : [];
  const asPayload = (v: string) => (v.trim() === '' ? null : normaliseDecimal(v));
  const bad = [form.estimated, form.actual].some((v) => v.trim() !== '' && !/^\d+(\.\d+)?$/.test(normaliseDecimal(v)));
  const changes: GuaranteeUpdate = {
    ...(form.estimated !== was.estimated ? { premium_estimated: asPayload(form.estimated) } : {}),
    ...(form.actual !== was.actual ? { premium_actual: asPayload(form.actual) } : {}),
  };
  const known = isDecimalString(g.premium_estimated ?? '') && isDecimalString(g.premium_actual ?? '');
  const difference = known ? subtractDecimalStrings(g.premium_actual!, g.premium_estimated!) : null;
  const origin = g.premium_source;

  return (
    <Card padding="md" data-testid="guarantees-premium">
      <h3 className="oe-card-title">{t('solicitations.premium', { defaultValue: 'Premium' })}</h3>
      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
        <WideModalField label={t('guarantees.premium_estimated', { defaultValue: 'Estimated premium' })}>
          <input className={inputCls} inputMode="decimal" value={form.estimated} onChange={(e) => setForm({ ...form, estimated: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('guarantees.premium_actual', { defaultValue: 'Charged premium' })}>
          <input className={inputCls} inputMode="decimal" value={form.actual} onChange={(e) => setForm({ ...form, actual: e.target.value })} />
        </WideModalField>
        <Button variant="primary" loading={save.isPending} disabled={bad || Object.keys(changes).length === 0} onClick={() => save.mutate(changes, { onError })}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      {(origin || difference !== null) && (
        <p className="mt-2 text-xs text-content-secondary" data-testid="guarantees-premium-facts">
          {origin && (
            <span>
              {t('costs.source', { defaultValue: 'Source' })}: {fmtList([sourceLabel(t, origin.kind), origin.boq ?? '', origin.name ?? ''])}
            </span>
          )}
          {origin && difference !== null && ' · '}
          {difference !== null && (
            <span>
              {t('cost_control.col_variance', { defaultValue: 'Difference' })}: <Money value={difference} currency={g.currency} />
            </span>
          )}
        </p>
      )}
      {free.length > 0 && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <WideModalField label={t('guarantees.premium_from_bill', { defaultValue: 'Take the estimate from a bill' })}>
            <select className={selectCls} value={markupId} onChange={(e) => setMarkupId(e.target.value)}>
              <option value="">-</option>
              {free.map((s) => (
                <option key={s.markup_id} value={s.markup_id}>{`${s.boq_name}: ${s.name} (${s.amount} ${s.currency})`}</option>
              ))}
            </select>
          </WideModalField>
          <Button variant="secondary" loading={take.isPending} disabled={!markupId} onClick={() => take.mutate(markupId, { onError })}>
            {t('common.apply', { defaultValue: 'Apply' })}
          </Button>
        </div>
      )}
    </Card>
  );
}
