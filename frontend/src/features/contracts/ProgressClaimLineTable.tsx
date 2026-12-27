// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// ProgressClaimLineTable — line-item breakdown of a progress claim.
//
// Read-only by default. While the claim is a draft (editable) each row
// exposes an inline Edit → Save flow that PATCHes a single claim line and
// refetches. A claim that has gone out for approval keeps the breakdown it
// was billed on, so the caller passes editable={false} and the server
// refuses the write anyway. Money values are Decimal-as-string from the API
// and are rendered via the shared MoneyDisplay so currency formatting stays
// consistent (and we never blend currencies — every line is in the claim
// currency).

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Pencil, Check, X, Plus, AlertTriangle, Receipt } from 'lucide-react';

import { Button, EmptyState } from '@/shared/ui';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import {
  updateClaimLine,
  updateClaimLineQuantities,
  createClaimLine,
  type ProgressClaimLine,
  type ContractLine,
} from './api';
import { SubmittedFigure } from './SubmittedFigure';
import { invalidateClaimAfterLineWrite } from './claimQueries';
import { billingModeErrorMessage } from './billingModeErrors';
import { getIntlLocale, fmtPercent, fmtCurrency } from '@/shared/lib/formatters';

/** The quantity to edit, empty while nobody has recorded one. */
function recordedQty(line: ProgressClaimLine, stage: 'assessed' | 'certified'): string {
  return line[`${stage}_recorded`] === false ? '' : String(toNum(line[`${stage}_qty`]));
}

function toNum(v: number | string | null | undefined): number {
  if (v === null || v === undefined) return 0;
  const n = typeof v === 'string' ? Number(v) : v;
  return Number.isFinite(n) ? n : 0;
}

const inputCls =
  'oe-input w-full text-right';

/** Empty means none; anything else must be a number that is not negative. */
function validStored(raw: string): boolean {
  return raw.trim() === '' || Number(raw) >= 0;
}

/**
 * How far work to date plus stored materials run past the line's scheduled
 * value, 0 when they do not. An empty value is billed from the percent, which
 * is to date, the way the server does it.
 */
function overScheduled(
  contractLine: ContractLine | undefined,
  prior: number,
  pct: string,
  value: string,
  stored: string,
): number {
  if (!contractLine) return 0;
  const scheduled = toNum(contractLine.total_value);
  if (scheduled < 0) return 0;
  const work = toNum(value) !== 0 ? prior + toNum(value) : Math.max(prior, (scheduled * toNum(pct)) / 100);
  const over = work + toNum(stored) - scheduled;
  // One cent is rounding, as in the submission check; the half absorbs float noise.
  return over > 0.015 ? over : 0;
}

/** Materials on site and not yet built in, with the warning when the line runs over. */
function StoredMaterialsField({
  value,
  onChange,
  over,
  currency,
}: {
  value: string;
  onChange: (v: string) => void;
  over: number;
  currency: string;
}) {
  const { t } = useTranslation();
  return (
    <>
      <input
        type="number"
        min={0}
        step="0.01"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={inputCls}
        aria-label={t('contracts.materials_stored', { defaultValue: 'Materials stored' })}
        title={t('contracts.materials_stored_hint', {
          defaultValue:
            'On site and not yet built in, at the period end. Enter the balance again each period.',
        })}
      />
      {over > 0 && (
        <p role="alert" className="mt-1 text-xs text-semantic-warning">
          {t('contracts.line_over_scheduled', {
            defaultValue: 'Work and stored materials exceed the scheduled value by {{amount}}.',
            amount: fmtCurrency(over, currency),
          })}
        </p>
      )}
    </>
  );
}

export interface ProgressClaimLineTableProps {
  claimId: string;
  lines: ProgressClaimLine[];
  currency: string;
  /** When false the table is strictly read-only (no edit affordances). */
  editable: boolean;
  isLoading?: boolean;
  /** Contract lines for description lookup (OC-30). When provided the
   *  "Line" column shows the description instead of a truncated UUID. */
  contractLines?: ContractLine[];
  /** Claim status: the assessed quantity stays open until the claim is
   *  approved and the certified one until it is certified. */
  claimStatus?: string;
}

// The payer assesses and certifies after the claim is sent; a draft edits what is submitted.
const ASSESS_OPEN = new Set(['submitted']);
const CERTIFY_OPEN = new Set(['submitted', 'approved']);

export function ProgressClaimLineTable({
  claimId,
  lines,
  currency,
  editable,
  isLoading = false,
  contractLines,
  claimStatus,
}: ProgressClaimLineTableProps) {
  const { t } = useTranslation();
  const [adding, setAdding] = useState(false);
  // Build a lookup map so claim lines can show the contract line description
  // instead of a truncated UUID (OC-30).
  const clMap = new Map<string, ContractLine>();
  if (contractLines) {
    for (const cl of contractLines) clMap.set(cl.id, cl);
  }
  // A claim carries one line per schedule-of-values line, so what is already
  // billed here cannot be picked again; edit that row instead.
  const pickable = (contractLines ?? []).filter(
    (cl) => !lines.some((l) => l.contract_line_id === cl.id),
  );
  const status = claimStatus ?? (editable ? 'draft' : '');
  const canAssess = ASSESS_OPEN.has(status);
  const canCertify = CERTIFY_OPEN.has(status);
  const rowEditable = editable || canAssess || canCertify;

  if (isLoading) {
    return (
      <p className="py-4 text-sm text-content-tertiary">
        {t('common.loading', { defaultValue: 'Loading…' })}
      </p>
    );
  }

  if (lines.length === 0 && !adding) {
    return (
      <>
        <EmptyState
          icon={<Receipt size={20} />}
          title={t('contracts.claim_no_lines', { defaultValue: 'No claim lines yet' })}
          description={t('contracts.claim_no_lines_desc', {
            defaultValue:
              'Populate this claim from progress observations to bill completed work.',
          })}
        />
        {/* Populating needs the schedule of values tied to bid positions and
            observations from site. A contract written by hand has neither, and
            without this its claim could never be billed at all. */}
        {editable && pickable.length > 0 && (
          <div className="mt-2 flex justify-center">
            <Button
              size="sm"
              variant="secondary"
              icon={<Plus size={12} />}
              onClick={() => setAdding(true)}
              data-testid="claim-add-line"
            >
              {t('contracts.claim_add_line', { defaultValue: 'Add a line by hand' })}
            </Button>
          </div>
        )}
        {editable && pickable.length === 0 && (
          <p className="mt-2 text-center text-xs text-content-tertiary">
            {t('contracts.claim_no_sov', {
              defaultValue:
                'There is nothing to bill yet: the contract has no schedule of values. Add its lines on the contract first.',
            })}
          </p>
        )}
      </>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full" data-testid="claim-line-table">
        <thead>
          <tr>
            <th>
              {t('contracts.line', { defaultValue: 'Line' })}
            </th>
            <th className="text-right">
              {t('commercial_control.qty_submitted', { defaultValue: 'Submitted qty' })}
            </th>
            <th className="text-right">
              {t('commercial_control.qty_assessed', { defaultValue: 'Assessed qty' })}
            </th>
            <th className="text-right">
              {t('commercial_control.qty_certified', { defaultValue: 'Certified qty' })}
            </th>
            <th className="text-right">
              {t('contracts.pct_complete', { defaultValue: '% complete' })}
            </th>
            <th className="text-right">
              {t('contracts.period_value', { defaultValue: 'Period value' })}
            </th>
            <th className="text-right">
              {t('contracts.materials_stored', { defaultValue: 'Materials stored' })}
            </th>
            {rowEditable && <th className="text-right" />}
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <ClaimLineRow
              key={line.id}
              claimId={claimId}
              line={line}
              currency={currency}
              editable={editable}
              canAssess={canAssess}
              canCertify={canCertify}
              clMap={clMap}
            />
          ))}
        </tbody>
        {editable && (adding || pickable.length > 0) && (
          <tfoot>
            {adding ? (
              <ClaimLineAddRow
                claimId={claimId}
                pickable={pickable}
                currency={currency}
                onDone={() => setAdding(false)}
              />
            ) : (
              <tr>
                <td colSpan={8} className="pt-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Plus size={12} />}
                    onClick={() => setAdding(true)}
                    data-testid="claim-add-line"
                  >
                    {t('contracts.claim_add_line', { defaultValue: 'Add a line by hand' })}
                  </Button>
                </td>
              </tr>
            )}
          </tfoot>
        )}
      </table>
    </div>
  );
}

/**
 * Bill one schedule-of-values line on this claim, by hand.
 *
 * The percent and the money are both asked for because neither follows from
 * the other here: a line can be half done and billed at a rate agreed later.
 * What is billed to date and column D of the G703 are worked out by the
 * server from the claims before this one, so they are not on this form.
 */
function ClaimLineAddRow({
  claimId,
  pickable,
  currency,
  onDone,
}: {
  claimId: string;
  pickable: ContractLine[];
  currency: string;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [lineId, setLineId] = useState('');
  const [pct, setPct] = useState('');
  const [value, setValue] = useState('');
  const [stored, setStored] = useState('');
  // What earlier claims billed is worked out by the server, so this counts
  // only what is typed here; the submission check counts the rest.
  const over = overScheduled(pickable.find((cl) => cl.id === lineId), 0, pct, value, stored);

  const createMut = useMutation({
    mutationFn: () =>
      createClaimLine({
        progress_claim_id: claimId,
        contract_line_id: lineId,
        period_completed_pct: Number(pct) || 0,
        period_completed_value: value.trim() || '0',
        materials_stored_value: stored.trim() || '0',
      }),
    onSuccess: () => {
      invalidateClaimAfterLineWrite(qc, claimId);
      addToast({
        type: 'success',
        title: t('contracts.claim_line_saved', { defaultValue: 'Line saved' }),
      });
      onDone();
    },
    onError: (err) =>
      addToast({ type: 'error', title: billingModeErrorMessage(t, err) ?? getErrorMessage(err) }),
  });

  return (
    <tr className="border-t border-border-light">
      <td className="px-3 py-2">
        <select
          value={lineId}
          onChange={(e) => setLineId(e.target.value)}
          className="oe-select w-full"
          aria-label={t('contracts.line', { defaultValue: 'Line' })}
        >
          <option value="">
            — {t('common.select', { defaultValue: 'Select' })} —
          </option>
          {pickable.map((cl) => (
            <option key={cl.id} value={cl.id}>
              {[cl.code, cl.description].filter(Boolean).join(' — ') || cl.id.slice(0, 8)}
            </option>
          ))}
        </select>
      </td>
      <td className="px-3 py-2" colSpan={3} />
      <td className="px-3 py-2">
        <input
          type="number"
          min={0}
          max={100}
          step="0.01"
          value={pct}
          onChange={(e) => setPct(e.target.value)}
          className={inputCls}
          aria-label={t('contracts.pct_complete', { defaultValue: '% complete' })}
        />
      </td>
      <td className="px-3 py-2">
        <input
          type="number"
          min={0}
          step="0.01"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className={inputCls}
          aria-label={t('contracts.period_value', { defaultValue: 'Period value' })}
        />
      </td>
      <td className="px-3 py-2 text-right">
        <StoredMaterialsField value={stored} onChange={setStored} over={over} currency={currency} />
      </td>
      <td className="px-3 py-2 text-right">
        <div className="flex justify-end gap-1">
          <Button
            size="sm"
            variant="primary"
            icon={<Check size={12} />}
            onClick={() => createMut.mutate()}
            loading={createMut.isPending}
            disabled={!lineId || !validStored(stored)}
          >
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<X size={12} />}
            onClick={onDone}
            disabled={createMut.isPending}
          >
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
        </div>
      </td>
    </tr>
  );
}

function ClaimLineRow({
  claimId,
  line,
  currency,
  editable,
  canAssess,
  canCertify,
  clMap,
}: {
  claimId: string;
  line: ProgressClaimLine;
  currency: string;
  editable: boolean;
  canAssess: boolean;
  canCertify: boolean;
  clMap: Map<string, ContractLine>;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [editing, setEditing] = useState(false);
  const [pct, setPct] = useState(String(toNum(line.period_completed_pct)));
  const [value, setValue] = useState(String(toNum(line.period_completed_value)));
  const [stored, setStored] = useState(String(toNum(line.materials_stored_value)));
  const [qty, setQty] = useState(String(toNum(line.period_completed_qty)));
  const [assessed, setAssessed] = useState(recordedQty(line, 'assessed'));
  const [certified, setCertified] = useState(recordedQty(line, 'certified'));

  const saveMut = useMutation({
    mutationFn: async () => {
      let saved: ProgressClaimLine | undefined;
      if (editable) {
        saved = await updateClaimLine(line.id, {
          period_completed_qty: qty.trim() || '0',
          period_completed_pct: Number(pct) || 0,
          period_completed_value: value.trim() || '0',
          materials_stored_value: stored.trim() || '0',
          // cumulative_completed_value is cumulative-to-date and is recomputed
          // server-side from prior non-rejected periods; the client must not
          // author it (sending the period value here corrupted earned-value and
          // the AIA 'previous' column).
        });
      }
      const quantities: { assessed_qty?: string; certified_qty?: string } = {};
      // An empty box is a line nobody valued yet, and stays that way: only a
      // typed zero says zero.
      if (canAssess && assessed.trim()) quantities.assessed_qty = assessed.trim();
      if (canCertify && certified.trim()) quantities.certified_qty = certified.trim();
      if (Object.keys(quantities).length > 0) saved = await updateClaimLineQuantities(line.id, quantities);
      return saved;
    },
    onSuccess: () => {
      // The line is not the only thing that moved: the claim's stored gross,
      // retention and net follow its lines, and so do the G702 face and the
      // register's row. Re-read them rather than keep what is on screen.
      invalidateClaimAfterLineWrite(qc, claimId);
      addToast({
        type: 'success',
        title: t('contracts.claim_line_saved', { defaultValue: 'Line saved' }),
      });
      setEditing(false);
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const startEdit = () => {
    setPct(String(toNum(line.period_completed_pct)));
    setValue(String(toNum(line.period_completed_value)));
    setStored(String(toNum(line.materials_stored_value)));
    setQty(String(toNum(line.period_completed_qty)));
    setAssessed(recordedQty(line, 'assessed'));
    setCertified(recordedQty(line, 'certified'));
    setEditing(true);
  };
  const rowEditable = editable || canAssess || canCertify;
  const prior =
    line.prior_completed_value ??
    toNum(line.cumulative_completed_value) - toNum(line.period_completed_value);
  // A percent edited on its own is what the server bills, not the old value.
  const percentLeads =
    Number(pct) !== toNum(line.period_completed_pct) && Number(value) === toNum(line.period_completed_value);
  const over = overScheduled(
    clMap.get(line.contract_line_id),
    toNum(prior),
    pct,
    percentLeads ? '' : value,
    stored,
  );
  const findings = line.findings ?? [];
  const qtyInput = (val: string, set: (v: string) => void, label: string) => (
    <input
      type="text"
      inputMode="decimal"
      value={val}
      onChange={(e) => set(e.target.value)}
      className={inputCls}
      aria-label={label}
    />
  );
  const qtyText = (v: number | string | undefined) => toNum(v).toLocaleString(getIntlLocale());
  const stageText = (recorded: boolean | undefined, v: number | string | undefined) =>
    recorded === false ? (
      <span className="text-xs text-content-tertiary">
        {t('valuation_grid.not_recorded', { defaultValue: 'not recorded' })}
      </span>
    ) : (
      qtyText(v)
    );

  return (
    <tr className="border-t border-border-light hover:bg-surface-secondary">
      <td className="px-3 py-2 font-mono text-xs text-content-secondary">
        {clMap.get(line.contract_line_id)?.description || clMap.get(line.contract_line_id)?.code || line.contract_line_id.slice(0, 8)}
        {findings.length > 0 && (
          <span className="ml-1 inline-flex align-middle" title={findings.map((f) => f.message).join(' ')}>
            <AlertTriangle size={12} className="text-semantic-warning" />
          </span>
        )}
      </td>
      <td className="px-3 py-2 text-right text-content-secondary">
        {editing && editable
          ? qtyInput(qty, setQty, t('commercial_control.qty_submitted', { defaultValue: 'Submitted qty' }))
          : qtyText(line.submitted_qty ?? line.period_completed_qty)}
      </td>
      <td className="px-3 py-2 text-right text-content-secondary">
        {editing && canAssess
          ? qtyInput(assessed, setAssessed, t('commercial_control.qty_assessed', { defaultValue: 'Assessed qty' }))
          : stageText(line.assessed_recorded, line.assessed_qty)}
      </td>
      <td className="px-3 py-2 text-right text-content-secondary">
        {editing && canCertify
          ? qtyInput(certified, setCertified, t('commercial_control.qty_certified', { defaultValue: 'Certified qty' }))
          : stageText(line.certified_recorded, line.certified_qty)}
      </td>
      <td className="px-3 py-2 text-right">
        {editing && editable ? (
          <input
            type="number"
            min={0}
            max={100}
            step="0.01"
            value={pct}
            onChange={(e) => setPct(e.target.value)}
            className={inputCls}
            aria-label={t('contracts.pct_complete', { defaultValue: '% complete' })}
          />
        ) : (
          fmtPercent(toNum(line.period_completed_pct), 2)
        )}
      </td>
      <td className="px-3 py-2 text-right font-medium">
        {editing && editable ? (
          <input
            type="number"
            min={0}
            step="0.01"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            className={inputCls}
            aria-label={t('contracts.period_value', { defaultValue: 'Period value' })}
          />
        ) : (
          <MoneyDisplay
            amount={toNum(line.period_completed_value)}
            currency={currency || undefined}
          />
        )}
        <SubmittedFigure amount={line.submitted_value} currency={currency} />
      </td>
      <td className="px-3 py-2 text-right">
        {editing && editable ? (
          <StoredMaterialsField value={stored} onChange={setStored} over={over} currency={currency} />
        ) : (
          <MoneyDisplay
            amount={toNum(line.materials_stored_value)}
            currency={currency || undefined}
          />
        )}
      </td>
      {rowEditable && (
        <td className="px-3 py-2 text-right">
          {editing ? (
            <div className="flex justify-end gap-1">
              <Button
                size="sm"
                variant="primary"
                icon={<Check size={12} />}
                onClick={() => saveMut.mutate()}
                loading={saveMut.isPending}
                disabled={editable && !validStored(stored)}
              >
                {t('common.save', { defaultValue: 'Save' })}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<X size={12} />}
                onClick={() => setEditing(false)}
                disabled={saveMut.isPending}
              >
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </Button>
            </div>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              icon={<Pencil size={12} />}
              onClick={startEdit}
            >
              {editable
                ? t('common.edit', { defaultValue: 'Edit' })
                : t('commercial_control.record_valuation', { defaultValue: 'Record valuation' })}
            </Button>
          )}
        </td>
      )}
    </tr>
  );
}
