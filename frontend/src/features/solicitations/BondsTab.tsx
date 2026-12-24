// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Bid bonds of one pursuit, their release by the surety, and capacity across all surety programs. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { formatCurrency } from '@/shared/lib/money';
import { ApiError } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { fetchFacilities, guaranteeKeys } from '@/features/guarantees/api';
import { solicitationsApi, type LimitWarning, type Solicitation } from './api';
import { FLAGS, RELEASE, decimalOrNull, label, notAnAmount, orNull } from './labels';

const NO_BOND = { reference: '', program_id: '', bid_amount: '', face_amount: '', premium: '', reserved_amount: '', expiry_date: '' };
const NO_PROGRAM = { surety_name: '', aggregate_limit: '', single_job_limit: '', capacity_confirmed_on: '', facility_id: '' };

/** The limits named by a refused save, or null when the failure is anything else. */
function overLimit(err: unknown): LimitWarning[] | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: { reason?: string; warnings?: LimitWarning[] } } | null)?.detail;
  return detail?.reason === 'bond_over_capacity' ? (detail.warnings ?? []) : null;
}

function Field({ text, value, type = 'text', onChange }: { text: string; value: string; type?: string; onChange: (v: string) => void }) {
  return (
    <label className="text-sm">
      {text}
      <input
        className="oe-input block w-40"
        type={type === 'amount' ? 'text' : type}
        inputMode={type === 'amount' ? 'decimal' : undefined}
        aria-invalid={(type === 'amount' && notAnAmount(value)) || undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

export function BondsTab({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  // solicitations.create and .update are both editor permissions.
  const edit = useRoleGate('editor');
  const bonds = useQuery({ queryKey: ['solicitations', 'bonds', row.id], queryFn: () => solicitationsApi.bonds(row.id) });
  const cap = useQuery({ queryKey: ['solicitations', 'capacity'], queryFn: solicitationsApi.capacity });
  const programs = useQuery({ queryKey: ['solicitations', 'programs'], queryFn: solicitationsApi.programs });
  const facilities = useQuery({ queryKey: guaranteeKeys.facilities, queryFn: fetchFacilities });
  const done = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const overSingleText = (limit: string, currency: string) =>
    t('solicitations.over_single_job', {
      limit: formatCurrency(limit, currency),
      defaultValue: 'Over the single-job limit of {{limit}}',
    });
  // An unknown bid is said aloud: silence would read as "within the limit".
  const uncheckedText = (limit: string, currency: string) =>
    t('solicitations.single_job_unchecked', {
      limit: formatCurrency(limit, currency),
      defaultValue: 'Single-job limit of {{limit}} not checked, bid amount unknown',
    });
  const singleLimitNote = (bondId: string) => {
    const program = cap.data?.programs.find((p) => p.bonds_over_single_job_limit.includes(bondId));
    if (program?.single_job_limit) return overSingleText(program.single_job_limit, program.currency);
    const open = cap.data?.programs.find((p) => p.bonds_single_job_unchecked?.includes(bondId));
    return open?.single_job_limit ? uncheckedText(open.single_job_limit, open.currency) : null;
  };
  const [bond, setBond] = useState(NO_BOND);
  const [program, setProgram] = useState(NO_PROGRAM);
  const [warnings, setWarnings] = useState<LimitWarning[] | null>(null);
  // Any edit withdraws the pending confirmation: it was given for other numbers.
  const editBond = (patch: Partial<typeof NO_BOND>) => {
    setBond({ ...bond, ...patch });
    setWarnings(null);
  };
  const addBond = useMutation({
    mutationFn: async (confirmed: boolean) => {
      try {
        await solicitationsApi.addBond({
          solicitation_id: row.id,
          currency: row.currency,
          reference: bond.reference.trim(),
          program_id: orNull(bond.program_id),
          bid_amount: decimalOrNull(bond.bid_amount),
          face_amount: decimalOrNull(bond.face_amount),
          premium: decimalOrNull(bond.premium),
          reserved_amount: decimalOrNull(bond.reserved_amount),
          expiry_date: orNull(bond.expiry_date),
          confirm_over_limit: confirmed,
        });
        return null;
      } catch (err) {
        const over = overLimit(err);
        if (over) return over;
        throw err;
      }
    },
    onSuccess: (over) => {
      setWarnings(over);
      if (over) return;
      setBond(NO_BOND);
      void done();
    },
  });
  const addProgram = useMutation({
    mutationFn: () =>
      solicitationsApi.addProgram({
        surety_name: program.surety_name.trim(),
        currency: row.currency,
        aggregate_limit: decimalOrNull(program.aggregate_limit),
        single_job_limit: decimalOrNull(program.single_job_limit),
        capacity_confirmed_on: orNull(program.capacity_confirmed_on),
        facility_id: orNull(program.facility_id),
      }),
    onSuccess: () => {
      setProgram(NO_PROGRAM);
      void done();
    },
  });
  const badBond = [bond.bid_amount, bond.face_amount, bond.premium, bond.reserved_amount].some(notAnAmount);
  const badProgram = [program.aggregate_limit, program.single_job_limit].some(notAnAmount);
  const request = useMutation({ mutationFn: solicitationsApi.requestRelease, onSuccess: done });
  const confirm = useMutation({ mutationFn: solicitationsApi.confirmRelease, onSuccess: done });
  const release = useRoleGate('manager'); // solicitations.bond.release
  return (
    <div className="space-y-3" data-testid="bonds-tab">
      <ul className="space-y-1 text-sm" data-testid="bond-list">
        {(bonds.data?.items ?? []).map((b) => (
          <li key={b.id} className="flex flex-wrap items-center gap-2">
            <span>
              {b.reference}:{' '}
              {b.face_amount === null
                ? t('solicitations.unknown', { defaultValue: 'Unknown' })
                : formatCurrency(b.face_amount, b.currency)}{' '}
              ({label(t, RELEASE, b.release_status)})
            </span>
            {b.review_flags.length > 0 && <strong>{fmtList(b.review_flags.map((f) => label(t, FLAGS, f)))}</strong>}
            {singleLimitNote(b.id) && <strong>{singleLimitNote(b.id)}</strong>}
            {b.release_status === 'held' && (
              <Button variant="secondary" disabledReason={edit.reason} loading={request.isPending} onClick={() => request.mutate(b.id)}>
                {t('commitment.release.submit', { defaultValue: 'Request release' })}
              </Button>
            )}
            {b.release_status === 'release_requested' && (
              <Button variant="secondary" disabledReason={release.reason} loading={confirm.isPending} onClick={() => confirm.mutate(b.id)}>
                {t('solicitations.confirm_release', { defaultValue: 'Surety confirmed release' })}
              </Button>
            )}
          </li>
        ))}
      </ul>
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="bond-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (bond.reference.trim() && !badBond && !addBond.isPending) addBond.mutate(false);
        }}
      >
        <Field text={t('finance.reference', { defaultValue: 'Reference' })} value={bond.reference} onChange={(v) => editBond({ reference: v })} />
        <label className="text-sm">
          {t('solicitations.surety', { defaultValue: 'Surety' })}
          <select className="oe-input block" value={bond.program_id} onChange={(e) => editBond({ program_id: e.target.value })}>
            <option value="">-</option>
            {(programs.data?.items ?? [])
              .filter((p) => p.currency === row.currency)
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {p.surety_name}
                </option>
              ))}
          </select>
        </label>
        <Field type="amount" text={t('solicitations.amount', { defaultValue: 'Amount' })} value={bond.bid_amount} onChange={(v) => editBond({ bid_amount: v })} />
        <Field type="amount" text={t('solicitations.face_amount', { defaultValue: 'Bond face amount' })} value={bond.face_amount} onChange={(v) => editBond({ face_amount: v })} />
        <Field type="amount" text={t('solicitations.premium', { defaultValue: 'Premium' })} value={bond.premium} onChange={(v) => editBond({ premium: v })} />
        <Field type="amount" text={t('solicitations.reserved', { defaultValue: 'Reserved' })} value={bond.reserved_amount} onChange={(v) => editBond({ reserved_amount: v })} />
        <Field type="date" text={t('guarantees.field_expiry_date', { defaultValue: 'Expiry date' })} value={bond.expiry_date} onChange={(v) => editBond({ expiry_date: v })} />
        <Button type="submit" disabledReason={edit.reason} loading={addBond.isPending} disabled={!bond.reference.trim() || badBond || row.currency.length !== 3}>
          {t('solicitations.register_bond', { defaultValue: 'Register bid bond' })}
        </Button>
      </form>
      {warnings && (
        <div role="alert" className="space-y-2 rounded-lg border border-amber-500 p-3 text-sm">
          <ul>
            {warnings.map((w) => {
              const sums = {
                amount: formatCurrency(w.amount, w.currency),
                limit: formatCurrency(w.limit, w.currency),
                over: formatCurrency(w.over_by, w.currency),
              };
              return (
                <li key={w.code}>
                  {w.code === 'over_aggregate_limit'
                    ? t('solicitations.warn_over_aggregate', {
                        ...sums,
                        defaultValue:
                          'This bond puts the surety program {{over}} over its aggregate limit: {{amount}} committed against a limit of {{limit}}.',
                      })
                    : t('solicitations.warn_over_single', {
                        ...sums,
                        defaultValue: 'The bid amount {{amount}} is {{over}} over the single-job limit of {{limit}}.',
                      })}
                </li>
              );
            })}
          </ul>
          <div className="flex gap-2">
            <Button onClick={() => addBond.mutate(true)} disabled={addBond.isPending}>
              {t('solicitations.confirm_over_limit', { defaultValue: 'Save anyway' })}
            </Button>
            <Button variant="secondary" onClick={() => setWarnings(null)}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
          </div>
        </div>
      )}

      <h3 className="font-medium">{t('solicitations.capacity', { defaultValue: 'Surety capacity' })}</h3>
      <ul className="text-sm" data-testid="capacity-list">
        {(cap.data?.programs ?? []).map((p) => (
          <li key={p.program_id}>
            {p.surety_name}: {t('solicitations.reserved', { defaultValue: 'Reserved' })} {formatCurrency(p.reserved_by_pursuits, p.currency)},{' '}
            {p.over_committed !== null && Number(p.over_committed) > 0 ? (
              <strong>
                {t('solicitations.over_committed', { defaultValue: 'Over-committed by' })}{' '}
                {formatCurrency(p.over_committed, p.currency)}
              </strong>
            ) : (
              <>
                {t('solicitations.available', { defaultValue: 'Available' })}{' '}
                {p.available === null ? '-' : formatCurrency(p.available, p.currency)}
              </>
            )}
            ,{' '}
            {t('solicitations.used_by_guarantees', { defaultValue: 'Used by issued guarantees' })}{' '}
            {formatCurrency(p.used_by_guarantees, p.currency)},{' '}
            {t('solicitations.unconfirmed', { defaultValue: 'Unconfirmed reservations' })}: {p.unconfirmed_reservations},{' '}
            {t('solicitations.aggregate_limit', { defaultValue: 'Aggregate limit' })} {p.aggregate_limit === null ? '-' : formatCurrency(p.aggregate_limit, p.currency)}
            {p.single_job_limit !== null && p.bonds_over_single_job_limit.length > 0 && (
              <strong>
                {' '}
                {overSingleText(p.single_job_limit, p.currency)}: {p.bonds_over_single_job_limit.length}
              </strong>
            )}
            {p.single_job_limit !== null && (p.bonds_single_job_unchecked?.length ?? 0) > 0 && (
              <strong>
                {' '}
                {uncheckedText(p.single_job_limit, p.currency)}: {p.bonds_single_job_unchecked.length}
              </strong>
            )}
            {p.confirmation_stale && <strong> {t('solicitations.stale', { defaultValue: 'Confirmation is stale' })}</strong>}
          </li>
        ))}
      </ul>
      {(cap.data?.unassigned_bonds?.length ?? 0) > 0 && (
        <p className="text-sm" data-testid="unassigned-bonds">
          <strong>{t('solicitations.unassigned', { defaultValue: 'Bonds without a surety program' })}:</strong>{' '}
          {fmtList((cap.data?.unassigned_bonds ?? []).map((b) => b.reference))}
        </p>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="program-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (program.surety_name.trim() && !badProgram && !addProgram.isPending) addProgram.mutate();
        }}
      >
        <Field text={t('solicitations.surety', { defaultValue: 'Surety' })} value={program.surety_name} onChange={(v) => setProgram({ ...program, surety_name: v })} />
        <Field type="amount" text={t('solicitations.aggregate_limit', { defaultValue: 'Aggregate limit' })} value={program.aggregate_limit} onChange={(v) => setProgram({ ...program, aggregate_limit: v })} />
        <Field type="amount" text={t('solicitations.single_job_limit', { defaultValue: 'Single-job limit' })} value={program.single_job_limit} onChange={(v) => setProgram({ ...program, single_job_limit: v })} />
        <Field type="date" text={t('solicitations.confirmed_on', { defaultValue: 'Capacity confirmed on' })} value={program.capacity_confirmed_on} onChange={(v) => setProgram({ ...program, capacity_confirmed_on: v })} />
        <label className="text-sm">
          {t('solicitations.credit_line', { defaultValue: 'Credit line' })}
          <select className="oe-input block" value={program.facility_id} onChange={(e) => setProgram({ ...program, facility_id: e.target.value })}>
            <option value="">-</option>
            {(facilities.data ?? [])
              .filter((f) => f.currency === row.currency)
              .map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name} ({f.bank_name})
                </option>
              ))}
          </select>
        </label>
        <Button
          type="submit"
          variant="secondary"
          disabledReason={edit.reason}
          loading={addProgram.isPending}
          disabled={!program.surety_name.trim() || badProgram || row.currency.length !== 3}
        >
          {t('solicitations.add_program', { defaultValue: 'Add surety program' })}
        </Button>
      </form>
    </div>
  );
}
