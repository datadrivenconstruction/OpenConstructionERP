// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Solicitations: one record per bid invitation before any project exists. Offers and the
 * owner's award by lot, the pre-bid estimate with its revisions, and the bid bonds with
 * the surety capacity they reserve.
 */

import { Fragment, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { EmptyState } from '@/shared/ui/EmptyState';
import { PageHeader } from '@/shared/ui/PageHeader';
import { formatCurrency } from '@/shared/lib/money';
import { fmtList } from '@/shared/lib/formatters';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { BondsTab } from './BondsTab';
import { EstimateTab } from './EstimateTab';
import { Documents } from './Documents';
import { OfferPrices } from './OfferPrices';
import { OutcomeRow } from './OutcomeRow';
import { SubmissionTab } from './SubmissionTab';
import { DECISION, OFFER_STATUS, RESULT, RULE, STATUS, decimalOrNull, label, notAnAmount, toInput } from './labels';
import { solicitationsApi, type AwardInput, type Solicitation } from './api';

type Tab = 'offers' | 'estimate' | 'submission' | 'bonds';

const NO_AWARD = { lot_code: '', awardee_name: '', offer_id: '', amount: '' };

/** The owner's result is known: the bid decision is history (the API answers 409). */
const CLOSED = ['awarded', 'lost', 'cancelled'];

export function SolicitationsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('offers');
  const preferred = usePreferencesStore((s) => s.currency);
  const [draft, setDraft] = useState({ title: '', owner_name: '', currency: preferred });

  const list = useQuery({ queryKey: ['solicitations', 'list'], queryFn: solicitationsApi.list });
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['win-loss'] }); // our result is shown there too
    return qc.invalidateQueries({ queryKey: ['solicitations'] });
  };
  const create = useMutation({
    mutationFn: () => solicitationsApi.create(draft),
    onSuccess: (row) => {
      setDraft({ title: '', owner_name: '', currency: draft.currency });
      setSelected(row.id);
      void refresh();
    },
  });
  const edit = useRoleGate('editor'); // solicitations.create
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
          if (draft.title.trim() && !edit.reason && !create.isPending) create.mutate();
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
        <Button type="submit" disabledReason={edit.reason} loading={create.isPending}>{t('solicitations.new', { defaultValue: 'New solicitation' })}</Button>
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
          <OutcomeRow key={`o-${current.id}`} row={current} />
          <Findings row={current} />
          <div className="flex gap-2" role="tablist">
            {(['offers', 'estimate', 'submission', 'bonds'] as Tab[]).map((k) => (
              <Button key={k} variant={tab === k ? 'primary' : 'secondary'} onClick={() => setTab(k)}>
                {k === 'offers' && t('solicitations.offers', { defaultValue: 'Offers' })}
                {k === 'estimate' && t('solicitations.estimate', { defaultValue: 'Estimate' })}
                {k === 'submission' && t('solicitations.submission', { defaultValue: 'Submission' })}
                {k === 'bonds' && t('solicitations.bonds', { defaultValue: 'Bid bonds' })}
              </Button>
            ))}
          </div>
          {tab === 'offers' && <OffersTab key={current.id} row={current} />}
          {tab === 'estimate' && <EstimateTab key={current.id} row={current} />}
          {tab === 'submission' && <SubmissionTab key={current.id} row={current} />}
          {tab === 'bonds' && <BondsTab key={current.id} row={current} />}
        </section>
      )}
    </div>
  );
}

function Findings({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const check = useQuery({ queryKey: ['solicitations', 'validation', row.id], queryFn: () => solicitationsApi.validation(row.id) });
  const findings = check.data?.findings ?? [];
  if (findings.length === 0) return null;
  return (
    <ul className="text-sm text-semantic-warning" data-testid="solicitation-findings">
      {findings.map((f) => (
        <li key={`${f.rule_id}-${f.element_ref ?? ''}`}>
          {RULE[f.rule_id] ? label(t, RULE, f.rule_id) : f.message}
          {f.element_ref && `: ${f.element_ref}`}
        </li>
      ))}
    </ul>
  );
}

function Decisions({ row, onChange }: { row: Solicitation; onChange: () => void }) {
  const { t } = useTranslation();
  const [reason, setReason] = useState('');
  const edit = useRoleGate('editor'); // solicitations.update
  const result = useMutation({
    mutationFn: (r: string) => solicitationsApi.setOurResult(row.id, r, row.our_result_reason ?? ''),
    onSuccess: onChange,
  });
  const approve = useMutation({ mutationFn: () => solicitationsApi.approveEstimating(row.id), onSuccess: onChange });
  const decide = useMutation({
    mutationFn: (d: 'bid' | 'no_bid') => solicitationsApi.bidDecision(row.id, d, reason),
    onSuccess: onChange,
  });
  // Changing a decision that was already made needs a reason: the history shows it.
  const needsReason = row.bid_decision === 'no_bid' && !reason.trim();
  const closed = CLOSED.includes(row.status)
    ? t('api_errors.solicitations.result_recorded', {
        defaultValue: 'The result of this solicitation is already recorded, so the bid decision can no longer be changed.',
      })
    : undefined;
  return (
    <div className="flex flex-wrap items-end gap-2" data-testid="solicitation-decisions">
      <Button disabledReason={edit.reason} disabled={!!row.estimating_approved_at} loading={approve.isPending} onClick={() => approve.mutate()}>
        {t('solicitations.approve_estimating', { defaultValue: 'Approve estimating' })}
      </Button>
      <label className="text-sm">
        {t('solicitations.reason', { defaultValue: 'Reason' })}
        <input className="oe-input block" value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <Button
        variant="secondary"
        disabledReason={edit.reason ?? closed}
        disabled={needsReason}
        loading={decide.isPending}
        onClick={() => decide.mutate('bid')}
      >
        {t('solicitations.bid', { defaultValue: 'Bid' })}
      </Button>
      <Button
        variant="secondary"
        disabledReason={edit.reason ?? closed}
        disabled={!reason.trim()}
        loading={decide.isPending}
        onClick={() => decide.mutate('no_bid')}
      >
        {t('solicitations.no_bid', { defaultValue: 'No bid' })}
      </Button>
      <span className="text-sm">{label(t, DECISION, row.bid_decision)}</span>
      <label className="text-sm">
        {t('solicitations.our_result', { defaultValue: 'Our result' })}
        <select
          className="oe-input block"
          value={row.our_result ?? 'pending'}
          disabled={!!edit.reason || result.isPending}
          title={edit.reason}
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
  const [lot, setLot] = useState(NO_AWARD);
  const [opened, setOpened] = useState<string | null>(null);
  const done = () => {
    void qc.invalidateQueries({ queryKey: ['win-loss'] }); // prices and bidders feed the bid outcomes
    return qc.invalidateQueries({ queryKey: ['solicitations'] });
  };
  const add = useMutation({
    mutationFn: () =>
      solicitationsApi.addOffer(row.id, {
        proponent_name: f.proponent_name,
        amount: decimalOrNull(f.amount),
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
    mutationFn: (body: AwardInput) => solicitationsApi.setAward(row.id, body),
    onSuccess: () => {
      setLot(NO_AWARD);
      void done();
    },
  });
  const removeAward = useMutation({ mutationFn: (id: string) => solicitationsApi.deleteAward(row.id, id), onSuccess: done });
  const edit = useRoleGate('editor'); // solicitations.update
  const awarding = useRoleGate('manager'); // solicitations.award
  const { confirm, ...confirmProps } = useConfirm();
  const awards = results.data?.awards ?? [];
  const awardsTitle = t('solicitations.awards', { defaultValue: 'Awards by lot' });

  async function saveAward() {
    const code = lot.lot_code.trim().toUpperCase();
    const taken = awards.find((a) => a.lot_code.trim().toUpperCase() === code);
    if (taken) {
      const ok = await confirm({
        title: awardsTitle,
        message:
          lot.amount.trim() || lot.offer_id
            ? t('solicitations.award_replace_amount', {
                lot: code || '-',
                name: taken.awardee_name,
                defaultValue: 'Lot {{lot}} is already awarded to {{name}}. Save the new winner and amount instead?',
              })
            : t('solicitations.award_replace', {
                lot: code || '-',
                name: taken.awardee_name,
                defaultValue:
                  'Lot {{lot}} is already awarded to {{name}}. Save the new name? The amount, date and notes recorded for this lot stay as they are.',
              }),
        confirmLabel: t('solicitations.save', { defaultValue: 'Save' }),
        variant: 'warning',
      });
      if (!ok) return;
    }
    const body: AwardInput = { lot_code: lot.lot_code, awardee_name: lot.awardee_name };
    if (lot.offer_id) body.offer_id = lot.offer_id;
    // Another winner's amount must not stay behind when an offer is chosen.
    if (lot.offer_id || lot.amount.trim()) body.amount = decimalOrNull(lot.amount);
    // A linked offer brings its own currency.
    award.mutate(taken || lot.offer_id ? body : { ...body, currency: row.currency });
  }

  async function askRemoveAward(id: string, text: string) {
    const ok = await confirm({
      title: awardsTitle,
      message: text,
      confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
    });
    if (ok) removeAward.mutate(id);
  }

  return (
    <div className="space-y-3" data-testid="offers-tab">
      <table className="w-full text-sm">
        <tbody>
          {(offers.data?.items ?? []).map((o) => (
            <Fragment key={o.id}>
            <tr>
              <td>
                <button
                  type="button"
                  className="text-left underline"
                  aria-expanded={opened === o.id}
                  onClick={() => setOpened(opened === o.id ? null : o.id)}
                >
                  {o.proponent_name}
                </button>
                {o.is_ours && <em> ({t('solicitations.ours', { defaultValue: 'Our offer' })})</em>}
              </td>
              <td>{o.amount === null ? t('solicitations.unknown', { defaultValue: 'Unknown' }) : formatCurrency(o.amount, o.currency)}</td>
              <td>{label(t, OFFER_STATUS, o.status)}</td>
              <td>
                {o.published_rank !== null && `${t('rfq_bidding.col_rank', { defaultValue: 'Rank' })} ${o.published_rank}`}
              </td>
            </tr>
            {opened === o.id && (
              <tr>
                <td colSpan={4} className="space-y-3 rounded-lg bg-surface-secondary/50 p-3">
                  <OfferPrices row={row} offer={o} />
                  <Documents row={row} offerId={o.id} />
                </td>
              </tr>
            )}
            </Fragment>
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
          <input className="oe-input block" inputMode="decimal" aria-invalid={notAnAmount(f.amount) || undefined} value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} />
        </label>
        <label className="text-sm">
          {t('rfq_bidding.col_rank', { defaultValue: 'Rank' })}
          <input className="oe-input block w-20" type="number" min={1} step={1} value={f.rank} onChange={(e) => setF({ ...f, rank: e.target.value })} />
        </label>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={f.is_ours} onChange={(e) => setF({ ...f, is_ours: e.target.checked })} />
          {t('solicitations.ours', { defaultValue: 'Our offer' })}
        </label>
        <Button disabledReason={edit.reason} disabled={!f.proponent_name.trim() || notAnAmount(f.amount)} loading={add.isPending} onClick={() => add.mutate()}>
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
          {t('solicitations.offers', { defaultValue: 'Offers' })}
          <select
            className="oe-select block"
            value={lot.offer_id}
            onChange={(e) => {
              const o = (offers.data?.items ?? []).find((x) => x.id === e.target.value);
              // The offered amount is only a proposal: the owner may award another one.
              setLot({ ...lot, offer_id: o?.id ?? '', awardee_name: o?.proponent_name ?? '', amount: toInput(o?.amount) });
            }}
          >
            <option value="">-</option>
            {(offers.data?.items ?? [])
              .filter((o) => o.status === 'submitted')
              .map((o) => (
                <option key={o.id} value={o.id}>
                  {o.proponent_name}
                </option>
              ))}
          </select>
        </label>
        <label className="text-sm">
          {t('solicitations.awards', { defaultValue: 'Awards by lot' })}
          <input
            className="oe-input block"
            value={lot.awardee_name}
            onChange={(e) => setLot({ ...lot, awardee_name: e.target.value, offer_id: '' })}
          />
        </label>
        <label className="text-sm">
          {t('solicitations.award_amount', { defaultValue: 'Award amount' })}
          <input
            className="oe-input block"
            inputMode="decimal"
            aria-invalid={notAnAmount(lot.amount) || undefined}
            value={lot.amount}
            onChange={(e) => setLot({ ...lot, amount: e.target.value })}
          />
        </label>
        <Button
          variant="secondary"
          disabledReason={awarding.reason}
          disabled={!lot.awardee_name.trim() || notAnAmount(lot.amount) || !results.data}
          loading={award.isPending}
          onClick={() => void saveAward()}
        >
          {t('solicitations.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      <ul className="text-sm" data-testid="offers-awards">
        {awards.map((a) => (
          <li key={a.id}>
            {a.lot_code || '-'}: {a.awardee_name}
            {a.amount != null && `, ${formatCurrency(a.amount, a.currency)}`}{' '}
            <Button
              variant="ghost"
              size="sm"
              disabledReason={awarding.reason}
              disabled={removeAward.isPending}
              onClick={() => void askRemoveAward(a.id, `${a.lot_code || '-'}: ${a.awardee_name}`)}
            >
              {t('common.delete', { defaultValue: 'Delete' })}
            </Button>
          </li>
        ))}
      </ul>
      <Documents row={row} />
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}
