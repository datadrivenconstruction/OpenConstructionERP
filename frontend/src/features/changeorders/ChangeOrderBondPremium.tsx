// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * What a change order adds to, or takes off, the bond premium: the reviewed rate card read on the bonded sum
 * before and after the change. Shows nothing for a company that has no bond rate card in this currency.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { apiDelete, apiGet, apiPost, apiPut, getErrorMessage } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { stripCurrencySigns, toDecimalPayloadString } from '@/shared/lib/parseDecimal';
import { useRoleGate } from '@/shared/lib/useRoleGate';

export interface BondPremiumEstimate {
  currency: string;
  original_sum: string;
  change: string;
  revised_sum: string;
  original_premium: string;
  revised_premium: string;
  /** Negative when the change lowers the premium. */
  premium_change: string;
  guarantee_reference: string | null;
  rate_card: { name?: string; issuer?: string; version?: number };
}

export interface BondPremiumView {
  currency: string;
  change: string;
  instruments: { guarantee_id: string; reference: string; guarantee_type: string; amount: string }[];
  cards: { id: string; name: string; issuer: string; version: number }[];
  estimate: BondPremiumEstimate | null;
  estimate_outdated: boolean;
  /** What the surety charged; null while it is not known. */
  actual: string | null;
}

const payload = (raw: string) => toDecimalPayloadString(stripCurrencySigns(raw), '');

function Figures({ e }: { e: BondPremiumEstimate }) {
  const { t } = useTranslation();
  const reduced = e.premium_change.trim().startsWith('-');
  return (
    <table className="oe-table oe-table-compact text-xs" data-testid="co-premium-figures">
      <tbody>
        <tr>
          <td>{t('changeorders.premium_sum_before', { defaultValue: 'Bonded sum before the change' })}</td>
          <td className="text-right"><MoneyDisplay amount={e.original_sum} currency={e.currency} /></td>
          <td className="text-right"><MoneyDisplay amount={e.original_premium} currency={e.currency} /></td>
        </tr>
        <tr>
          <td>{t('changeorders.premium_sum_after', { defaultValue: 'Bonded sum after the change' })}</td>
          <td className="text-right"><MoneyDisplay amount={e.revised_sum} currency={e.currency} /></td>
          <td className="text-right"><MoneyDisplay amount={e.revised_premium} currency={e.currency} /></td>
        </tr>
        <tr className="font-medium">
          <td colSpan={2}>
            {reduced
              ? t('changeorders.premium_reduced', { defaultValue: 'Reduced premium' })
              : t('changeorders.premium_additional', { defaultValue: 'Additional premium' })}
            <span className="ms-1 font-normal text-content-tertiary">
              {fmtList([
                e.guarantee_reference ?? '',
                e.rate_card.issuer ?? '',
                e.rate_card.name ?? '',
                e.rate_card.version ? `v${e.rate_card.version}` : '',
              ])}
            </span>
          </td>
          <td className="text-right" data-testid="co-premium-change"><MoneyDisplay amount={e.premium_change} currency={e.currency} /></td>
        </tr>
      </tbody>
    </table>
  );
}

export function ChangeOrderBondPremium({ orderId }: { orderId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const edit = useRoleGate('editor'); // changeorders.update
  const url = `/v1/changeorders/${orderId}/bond-premium/`;
  const key = ['changeorder', orderId, 'bond-premium'];
  const q = useQuery({ queryKey: key, queryFn: () => apiGet<BondPremiumView>(url) });
  const [cardId, setCardId] = useState('');
  const [guaranteeId, setGuaranteeId] = useState('');
  const [original, setOriginal] = useState('');
  const [actual, setActual] = useState<string | null>(null);
  // Optional on this page: an answer without the premium figures must not take the change order down with it.
  const v = Array.isArray(q.data?.cards) ? q.data : undefined;
  const card = cardId || (v?.cards.length === 1 ? v.cards[0]!.id : '');
  const sum = payload(original);
  const ready = !!card && /^\d+(\.\d+)?$/.test(sum);
  const body = { card_id: card, original_sum: sum, guarantee_id: guaranteeId || null };
  const preview = useMutation({ mutationFn: () => apiPost<BondPremiumEstimate>(`${url}preview/`, body) });
  const stored = (next: BondPremiumView) => {
    qc.setQueryData(key, next);
    preview.reset();
    setActual(null);
  };
  const save = useMutation({ mutationFn: () => apiPut<BondPremiumView>(url, body), onSuccess: stored });
  const clear = useMutation({ mutationFn: () => apiDelete<BondPremiumView>(url), onSuccess: stored });
  const charge = useMutation({
    mutationFn: (amount: string | null) => apiPut<BondPremiumView>(`${url}actual/`, { amount }),
    onSuccess: stored,
  });
  if (!v) return null;
  const recorded = v.estimate !== null || v.actual !== null;
  const canEstimate = v.cards.length > 0 && Number(v.change) !== 0;
  if (!recorded && !canEstimate) return null;
  // Any other input makes the figures on screen those of another question.
  const input = (apply: () => void) => {
    apply();
    preview.reset();
  };
  const shownActual = actual ?? v.actual ?? '';
  const actualPayload = shownActual.trim() === '' ? null : payload(shownActual);
  const failed = [preview, save, clear, charge].find((m) => m.isError);
  return (
    <div className="mb-6 space-y-2" data-testid="co-bond-premium">
      <h3 className="oe-section-title">{t('changeorders.premium_title', { defaultValue: 'Bond premium for this change' })}</h3>
      {v.estimate && (
        <>
          <p className="text-xs text-content-secondary">{t('guarantees.premium_estimated', { defaultValue: 'Estimated premium' })}</p>
          <Figures e={v.estimate} />
          {v.estimate_outdated && (
            <p className="text-xs text-semantic-warning" data-testid="co-premium-outdated">
              {t('changeorders.premium_outdated', {
                defaultValue: 'The change order amount is no longer the one this estimate was made for. Calculate it again.',
              })}
            </p>
          )}
          <Button variant="ghost" size="sm" disabledReason={edit.reason} loading={clear.isPending} onClick={() => clear.mutate()}>
            {t('common.delete', { defaultValue: 'Delete' })}
          </Button>
        </>
      )}
      {canEstimate && (
        <div className="flex flex-wrap items-end gap-2" data-testid="co-premium-form">
          {v.instruments.length > 0 && (
            <label className="text-xs">
              {t('boq.markup_bond', { defaultValue: 'Bond' })}
              <select
                className="oe-input block"
                value={guaranteeId}
                onChange={(e) =>
                  input(() => {
                    setGuaranteeId(e.target.value);
                    const picked = v.instruments.find((i) => i.guarantee_id === e.target.value);
                    if (picked) setOriginal(picked.amount);
                  })
                }
              >
                <option value="">-</option>
                {v.instruments.map((i) => (
                  <option key={i.guarantee_id} value={i.guarantee_id}>{i.reference}</option>
                ))}
              </select>
            </label>
          )}
          <label className="text-xs">
            {t('changeorders.premium_sum_before', { defaultValue: 'Bonded sum before the change' })}
            <input className="oe-input block" inputMode="decimal" value={original} onChange={(e) => input(() => setOriginal(e.target.value))} />
          </label>
          <label className="text-xs">
            {t('boq.rate_cards', { defaultValue: 'Rate cards' })}
            <select className="oe-input block" value={card} onChange={(e) => input(() => setCardId(e.target.value))}>
              <option value="">-</option>
              {v.cards.map((c) => (
                <option key={c.id} value={c.id}>{`${fmtList([c.issuer, c.name])} v${c.version}`}</option>
              ))}
            </select>
          </label>
          <Button variant="secondary" size="sm" disabled={!ready} loading={preview.isPending} onClick={() => preview.mutate()}>
            {t('sustainability.calculate', { defaultValue: 'Calculate' })}
          </Button>
        </div>
      )}
      {preview.data && (
        <>
          <Figures e={preview.data} />
          <Button size="sm" disabledReason={edit.reason} loading={save.isPending} onClick={() => save.mutate()}>
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs">
          {t('guarantees.premium_actual', { defaultValue: 'Charged premium' })}
          <input
            className="oe-input block"
            inputMode="text"
            value={shownActual}
            disabled={!edit.allowed}
            onChange={(e) => setActual(e.target.value)}
          />
        </label>
        <Button
          variant="secondary"
          size="sm"
          disabledReason={edit.reason}
          disabled={actual === null || (actualPayload !== null && !/^-?\d+(\.\d+)?$/.test(actualPayload))}
          loading={charge.isPending}
          onClick={() => charge.mutate(actualPayload)}
        >
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      {failed && <p className="text-xs text-semantic-error" role="alert">{getErrorMessage(failed.error)}</p>}
    </div>
  );
}
