// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Record a draft change order that was already approved outside the platform.
 *
 * The server owns every rule (dates, party, evidence, certified periods) and
 * answers in the reader's language. When the original date falls in a certified
 * or closed period it answers 409 with the periods; the dialog then shows that
 * warning and asks for an explicit confirmation before it sends again.
 */
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, FileText, Upload, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { WideModal, WideModalSection, WideModalField } from '@/shared/ui/WideModal';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import { ApiError, getErrorMessage } from '@/shared/lib/api';
import { todayLocalISO } from '@/shared/lib/dates';
import { useToastStore } from '@/stores/useToastStore';
import { fetchDocuments, uploadDocument } from '@/features/documents/api';
import { closedPeriodWarning, recordExternalApproval, type ClosedPeriodWarning } from './api';

export function RecordExternalApprovalDialog({
  orderId,
  projectId,
  boqs,
  onClose,
}: {
  orderId: string;
  projectId: string;
  /** The unlocked bills of the project; the scope needs a named one when there are several. */
  boqs: Array<{ id: string; name: string }>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const fileRef = useRef<HTMLInputElement>(null);
  const [approvedOn, setApprovedOn] = useState('');
  const [effectiveOn, setEffectiveOn] = useState('');
  const [party, setParty] = useState('');
  const [reference, setReference] = useState('');
  const [documents, setDocuments] = useState<Array<{ id: string; name: string }>>([]);
  const [noEvidenceReason, setNoEvidenceReason] = useState('');
  const [boqId, setBoqId] = useState('');
  const [warning, setWarning] = useState<ClosedPeriodWarning | null>(null);
  const [confirmed, setConfirmed] = useState(false);

  const { data: register } = useQuery({
    queryKey: ['documents', projectId, 'external-approval'],
    queryFn: () => fetchDocuments(projectId, { limit: 100 }),
  });
  const choices = (register?.items ?? []).filter((d) => !documents.some((x) => x.id === d.id));
  const attach = (doc: { id: string; name: string }) =>
    setDocuments((prev) => (prev.some((x) => x.id === doc.id) ? prev : [...prev, { id: doc.id, name: doc.name }]));

  const fail = (err: unknown) =>
    addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(err) });

  const uploadMut = useMutation({
    mutationFn: (file: File) => uploadDocument(projectId, file, 'other'),
    onSuccess: attach,
    onError: fail,
  });

  const recordMut = useMutation({
    mutationFn: () =>
      recordExternalApproval(orderId, {
        approved_on: approvedOn || null,
        effective_on: effectiveOn || null,
        party,
        reference,
        evidence_document_ids: documents.map((d) => d.id),
        no_evidence_reason: documents.length ? '' : noEvidenceReason,
        confirm_closed_period: confirmed,
        boq_id: boqId || null,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['changeorder', orderId] });
      queryClient.invalidateQueries({ queryKey: ['changeorders'] });
      queryClient.invalidateQueries({ queryKey: ['changeorders-summary'] });
      queryClient.invalidateQueries({ queryKey: ['contracts'] });
      queryClient.invalidateQueries({ queryKey: ['schedule', 'approved-changes'] });
      addToast({ type: 'success', title: t('changeorders.external_done', { defaultValue: 'Outside approval recorded' }) });
      onClose();
    },
    onError: (err: unknown) => {
      const closed = err instanceof ApiError && err.status === 409 ? closedPeriodWarning(err.body) : null;
      if (closed) setWarning(closed);
      else fail(err);
    },
  });

  const busy = recordMut.isPending || uploadMut.isPending;
  const incomplete =
    !approvedOn ||
    !party.trim() ||
    (documents.length === 0 && !noEvidenceReason.trim()) ||
    (boqs.length > 1 && !boqId) ||
    (warning !== null && !confirmed);
  const evidenceHint = t('changeorders.external_evidence_hint', {
    defaultValue: 'Attach at least one evidence document or write why there is none.',
  });

  return (
    <WideModal
      open
      onClose={onClose}
      title={t('changeorders.external_action', { defaultValue: 'Record as approved outside' })}
      subtitle={t('changeorders.external_intro', {
        defaultValue:
          'For a change approved before it was entered here. It keeps its original date and is shown as approved outside. The amount is added once to the contract sum and the budget, so do not record a change your opening figures already include.',
      })}
      size="lg"
      busy={busy}
      testId="co-external-dialog"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" onClick={() => recordMut.mutate()} disabled={busy || incomplete}>
            {t('changeorders.external_action', { defaultValue: 'Record as approved outside' })}
          </Button>
        </>
      }
    >
      <WideModalSection columns={2}>
        <WideModalField
          label={t('changeorders.external_approved_on', { defaultValue: 'Original approval date' })}
          required
          htmlFor="co-ext-approved"
        >
          <input
            id="co-ext-approved"
            type="date"
            max={todayLocalISO()}
            value={approvedOn}
            onChange={(e) => {
              setApprovedOn(e.target.value);
              // The warning named the periods of the previous date.
              setWarning(null);
              setConfirmed(false);
            }}
            className="oe-input-lg w-full"
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.external_effective_on', { defaultValue: 'Effective date' })}
          htmlFor="co-ext-effective"
        >
          <input
            id="co-ext-effective"
            type="date"
            value={effectiveOn}
            onChange={(e) => setEffectiveOn(e.target.value)}
            className="oe-input-lg w-full"
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.external_party', { defaultValue: 'Approved by (person or authority)' })}
          required
          htmlFor="co-ext-party"
        >
          <input
            id="co-ext-party"
            value={party}
            maxLength={255}
            onChange={(e) => setParty(e.target.value)}
            className="oe-input-lg w-full"
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.external_reference', { defaultValue: 'External reference' })}
          htmlFor="co-ext-reference"
        >
          <input
            id="co-ext-reference"
            value={reference}
            maxLength={255}
            onChange={(e) => setReference(e.target.value)}
            className="oe-input-lg w-full"
          />
        </WideModalField>
        <WideModalField
          label={t('changeorders.external_evidence', { defaultValue: 'Evidence documents' })}
          hint={evidenceHint}
          span={2}
          htmlFor="co-ext-document"
        >
          {documents.length > 0 && (
            <ul className="mb-2 space-y-1">
              {documents.map((d) => (
                <li key={d.id} className="flex items-center gap-2 text-sm text-content-primary">
                  <FileText size={14} className="shrink-0 text-content-tertiary" />
                  <span className="min-w-0 flex-1 truncate">{d.name}</span>
                  <button
                    type="button"
                    onClick={() => setDocuments((prev) => prev.filter((x) => x.id !== d.id))}
                    className="p-1 text-content-tertiary hover:text-semantic-error"
                    aria-label={`${t('common.remove', { defaultValue: 'Remove' })}: ${d.name}`}
                  >
                    <X size={14} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <select
              id="co-ext-document"
              value=""
              onChange={(e) => {
                const doc = choices.find((d) => d.id === e.target.value);
                if (doc) attach(doc);
              }}
              className="oe-select-lg min-w-0 flex-1"
            >
              <option value="">
                {t('changeorders.external_choose', { defaultValue: 'Choose an uploaded document' })}
              </option>
              {choices.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => fileRef.current?.click()}>
              <Upload size={14} className="me-1.5" />
              {t('changeorders.external_upload', { defaultValue: 'Upload a document' })}
            </Button>
            <input
              ref={fileRef}
              type="file"
              className="hidden"
              data-testid="co-ext-file"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (file) uploadMut.mutate(file);
              }}
            />
          </div>
          {register && <TruncationNotice page={register} className="mt-1.5" />}
        </WideModalField>
        {documents.length === 0 && (
          <WideModalField
            label={t('changeorders.external_no_evidence', { defaultValue: 'Reason why there is no document' })}
            hint={t('changeorders.external_own_order', {
              defaultValue:
                'Without an evidence document, this must be recorded by someone other than the person who created or submitted the change order. If the creator is unknown, a document is required.',
            })}
            span={2}
            htmlFor="co-ext-no-evidence"
          >
            <textarea
              id="co-ext-no-evidence"
              value={noEvidenceReason}
              maxLength={2000}
              rows={2}
              onChange={(e) => setNoEvidenceReason(e.target.value)}
              className="oe-textarea w-full resize-none"
            />
          </WideModalField>
        )}
        {boqs.length > 1 && (
          <WideModalField
            label={t('changeorders.approve_boq_label', {
              defaultValue: 'Bill of quantities to receive the approved scope',
            })}
            required
            span={2}
            htmlFor="co-ext-boq"
          >
            <select
              id="co-ext-boq"
              value={boqId}
              onChange={(e) => setBoqId(e.target.value)}
              className="oe-select-lg w-full"
            >
              <option value="">{t('common.select_boq', { defaultValue: 'Select BOQ...' })}</option>
              {boqs.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          </WideModalField>
        )}
      </WideModalSection>
      {warning && (
        <div
          role="alert"
          data-testid="co-ext-period-warning"
          className="mt-4 rounded-lg border border-semantic-warning/30 bg-semantic-warning/5 p-3 text-sm text-content-primary"
        >
          <p className="flex items-start gap-2 font-medium">
            <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-warning" />
            <span>{warning.message}</span>
          </p>
          <p className="mt-1 text-content-secondary">{warning.suggestion}</p>
          <label className="mt-2 flex items-start gap-2">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
              className="mt-0.5"
            />
            <span>
              {t('changeorders.external_confirm', {
                defaultValue: 'I have checked this. Record it with the original date anyway.',
              })}
            </span>
          </label>
        </div>
      )}
    </WideModal>
  );
}
