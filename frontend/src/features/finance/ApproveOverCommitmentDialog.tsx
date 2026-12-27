// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '@/shared/lib/api';
import { Button } from '@/shared/ui/Button';
import { WideModal } from '@/shared/ui/WideModal';

/** The refusal text when the server says an approver may accept it with a reason, otherwise null. */
export function overridableRefusal(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const detail = (error.body as { detail?: { override_allowed?: boolean; message?: string } } | null)?.detail;
  return detail?.override_allowed ? (detail.message ?? error.message) : null;
}

/** Approves an invoice above its order or subcontract. The reason is required and stays on the invoice. */
export function ApproveOverCommitmentDialog({
  refusal,
  pending,
  onApprove,
  onClose,
}: {
  refusal: string;
  pending: boolean;
  onApprove: (reason: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [reason, setReason] = useState('');
  const label = t('finance.approve_over_reason', { defaultValue: 'Reason for accepting the overrun' });
  return (
    <WideModal
      open
      size="sm"
      onClose={onClose}
      title={t('finance.approve_over_title', { defaultValue: 'Approve above the order value?' })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            disabled={!reason.trim()}
            loading={pending}
            onClick={() => onApprove(reason.trim())}
            data-testid="approve-over-submit"
          >
            {t('finance.approve_with_reason', { defaultValue: 'Approve with reason' })}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <p role="alert" className="text-semantic-error">
          {refusal}
        </p>
        <label className="block">
          <span className="mb-1 block text-content-secondary">{label}</span>
          <textarea
            className="oe-input w-full"
            rows={3}
            maxLength={2000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            data-testid="approve-over-reason"
          />
        </label>
      </div>
    </WideModal>
  );
}
