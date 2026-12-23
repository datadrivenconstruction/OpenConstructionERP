// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Bid bonds of one pursuit, their release by the surety, and capacity across all surety programs. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { formatCurrency } from '@/shared/lib/money';
import { fmtList } from '@/shared/lib/formatters';
import { solicitationsApi, type Solicitation } from './api';
import { FLAGS, RELEASE, label, orNull } from './labels';

const NO_BOND = { reference: '', program_id: '', bid_amount: '', face_amount: '', premium: '', reserved_amount: '', expiry_date: '' };
const NO_PROGRAM = { surety_name: '', aggregate_limit: '', single_job_limit: '', capacity_confirmed_on: '' };

function Field({ text, value, type = 'text', onChange }: { text: string; value: string; type?: string; onChange: (v: string) => void }) {
  return (
    <label className="text-sm">
      {text}
      <input
        className="oe-input block w-40"
        type={type}
        min={type === 'number' ? 0 : undefined}
        step={type === 'number' ? 'any' : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

export function BondsTab({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const bonds = useQuery({ queryKey: ['solicitations', 'bonds', row.id], queryFn: () => solicitationsApi.bonds(row.id) });
  const cap = useQuery({ queryKey: ['solicitations', 'capacity'], queryFn: solicitationsApi.capacity });
  const programs = useQuery({ queryKey: ['solicitations', 'programs'], queryFn: solicitationsApi.programs });
  const done = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const [bond, setBond] = useState(NO_BOND);
  const [program, setProgram] = useState(NO_PROGRAM);
  const addBond = useMutation({
    mutationFn: () =>
      solicitationsApi.addBond({
        solicitation_id: row.id,
        currency: row.currency,
        reference: bond.reference.trim(),
        program_id: orNull(bond.program_id),
        bid_amount: orNull(bond.bid_amount),
        face_amount: orNull(bond.face_amount),
        premium: orNull(bond.premium),
        reserved_amount: orNull(bond.reserved_amount),
        expiry_date: orNull(bond.expiry_date),
      }),
    onSuccess: () => {
      setBond(NO_BOND);
      void done();
    },
  });
  const addProgram = useMutation({
    mutationFn: () =>
      solicitationsApi.addProgram({
        surety_name: program.surety_name.trim(),
        currency: row.currency,
        aggregate_limit: orNull(program.aggregate_limit),
        single_job_limit: orNull(program.single_job_limit),
        capacity_confirmed_on: orNull(program.capacity_confirmed_on),
      }),
    onSuccess: () => {
      setProgram(NO_PROGRAM);
      void done();
    },
  });
  const request = useMutation({ mutationFn: solicitationsApi.requestRelease, onSuccess: done });
  const confirm = useMutation({ mutationFn: solicitationsApi.confirmRelease, onSuccess: done });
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
            {b.release_status === 'held' && (
              <Button variant="secondary" onClick={() => request.mutate(b.id)}>
                {t('commitment.release.submit', { defaultValue: 'Request release' })}
              </Button>
            )}
            {b.release_status === 'release_requested' && (
              <Button variant="secondary" onClick={() => confirm.mutate(b.id)}>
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
          if (bond.reference.trim()) addBond.mutate();
        }}
      >
        <Field text={t('finance.reference', { defaultValue: 'Reference' })} value={bond.reference} onChange={(v) => setBond({ ...bond, reference: v })} />
        <label className="text-sm">
          {t('solicitations.surety', { defaultValue: 'Surety' })}
          <select className="oe-input block" value={bond.program_id} onChange={(e) => setBond({ ...bond, program_id: e.target.value })}>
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
        <Field type="number" text={t('solicitations.amount', { defaultValue: 'Amount' })} value={bond.bid_amount} onChange={(v) => setBond({ ...bond, bid_amount: v })} />
        <Field type="number" text={t('solicitations.face_amount', { defaultValue: 'Bond face amount' })} value={bond.face_amount} onChange={(v) => setBond({ ...bond, face_amount: v })} />
        <Field type="number" text={t('solicitations.premium', { defaultValue: 'Premium' })} value={bond.premium} onChange={(v) => setBond({ ...bond, premium: v })} />
        <Field type="number" text={t('solicitations.reserved', { defaultValue: 'Reserved' })} value={bond.reserved_amount} onChange={(v) => setBond({ ...bond, reserved_amount: v })} />
        <Field type="date" text={t('guarantees.field_expiry_date', { defaultValue: 'Expiry date' })} value={bond.expiry_date} onChange={(v) => setBond({ ...bond, expiry_date: v })} />
        <Button type="submit" disabled={!bond.reference.trim() || row.currency.length !== 3}>
          {t('solicitations.register_bond', { defaultValue: 'Register bid bond' })}
        </Button>
      </form>

      <h3 className="font-medium">{t('solicitations.capacity', { defaultValue: 'Surety capacity' })}</h3>
      <ul className="text-sm" data-testid="capacity-list">
        {(cap.data?.programs ?? []).map((p) => (
          <li key={p.program_id}>
            {p.surety_name}: {t('solicitations.reserved', { defaultValue: 'Reserved' })} {formatCurrency(p.reserved_by_pursuits, p.currency)},{' '}
            {t('solicitations.available', { defaultValue: 'Available' })} {p.available === null ? '-' : formatCurrency(p.available, p.currency)},{' '}
            {t('solicitations.aggregate_limit', { defaultValue: 'Aggregate limit' })} {p.aggregate_limit === null ? '-' : formatCurrency(p.aggregate_limit, p.currency)}
            {p.confirmation_stale && <strong> {t('solicitations.stale', { defaultValue: 'Confirmation is stale' })}</strong>}
          </li>
        ))}
      </ul>
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="program-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (program.surety_name.trim()) addProgram.mutate();
        }}
      >
        <Field text={t('solicitations.surety', { defaultValue: 'Surety' })} value={program.surety_name} onChange={(v) => setProgram({ ...program, surety_name: v })} />
        <Field type="number" text={t('solicitations.aggregate_limit', { defaultValue: 'Aggregate limit' })} value={program.aggregate_limit} onChange={(v) => setProgram({ ...program, aggregate_limit: v })} />
        <Field type="number" text={t('solicitations.single_job_limit', { defaultValue: 'Single-job limit' })} value={program.single_job_limit} onChange={(v) => setProgram({ ...program, single_job_limit: v })} />
        <Field type="date" text={t('solicitations.confirmed_on', { defaultValue: 'Capacity confirmed on' })} value={program.capacity_confirmed_on} onChange={(v) => setProgram({ ...program, capacity_confirmed_on: v })} />
        <Button type="submit" variant="secondary" disabled={!program.surety_name.trim() || row.currency.length !== 3}>
          {t('solicitations.add_program', { defaultValue: 'Add surety program' })}
        </Button>
      </form>
    </div>
  );
}
