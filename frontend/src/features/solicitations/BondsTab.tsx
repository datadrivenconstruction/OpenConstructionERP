// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Bid bonds of one pursuit, their release by the surety, and capacity across all surety programs. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { formatCurrency } from '@/shared/lib/money';
import { ApiError } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { PREMIUM_TYPES, fetchFacilities, fetchGuarantees, guaranteeKeys } from '@/features/guarantees/api';
import { typeLabel } from '@/features/guarantees/labels';
import { projectsApi } from '@/features/projects/api';
import { Field } from './Field';
import { solicitationsApi, type Bond, type BondChanges, type LimitWarning, type Solicitation } from './api';
import { FLAGS, RELEASE, decimalOrNull, label, notAnAmount, orNull, toInput } from './labels';

const NO_BOND = {
  reference: '',
  program_id: '',
  bid_amount: '',
  face_amount: '',
  premium: '',
  premium_covers_payment_performance: false,
  reserved_amount: '',
  expiry_date: '',
  bid_validity_until: '',
  next_followup_date: '',
  last_owner_followup: '',
};
type BondForm = typeof NO_BOND;
const AMOUNTS = ['bid_amount', 'face_amount', 'premium', 'reserved_amount'] as const;

const formOf = (b: Bond): BondForm => ({
  reference: b.reference,
  program_id: b.program_id ?? '',
  bid_amount: toInput(b.bid_amount),
  face_amount: toInput(b.face_amount),
  premium: toInput(b.premium),
  premium_covers_payment_performance: b.premium_covers_payment_performance ?? false,
  reserved_amount: toInput(b.reserved_amount),
  expiry_date: b.expiry_date ?? '',
  bid_validity_until: b.bid_validity_until ?? '',
  next_followup_date: b.next_followup_date ?? '',
  last_owner_followup: b.last_owner_followup ?? '',
});

/** What the person changed on the bond; the expiry date is not here, it moves only through an extension. */
function changesOf(before: Bond, now: BondForm): BondChanges {
  const was = formOf(before);
  const body: BondChanges = {};
  for (const k of AMOUNTS) if (now[k] !== was[k]) body[k] = decimalOrNull(now[k]);
  for (const k of ['program_id', 'bid_validity_until', 'next_followup_date', 'last_owner_followup'] as const) {
    if (now[k] !== was[k]) body[k] = orNull(now[k]);
  }
  if (now.premium_covers_payment_performance !== was.premium_covers_payment_performance) {
    body.premium_covers_payment_performance = now.premium_covers_payment_performance;
  }
  return body;
}
const NO_PROGRAM = { surety_name: '', aggregate_limit: '', single_job_limit: '', capacity_confirmed_on: '', facility_id: '' };

/** An open or a won bid; a bond the surety has released only once the bid is won. */
function canLinkAward(b: Bond, row: Solicitation): boolean {
  if (b.outcome === 'awarded_us') return true;
  if (b.outcome !== 'pending' || row.our_result === 'lost') return false;
  return b.release_status !== 'released_confirmed' || row.our_result === 'won';
}

/** The limits named by a refused save, or null when the failure is anything else. */
function overLimit(err: unknown): LimitWarning[] | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: { reason?: string; warnings?: LimitWarning[] } } | null)?.detail;
  return detail?.reason === 'bond_over_capacity' ? (detail.warnings ?? []) : null;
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
  const [editing, setEditing] = useState<Bond | null>(null);
  const [extending, setExtending] = useState<string | null>(null);
  const [linking, setLinking] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<LimitWarning[] | null>(null);
  // Any edit withdraws the pending confirmation: it was given for other numbers.
  const editBond = (patch: Partial<BondForm>) => {
    setBond({ ...bond, ...patch });
    setWarnings(null);
  };
  const openBond = (b: Bond | null) => {
    setEditing(b);
    setBond(b ? formOf(b) : NO_BOND);
    setWarnings(null);
  };
  const saveBond = useMutation({
    mutationFn: async (confirmed: boolean) => {
      try {
        if (editing) {
          await solicitationsApi.updateBond(editing.id, { ...changesOf(editing, bond), confirm_over_limit: confirmed });
          return null;
        }
        await solicitationsApi.addBond({
          solicitation_id: row.id,
          currency: row.currency,
          reference: bond.reference.trim(),
          program_id: orNull(bond.program_id),
          bid_amount: decimalOrNull(bond.bid_amount),
          face_amount: decimalOrNull(bond.face_amount),
          premium: decimalOrNull(bond.premium),
          ...(bond.premium_covers_payment_performance ? { premium_covers_payment_performance: true } : {}),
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
      openBond(null);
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
  const badBond = AMOUNTS.some((k) => notAnAmount(bond[k]));
  const badProgram = [program.aggregate_limit, program.single_job_limit].some(notAnAmount);
  const request = useMutation({ mutationFn: solicitationsApi.requestRelease, onSuccess: done });
  const confirm = useMutation({ mutationFn: solicitationsApi.confirmRelease, onSuccess: done });
  const release = useRoleGate('manager'); // solicitations.bond.release
  return (
    <div className="space-y-3" data-testid="bonds-tab">
      <BondTerms key={`${row.bond_required_pct ?? ''}|${row.bond_notice_days ?? ''}`} row={row} onChange={done} />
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
            <Dated text={t('guarantees.field_expiry_date', { defaultValue: 'Expiry date' })} value={b.expiry_date} />
            <Dated text={t('solicitations.bid_valid_until', { defaultValue: 'Bid valid until' })} value={b.bid_validity_until} />
            <Dated text={t('solicitations.last_followup', { defaultValue: 'Last follow-up with the owner' })} value={b.last_owner_followup} />
            <Dated text={t('solicitations.next_followup', { defaultValue: 'Next follow-up' })} value={b.next_followup_date} />
            {b.review_flags.length > 0 && <strong>{fmtList(b.review_flags.map((f) => label(t, FLAGS, f)))}</strong>}
            {singleLimitNote(b.id) && <strong>{singleLimitNote(b.id)}</strong>}
            {b.release_status !== 'released_confirmed' && (
              <>
                <Button variant="ghost" size="sm" disabledReason={edit.reason} disabled={saveBond.isPending} onClick={() => openBond(b)}>
                  {t('common.edit', { defaultValue: 'Edit' })}
                </Button>
                <Button variant="ghost" size="sm" disabledReason={edit.reason} onClick={() => setExtending(extending === b.id ? null : b.id)}>
                  {t('guarantees.action_extended', { defaultValue: 'Extend' })}
                </Button>
              </>
            )}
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
            {canLinkAward(b, row) && (
              <Button variant="ghost" size="sm" disabledReason={edit.reason} onClick={() => setLinking(linking === b.id ? null : b.id)}>
                {t('solicitations.link_award', { defaultValue: 'Link to the contract bonds' })}
                {(b.awarded_guarantee_ids?.length ?? 0) > 0 && ` (${b.awarded_guarantee_ids!.length})`}
              </Button>
            )}
            {linking === b.id && (
              <LinkAwardForm
                bond={b}
                onClose={() => setLinking(null)}
                onDone={() => {
                  setLinking(null);
                  void qc.invalidateQueries({ queryKey: guaranteeKeys.all });
                  void done();
                }}
              />
            )}
            {extending === b.id && (
              <ExtendForm
                bond={b}
                onClose={() => setExtending(null)}
                onDone={() => {
                  setExtending(null);
                  // The form would still hold the dates from before the extension.
                  if (editing?.id === b.id) openBond(null);
                  void done();
                }}
              />
            )}
            {(b.extensions?.length ?? 0) > 0 && (
              <ul className="w-full pl-4 text-content-secondary" data-testid={`extensions-${b.reference}`}>
                {b.extensions!.map((x, i) => (
                  <li key={i}>
                    {t('solicitations.extension', { defaultValue: 'Extension' })}:{' '}
                    {x.from_expiry ? <DateDisplay value={x.from_expiry} /> : '-'} &rarr; <DateDisplay value={x.to_expiry} />
                    {x.to_validity && (
                      <>
                        , {t('solicitations.bid_valid_until', { defaultValue: 'Bid valid until' })}{' '}
                        {x.from_validity ? <DateDisplay value={x.from_validity} /> : '-'} &rarr; <DateDisplay value={x.to_validity} />
                      </>
                    )}{' '}
                    ({[x.note, x.recorded_by].filter(Boolean).map((s) => `${s}, `)}
                    <DateDisplay value={x.recorded_on} />)
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {editing && (
        <h3 className="oe-card-title">
          {t('common.edit', { defaultValue: 'Edit' })}: {editing.reference}
        </h3>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        data-testid="bond-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (bond.reference.trim() && !badBond && !saveBond.isPending) saveBond.mutate(false);
        }}
      >
        {!editing && (
          <Field text={t('finance.reference', { defaultValue: 'Reference' })} value={bond.reference} onChange={(v) => editBond({ reference: v })} />
        )}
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
        {bond.premium.trim() !== '' && (
          <label className="flex items-center gap-1 text-sm">
            <input
              type="checkbox"
              checked={bond.premium_covers_payment_performance}
              onChange={(e) => editBond({ premium_covers_payment_performance: e.target.checked })}
            />
            {t('solicitations.premium_covers_award', { defaultValue: 'Also covers the payment and performance bond' })}
          </label>
        )}
        <Field type="amount" text={t('solicitations.reserved', { defaultValue: 'Reserved' })} value={bond.reserved_amount} onChange={(v) => editBond({ reserved_amount: v })} />
        {editing ? (
          <>
            <Field type="date" text={t('solicitations.bid_valid_until', { defaultValue: 'Bid valid until' })} value={bond.bid_validity_until} onChange={(v) => editBond({ bid_validity_until: v })} />
            <Field type="date" text={t('solicitations.last_followup', { defaultValue: 'Last follow-up with the owner' })} value={bond.last_owner_followup} onChange={(v) => editBond({ last_owner_followup: v })} />
            <Field type="date" text={t('solicitations.next_followup', { defaultValue: 'Next follow-up' })} value={bond.next_followup_date} onChange={(v) => editBond({ next_followup_date: v })} />
          </>
        ) : (
          <Field type="date" text={t('guarantees.field_expiry_date', { defaultValue: 'Expiry date' })} value={bond.expiry_date} onChange={(v) => editBond({ expiry_date: v })} />
        )}
        <Button type="submit" disabledReason={edit.reason} loading={saveBond.isPending} disabled={!bond.reference.trim() || badBond || row.currency.length !== 3}>
          {editing
            ? t('solicitations.save', { defaultValue: 'Save' })
            : t('solicitations.register_bond', { defaultValue: 'Register bid bond' })}
        </Button>
        {editing && (
          <Button variant="secondary" onClick={() => openBond(null)}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
        )}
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
            <Button onClick={() => saveBond.mutate(true)} disabled={saveBond.isPending}>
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

function Dated({ text, value }: { text: string; value?: string | null }) {
  if (!value) return null;
  return (
    <span className="text-content-secondary">
      {text}: <DateDisplay value={value} />
    </span>
  );
}

/** The bonds of the awarded contract that take over from this bid bond, picked from the project's register. */
function LinkAwardForm({ bond, onClose, onDone }: { bond: Bond; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const [projectId, setProjectId] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const projects = useQuery({ queryKey: ['solicitations', 'projects'], queryFn: projectsApi.list });
  const filters = { direction: 'given' as const };
  const register = useQuery({
    queryKey: guaranteeKeys.list(projectId, filters),
    queryFn: () => fetchGuarantees(projectId, filters),
    enabled: !!projectId,
  });
  const linked = new Set(bond.awarded_guarantee_ids ?? []);
  const options = (register.data ?? []).filter((g) => PREMIUM_TYPES.includes(g.guarantee_type) && !linked.has(g.id));
  const link = useMutation({ mutationFn: () => solicitationsApi.linkAward(bond.id, picked), onSuccess: onDone });
  return (
    <form
      className="flex w-full flex-wrap items-end gap-2"
      data-testid="link-award-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (picked.length > 0 && !link.isPending) link.mutate();
      }}
    >
      <p className="w-full text-content-secondary">
        {t('solicitations.link_award_hint', {
          defaultValue: 'The capacity reserved for the bid passes to these bonds, so it is counted once.',
        })}
      </p>
      <label className="text-sm">
        {t('common.project', { defaultValue: 'Project' })}
        <select
          className="oe-input block"
          value={projectId}
          onChange={(e) => {
            setProjectId(e.target.value);
            setPicked([]);
          }}
        >
          <option value="">-</option>
          {(projects.data ?? []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      {options.map((g) => (
        <label key={g.id} className="flex items-center gap-1 text-sm">
          <input
            type="checkbox"
            checked={picked.includes(g.id)}
            onChange={(e) => setPicked(e.target.checked ? [...picked, g.id] : picked.filter((id) => id !== g.id))}
          />
          {fmtList([g.reference, typeLabel(t, g.guarantee_type), formatCurrency(g.amount, g.currency)])}
        </label>
      ))}
      {register.data && options.length === 0 && (
        <span className="text-sm text-content-secondary">
          {t('solicitations.link_award_none', { defaultValue: 'No payment or performance bond to link in this project' })}
        </span>
      )}
      <Button type="submit" disabled={picked.length === 0} loading={link.isPending}>
        {t('solicitations.save', { defaultValue: 'Save' })}
      </Button>
      <Button variant="secondary" onClick={onClose}>
        {t('common.cancel', { defaultValue: 'Cancel' })}
      </Button>
    </form>
  );
}

/** A later expiry date, kept in the bond's history. */
function ExtendForm({ bond, onClose, onDone }: { bond: Bond; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const [form, setForm] = useState({ expiry: '', validity: bond.bid_validity_until ?? '', note: '' });
  const extend = useMutation({
    mutationFn: () =>
      solicitationsApi.extendBond(bond.id, {
        expiry_date: form.expiry,
        ...(form.validity && form.validity !== bond.bid_validity_until ? { bid_validity_until: form.validity } : {}),
        note: form.note.trim(),
      }),
    onSuccess: onDone,
  });
  // ISO dates compare as text.
  const later = !!form.expiry && (!bond.expiry_date || form.expiry > bond.expiry_date);
  return (
    <form
      className="flex w-full flex-wrap items-end gap-2"
      data-testid="extend-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (later && !extend.isPending) extend.mutate();
      }}
    >
      <Field type="date" text={t('guarantees.new_expiry', { defaultValue: 'New expiry date' })} value={form.expiry} onChange={(expiry) => setForm({ ...form, expiry })} />
      <Field type="date" text={t('solicitations.bid_valid_until', { defaultValue: 'Bid valid until' })} value={form.validity} onChange={(validity) => setForm({ ...form, validity })} />
      <Field text={t('field_time.note', { defaultValue: 'Note' })} value={form.note} onChange={(note) => setForm({ ...form, note })} />
      <Button type="submit" disabled={!later} loading={extend.isPending}>
        {t('guarantees.action_extended', { defaultValue: 'Extend' })}
      </Button>
      <Button variant="secondary" onClick={onClose}>
        {t('common.cancel', { defaultValue: 'Cancel' })}
      </Button>
      {form.expiry && !later && (
        <span role="alert" className="text-sm text-semantic-error">
          {t('api_errors.solicitations.extension_not_later', { defaultValue: 'An extension must end after the current expiry date.' })}
        </span>
      )}
    </form>
  );
}

/** What the invitation asks of the bond: its share of the bid, and how early to be reminded of the expiry. */
function BondTerms({ row, onChange }: { row: Solicitation; onChange: () => void }) {
  const { t } = useTranslation();
  const edit = useRoleGate('editor'); // solicitations.update
  const was = { pct: toInput(row.bond_required_pct), days: String(row.bond_notice_days ?? '') };
  const [form, setForm] = useState(was);
  const save = useMutation({
    mutationFn: () =>
      solicitationsApi.update(row.id, {
        bond_required_pct: decimalOrNull(form.pct),
        bond_notice_days: form.days.trim() ? Number(form.days) : null,
      }),
    onSuccess: onChange,
  });
  const badDays = form.days.trim() !== '' && !/^\d{1,3}$/.test(form.days.trim());
  const bad = notAnAmount(form.pct) || badDays || Number(form.days) > 365 || (form.days.trim() !== '' && Number(form.days) < 1);
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      data-testid="bond-terms"
      onSubmit={(e) => {
        e.preventDefault();
        if (!bad && !edit.reason && !save.isPending) save.mutate();
      }}
    >
      <Field type="amount" text={t('solicitations.bond_required_pct', { defaultValue: 'Bond, % of the bid' })} value={form.pct} onChange={(pct) => setForm({ ...form, pct })} />
      <Field type="amount" text={t('solicitations.bond_notice_days', { defaultValue: 'Remind before expiry, days' })} value={form.days} onChange={(days) => setForm({ ...form, days })} />
      <Button
        type="submit"
        variant="secondary"
        disabledReason={edit.reason}
        disabled={bad || (form.pct === was.pct && form.days === was.days)}
        loading={save.isPending}
      >
        {t('solicitations.save', { defaultValue: 'Save' })}
      </Button>
    </form>
  );
}
