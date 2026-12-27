// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Certifying a claim rests on the quantities somebody certified. When none are
// recorded the server refuses and names the choices that would settle it; this
// asks for one of them, so the certifier decides once and in words. Quantities
// certified below the submitted ones certify less: the dialog then shows what
// was submitted, what will be certified and the difference, and asks why.

import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation } from '@tanstack/react-query';

import { Button } from '@/shared/ui';
import { WideModal } from '@/shared/ui/WideModal';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { ApiError } from '@/shared/lib/api';
import { getIntlLocale } from '@/shared/lib/formatters';
import { certifyClaim, type CertifyBasis, type ClaimReduction } from './api';
import { apiErrorCode } from './billingModeErrors';

interface OpenValuation {
  messages: string[];
  choices: string[];
  reduction?: ClaimReduction;
}

/** The refusal over an open valuation, or null for any other error. */
export function openValuationOf(err: unknown): OpenValuation | null {
  if (apiErrorCode(err) !== 'certified_valuation_open' || !(err instanceof ApiError)) return null;
  const detail = (err.body as { detail: OpenDetail }).detail;
  return {
    messages: (detail.findings ?? []).map((f) => f.message),
    choices: detail.choices ?? [],
    reduction: detail.reduction,
  };
}

interface OpenDetail {
  findings?: { message: string }[];
  choices?: string[];
  reduction?: ClaimReduction;
}

function ReductionTable({ reduction }: { reduction: ClaimReduction }) {
  const { t } = useTranslation();
  const money = (amount: string) => <MoneyDisplay amount={Number(amount)} currency={reduction.currency} />;
  const qty = (value: string, unit: string) =>
    value && `${Number(value).toLocaleString(getIntlLocale(), { maximumFractionDigits: 4 })} ${unit}`.trim();
  const totals = [
    ['gross_amount', t('contracts.gross', { defaultValue: 'Gross' })],
    ['retention_amount', t('contracts.retention', { defaultValue: 'Retention' })],
    ['net_due', t('contracts.net_due', { defaultValue: 'Net due' })],
  ] as const;
  return (
    <div className="overflow-x-auto">
      <table className="oe-table w-full" data-testid="certify-reduction-table">
        <thead>
          <tr>
            <th>{t('contracts.line', { defaultValue: 'Line' })}</th>
            <th className="text-right">{t('valuation_grid.stage_submitted', { defaultValue: 'Submitted' })}</th>
            <th className="text-right">{t('valuation_grid.stage_certified', { defaultValue: 'Certified' })}</th>
            <th className="text-right">{t('contracts.certify_basis.difference', { defaultValue: 'Difference' })}</th>
          </tr>
        </thead>
        <tbody>
          {reduction.lines.map((line) => (
            <tr key={line.line_id}>
              <td>{line.label}</td>
              <td className="text-right">
                {money(line.submitted)}
                <div className="text-xs text-content-tertiary">{qty(line.submitted_qty, line.unit)}</div>
              </td>
              <td className="text-right">
                {money(line.certified)}
                <div className="text-xs text-content-tertiary">{qty(line.certified_qty, line.unit)}</div>
              </td>
              <td className="text-right">{money(line.difference)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          {totals.map(([key, label]) => (
            <tr key={key} className={key === 'net_due' ? 'font-semibold' : undefined}>
              <td>{label}</td>
              <td className="text-right">{money(reduction.totals[key].submitted)}</td>
              <td className="text-right">{money(reduction.totals[key].certified)}</td>
              <td className="text-right">{money(reduction.totals[key].difference)}</td>
            </tr>
          ))}
        </tfoot>
      </table>
    </div>
  );
}

export function useCertifyClaim({
  claimId,
  onCertified,
  onError,
  onReject,
}: {
  claimId: string;
  onCertified: () => void;
  /** Every refusal except the one the dialog answers. */
  onError: (err: unknown) => void;
  onReject: () => void;
}): { certify: () => void; isPending: boolean; dialog: ReactNode } {
  const { t } = useTranslation();
  const [open, setOpen] = useState<OpenValuation | null>(null);
  const [reason, setReason] = useState('');
  const mutation = useMutation({
    mutationFn: ({ basis, why }: { basis?: CertifyBasis; why?: string }) => certifyClaim(claimId, basis, why),
    onSuccess: () => {
      setOpen(null);
      onCertified();
    },
    onError: (err) => {
      const valuation = openValuationOf(err);
      // The dialog and the typed reason stay, so the certifier can try again.
      if (valuation) setOpen(valuation);
      else onError(err);
    },
  });

  const reduction = open?.reduction;
  const dialog = open && (
    <WideModal
      open
      onClose={() => setOpen(null)}
      size={reduction ? 'lg' : 'md'}
      busy={mutation.isPending}
      testId="certify-basis-dialog"
      title={
        reduction
          ? t('contracts.certify_basis.reduce', { defaultValue: 'Certify the reduced amount' })
          : t('contracts.certify_basis.title', { defaultValue: 'What are you certifying?' })
      }
      footer={
        <>
          {reduction && (
            <Button
              variant="primary"
              disabled={!reason.trim()}
              loading={mutation.isPending}
              onClick={() => mutation.mutate({ basis: reduction.basis, why: reason.trim() })}
            >
              {t('contracts.certify_basis.reduce', { defaultValue: 'Certify the reduced amount' })}
            </Button>
          )}
          {open.choices.length === 0 && !reduction && (
            <Button
              variant="secondary"
              onClick={() => {
                setOpen(null);
                onReject();
              }}
            >
              {t('contracts.reject', { defaultValue: 'Reject' })}
            </Button>
          )}
          {open.choices.includes('amount') && (
            <Button variant="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate({ basis: 'amount' })}>
              {t('contracts.certify_basis.amount', { defaultValue: 'Certify by amount only' })}
            </Button>
          )}
          {open.choices.includes('submitted_quantities') && (
            <Button
              variant="primary"
              loading={mutation.isPending}
              onClick={() => mutation.mutate({ basis: 'submitted_quantities' })}
            >
              {t('contracts.certify_basis.accept', { defaultValue: 'Certify the submitted quantities' })}
            </Button>
          )}
        </>
      }
    >
      <ul className="space-y-2 text-sm text-content-secondary">
        {open.messages.map((message) => (
          <li key={message}>{message}</li>
        ))}
      </ul>
      {reduction && (
        <div className="mt-4 space-y-4">
          <ReductionTable reduction={reduction} />
          <label className="block text-sm font-medium">
            {t('contracts.certify_basis.reason', { defaultValue: 'Reason for the reduction' })}
            <textarea
              required
              rows={3}
              maxLength={2000}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="oe-input mt-1 w-full"
            />
          </label>
        </div>
      )}
    </WideModal>
  );

  const certify = () => {
    setReason('');
    mutation.mutate({});
  };

  return { certify, isPending: mutation.isPending, dialog };
}
