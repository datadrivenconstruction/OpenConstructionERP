// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Solicitations: one record per bid invitation before any project exists. Offers and the
 * owner's award by lot, the pre-bid estimate with its revisions, and the bid bonds with
 * the surety capacity they reserve.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { EmptyState } from '@/shared/ui/EmptyState';
import { PageHeader } from '@/shared/ui/PageHeader';
import { formatCurrency } from '@/shared/lib/money';
import { fmtList } from '@/shared/lib/formatters';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { BondsTab } from './BondsTab';
import { EstimateTab } from './EstimateTab';
import { DECISION, OFFER_STATUS, RESULT, STATUS, label } from './labels';
import { solicitationsApi, type Solicitation } from './api';

type Tab = 'offers' | 'estimate' | 'bonds';

export function SolicitationsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('offers');
  const preferred = usePreferencesStore((s) => s.currency);
  const [draft, setDraft] = useState({ title: '', owner_name: '', currency: preferred });

  const list = useQuery({ queryKey: ['solicitations', 'list'], queryFn: solicitationsApi.list });
  const refresh = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const create = useMutation({
    mutationFn: () => solicitationsApi.create(draft),
    onSuccess: (row) => {
      setDraft({ title: '', owner_name: '', currency: draft.currency });
      setSelected(row.id);
      void refresh();
    },
  });
  const rows = list.data?.items ?? [];
  const current = rows.find((r) => r.id === selected) ?? null;

  return (
    <div className="space-y-5 animate-fade-in" data-testid="solicitations-page">
      <PageHeader srTitle={t('solicitations.title', { defaultValue: 'Solicitations' })} />
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="solicitation-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.title.trim()) create.mutate();
        }}
      >
        <label className="text-sm">
          {t('solicitations.name', { defaultValue: 'Title' })}
          <input className="oe-input block" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('solicitations.owner', { defaultValue: 'Owner' })}
          <input className="oe-input block" value={draft.owner_name} onChange={(e) => setDraft({ ...draft, owner_name: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('solicitations.currency', { defaultValue: 'Currency' })}
          <input className="oe-input block w-24" maxLength={3} value={draft.currency} onChange={(e) => setDraft({ ...draft, currency: e.target.value.toUpperCase() })} />
        </label>
        <Button type="submit">{t('solicitations.new', { defaultValue: 'New solicitation' })}</Button>
      </form>

      {rows.length === 0 ? (
        <EmptyState title={t('solicitations.empty', { defaultValue: 'No solicitations yet' })} />
      ) : (
        <table className="w-full text-sm" data-testid="solicitation-list">
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={r.id === selected ? 'bg-surface-secondary' : ''}>
                <td>
                  <button type="button" className="text-left underline" onClick={() => setSelected(r.id)}>
                    {r.title}
                  </button>
                </td>
                <td>{r.owner_name}</td>
                <td>{label(t, STATUS, r.status)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {current && (
        <section data-testid="solicitation-detail" className="space-y-3">
          <Decisions key={`d-${current.id}`} row={current} onChange={refresh} />
          <div className="flex gap-2" role="tablist">
            {(['offers', 'estimate', 'bonds'] as Tab[]).map((k) => (
              <Button key={k} variant={tab === k ? 'primary' : 'secondary'} onClick={() => setTab(k)}>
                {k === 'offers' && t('solicitations.offers', { defaultValue: 'Offers' })}
                {k === 'estimate' && t('solicitations.estimate', { defaultValue: 'Estimate' })}
                {k === 'bonds' && t('solicitations.bonds', { defaultValue: 'Bid bonds' })}
              </Button>
            ))}
          </div>
          {tab === 'offers' && <OffersTab key={current.id} row={current} />}
          {tab === 'estimate' && <EstimateTab key={current.id} row={current} />}
          {tab === 'bonds' && <BondsTab key={current.id} row={current} />}
        </section>
      )}
    </div>
  );
}

function Decisions({ row, onChange }: { row: Solicitation; onChange: () => void }) {
  const { t } = useTranslation();
  const [reason, setReason] = useState('');
  const result = useMutation({
    mutationFn: (r: string) => solicitationsApi.setOurResult(row.id, r, row.our_result_reason ?? ''),
    onSuccess: onChange,
  });
  const approve = useMutation({ mutationFn: () => solicitationsApi.approveEstimating(row.id), onSuccess: onChange });
  const decide = useMutation({
    mutationFn: (d: 'bid' | 'no_bid') => solicitationsApi.bidDecision(row.id, d, reason),
    onSuccess: onChange,
  });
  return (
    <div className="flex flex-wrap items-end gap-2" data-testid="solicitation-decisions">
      <Button disabled={!!row.estimating_approved_at} onClick={() => approve.mutate()}>
        {t('solicitations.approve_estimating', { defaultValue: 'Approve estimating' })}
      </Button>
      <label className="text-sm">
        {t('solicitations.reason', { defaultValue: 'Reason' })}
        <input className="oe-input block" value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <Button variant="secondary" onClick={() => decide.mutate('bid')}>
        {t('solicitations.bid', { defaultValue: 'Bid' })}
      </Button>
      <Button variant="secondary" disabled={!reason.trim()} onClick={() => decide.mutate('no_bid')}>
        {t('solicitations.no_bid', { defaultValue: 'No bid' })}
      </Button>
      <span className="text-sm">{label(t, DECISION, row.bid_decision)}</span>
      <label className="text-sm">
        {t('solicitations.our_result', { defaultValue: 'Our result' })}
        <select
          className="oe-input block"
          value={row.our_result ?? 'pending'}
          onChange={(e) => result.mutate(e.target.value)}
        >
          {Object.keys(RESULT).map((k) => (
            <option key={k} value={k}>
              {label(t, RESULT, k)}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

function OffersTab({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const offers = useQuery({ queryKey: ['solicitations', 'offers', row.id], queryFn: () => solicitationsApi.offers(row.id) });
  const results = useQuery({ queryKey: ['solicitations', 'results', row.id], queryFn: () => solicitationsApi.results(row.id) });
  const [f, setF] = useState({ proponent_name: '', amount: '', rank: '', is_ours: false });
  const [lot, setLot] = useState({ lot_code: '', awardee_name: '' });
  const done = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const add = useMutation({
    mutationFn: () =>
      solicitationsApi.addOffer(row.id, {
        proponent_name: f.proponent_name,
        amount: f.amount.trim() === '' ? null : f.amount,
        currency: row.currency,
        published_rank: f.rank ? Number(f.rank) : null,
        is_ours: f.is_ours,
      }),
    onSuccess: () => {
      setF({ proponent_name: '', amount: '', rank: '', is_ours: false });
      void done();
    },
  });
  const award = useMutation({
    mutationFn: () => solicitationsApi.setAward(row.id, { ...lot, currency: row.currency }),
    onSuccess: done,
  });
  return (
    <div className="space-y-3" data-testid="offers-tab">
      <table className="w-full text-sm">
        <tbody>
          {(offers.data?.items ?? []).map((o) => (
            <tr key={o.id}>
              <td>
                {o.proponent_name}
                {o.is_ours && <em> ({t('solicitations.ours', { defaultValue: 'Our offer' })})</em>}
              </td>
              <td>{o.amount === null ? t('solicitations.unknown', { defaultValue: 'Unknown' }) : formatCurrency(o.amount, o.currency)}</td>
              <td>{label(t, OFFER_STATUS, o.status)}</td>
              <td>
                {o.published_rank !== null && `${t('rfq_bidding.col_rank', { defaultValue: 'Rank' })} ${o.published_rank}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">
          {t('solicitations.proponent', { defaultValue: 'Proponent' })}
          <input className="oe-input block" value={f.proponent_name} onChange={(e) => setF({ ...f, proponent_name: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('solicitations.amount', { defaultValue: 'Amount' })}
          <input className="oe-input block" inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('rfq_bidding.col_rank', { defaultValue: 'Rank' })}
          <input className="oe-input block w-20" type="number" min={1} step={1} value={f.rank} onChange={(e) => setF({ ...f, rank: e.target.value })} />
        </label>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={f.is_ours} onChange={(e) => setF({ ...f, is_ours: e.target.checked })} />
          {t('solicitations.ours', { defaultValue: 'Our offer' })}
        </label>
        <Button disabled={!f.proponent_name.trim()} onClick={() => add.mutate()}>
          {t('solicitations.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      {results.data && (
        <p className="text-sm" data-testid="offers-lowest">
          {t('solicitations.lowest', { defaultValue: 'Lowest submitted' })}:{' '}
          {fmtList(results.data.lowest_submitted.map((l) => `${l.proponent_name} ${formatCurrency(l.amount, l.currency)}`)) || '-'}
        </p>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">
          {t('solicitations.lot', { defaultValue: 'Lot' })}
          <input className="oe-input block w-24" value={lot.lot_code} onChange={(e) => setLot({ ...lot, lot_code: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('solicitations.awards', { defaultValue: 'Awards by lot' })}
          <input className="oe-input block" value={lot.awardee_name} onChange={(e) => setLot({ ...lot, awardee_name: e.target.value })} />
        </label>
        <Button variant="secondary" disabled={!lot.awardee_name.trim()} onClick={() => award.mutate()}>
          {t('solicitations.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      <ul className="text-sm" data-testid="offers-awards">
        {(results.data?.awards ?? []).map((a) => (
          <li key={a.lot_code}>
            {a.lot_code || '-'}: {a.awardee_name}
          </li>
        ))}
      </ul>
    </div>
  );
}
