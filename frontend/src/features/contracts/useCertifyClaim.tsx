// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Certifying a claim rests on the quantities somebody certified. When none are
// recorded the server refuses and names the choices that would settle it; this
// asks for one of them, so the certifier decides once and in words.

import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation } from '@tanstack/react-query';

import { Button } from '@/shared/ui';
import { WideModal } from '@/shared/ui/WideModal';
import { ApiError } from '@/shared/lib/api';
import { certifyClaim, type CertifyBasis } from './api';
import { apiErrorCode } from './billingModeErrors';

interface OpenValuation {
  messages: string[];
  choices: string[];
}

/** The refusal over an open valuation, or null for any other error. */
export function openValuationOf(err: unknown): OpenValuation | null {
  if (apiErrorCode(err) !== 'certified_valuation_open' || !(err instanceof ApiError)) return null;
  const detail = (err.body as { detail: { findings?: { message: string }[]; choices?: string[] } }).detail;
  return { messages: (detail.findings ?? []).map((f) => f.message), choices: detail.choices ?? [] };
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
  const mutation = useMutation({
    mutationFn: (basis: CertifyBasis | undefined) => certifyClaim(claimId, basis),
    onSuccess: () => {
      setOpen(null);
      onCertified();
    },
    onError: (err) => {
      const valuation = openValuationOf(err);
      setOpen(valuation);
      if (!valuation) onError(err);
    },
  });

  const dialog = open && (
    <WideModal
      open
      onClose={() => setOpen(null)}
      size="md"
      busy={mutation.isPending}
      testId="certify-basis-dialog"
      title={t('contracts.certify_basis.title', { defaultValue: 'What are you certifying?' })}
      footer={
        <>
          {open.choices.length === 0 && (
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
            <Button variant="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate('amount')}>
              {t('contracts.certify_basis.amount', { defaultValue: 'Certify by amount only' })}
            </Button>
          )}
          {open.choices.includes('submitted_quantities') && (
            <Button
              variant="primary"
              loading={mutation.isPending}
              onClick={() => mutation.mutate('submitted_quantities')}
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
    </WideModal>
  );

  return { certify: () => mutation.mutate(undefined), isPending: mutation.isPending, dialog };
}
