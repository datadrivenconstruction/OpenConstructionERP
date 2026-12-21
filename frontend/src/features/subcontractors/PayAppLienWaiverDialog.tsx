// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Lien waiver of one pay application: whether payment is held, the waiver to ask for (on the
// form the project's state prescribes, when one is), the waivers already filed, and the upload.
// The state and its form come from the backend request; outside a state that prescribes a form
// the request is the neutral waiver and any written waiver counts.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Upload } from 'lucide-react';

import { Button } from '@/shared/ui';
import { WideModal, WideModalSection } from '@/shared/ui/WideModal';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { API_BASE, getAuthToken } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import {
  getLienWaiverRequest,
  getPaymentReleaseCheck,
  listPayAppLienWaivers,
  type PaymentApplication,
} from './api';

const TYPES = ['conditional_partial', 'unconditional_partial', 'conditional_final', 'unconditional_final'] as const;

export function PayAppLienWaiverDialog({ payment, onClose }: { payment: PaymentApplication; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [type, setType] = useState<string>(TYPES[0]);
  const [through, setThrough] = useState(payment.period_end ?? '');
  const [amount, setAmount] = useState(String(payment.net_amount));
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);

  const check = useQuery({
    queryKey: ['subcontractors', 'releaseCheck', payment.id],
    queryFn: () => getPaymentReleaseCheck(payment.id),
  });
  const request = useQuery({
    queryKey: ['subcontractors', 'lienWaiverRequest', payment.id, type],
    queryFn: () => getLienWaiverRequest(payment.id, type),
  });
  const filed = useQuery({
    queryKey: ['subcontractors', 'payAppLienWaivers', payment.id],
    queryFn: () => listPayAppLienWaivers(payment.id),
  });

  const upload = async () => {
    const subId = request.data?.subcontractor_id;
    if (!file || !subId) return;
    setBusy(true);
    try {
      const form = new FormData();
      form.append('waiver_type', type);
      form.append('payment_application_id', payment.id);
      form.append('amount', amount || '0');
      form.append('currency', payment.currency);
      if (through) form.append('through_date', through);
      form.append('file', file);
      const token = getAuthToken();
      const resp = await fetch(`${API_BASE}/v1/subcontractors/subcontractors/${subId}/lien-waivers/upload`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        body: form,
      });
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try {
          const j = await resp.json();
          detail = typeof j.detail === 'string' ? j.detail : (j.detail?.message ?? detail);
        } catch {
          /* keep the status text */
        }
        addToast({ type: 'error', title: t('subcontractors.upload_failed', { defaultValue: 'Upload failed' }), message: detail });
        return;
      }
      addToast({ type: 'success', title: t('subcontractors.lien_waiver.uploaded', { defaultValue: 'Lien waiver uploaded' }) });
      setFile(null);
      qc.invalidateQueries({ queryKey: ['subcontractors', 'releaseCheck', payment.id] });
      qc.invalidateQueries({ queryKey: ['subcontractors', 'payAppLienWaivers', payment.id] });
      qc.invalidateQueries({ queryKey: ['subcontractors', 'lien-waivers', subId] });
    } finally {
      setBusy(false);
    }
  };

  const c = check.data;
  const r = request.data;
  const reasonText = (code: string) =>
    code === 'waiver_amount_mismatch'
      ? t('subcontractors.lien_waiver.reason_short', { defaultValue: 'The waiver on file covers less than the net amount.' })
      : t('subcontractors.lien_waiver.reason_missing', { defaultValue: 'No lien waiver is on file.' });

  return (
    <WideModal
      open
      onClose={onClose}
      size="lg"
      title={`${t('subcontractors.lien_waiver.title', { defaultValue: 'Lien waiver' })} ${payment.application_number}`}
      testId="lien-waiver-dialog"
      footer={
        <Button variant="ghost" onClick={onClose}>
          {t('common.close', { defaultValue: 'Close' })}
        </Button>
      }
    >
      <WideModalSection title={t('subcontractors.lien_waiver.status', { defaultValue: 'Payment release' })} columns={1}>
        {c && c.blocked && (
          <div className="rounded-md border border-semantic-warning p-2 text-sm" role="alert" data-testid="lien-waiver-blocked">
            <div className="font-medium">
              {t('subcontractors.lien_waiver.blocked', {
                defaultValue: 'Release is blocked until a signed lien waiver covering the net amount is received.',
              })}
            </div>
            <ul className="list-disc pl-5">
              {c.reasons.map((code) => (
                <li key={code}>{reasonText(code)}</li>
              ))}
            </ul>
          </div>
        )}
        {c && !c.blocked && (
          <p className="text-sm" data-testid="lien-waiver-clear">
            {c.waiver_required
              ? t('subcontractors.lien_waiver.clear', { defaultValue: 'A lien waiver covering the net amount is on file.' })
              : t('subcontractors.lien_waiver.not_required', { defaultValue: 'The agreement does not require a lien waiver.' })}
          </p>
        )}
      </WideModalSection>

      <WideModalSection title={t('subcontractors.lien_waiver.request', { defaultValue: 'Waiver to request' })} columns={1}>
        <label className="text-sm">
          {t('subcontractors.lien_waiver.type', { defaultValue: 'Waiver type' })}
          <select
            className="ml-2 rounded border border-border-light px-2 py-1"
            value={type}
            onChange={(e) => setType(e.target.value)}
            data-testid="lien-waiver-type"
          >
            {TYPES.map((w) => (
              <option key={w} value={w}>
                {t(`subcontractors.waiver_type.${w}`, { defaultValue: w })}
              </option>
            ))}
          </select>
        </label>
        {r && r.form_section && (
          <p className="text-sm" data-testid="lien-waiver-form">
            {t('subcontractors.lien_waiver.state_form', {
              defaultValue: 'Statutory form: {{statute}}, section {{section}}',
              statute: r.statute_reference,
              section: r.form_section,
            })}
          </p>
        )}
        {r && !r.form_section && (
          <p className="text-sm text-content-tertiary" data-testid="lien-waiver-neutral">
            {t('subcontractors.lien_waiver.no_state_form', {
              defaultValue: 'No state form is prescribed for this project; any written waiver is accepted.',
            })}
          </p>
        )}
        {r?.warnings.includes('statutory_wording_not_loaded') && (
          <p className="text-sm text-semantic-warning">
            {t('subcontractors.lien_waiver.wording_missing', {
              defaultValue: 'The statutory wording is not loaded; attach the counsel-approved form.',
            })}
          </p>
        )}
        {r?.wording && <pre className="whitespace-pre-wrap rounded bg-surface-secondary p-2 text-xs">{r.wording}</pre>}
      </WideModalSection>

      <WideModalSection title={t('subcontractors.lien_waiver.upload', { defaultValue: 'Upload signed waiver' })} columns={1}>
        <div className="flex flex-wrap items-end gap-2 text-sm">
          <label>
            {t('subcontractors.lien_waiver.through', { defaultValue: 'Through date' })}
            <input type="date" className="ml-2 rounded border border-border-light px-2 py-1" value={through} onChange={(e) => setThrough(e.target.value)} />
          </label>
          <label>
            {t('subcontractors.lien_waiver.amount', { defaultValue: 'Amount covered' })}
            <input className="ml-2 w-32 rounded border border-border-light px-2 py-1" value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" />
          </label>
          <input type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="lien-waiver-file" />
          <Button variant="primary" size="sm" icon={<Upload size={12} />} loading={busy} disabled={!file || !r?.subcontractor_id} onClick={upload} data-testid="lien-waiver-upload">
            {t('subcontractors.upload_waiver', { defaultValue: 'Upload' })}
          </Button>
        </div>
      </WideModalSection>

      <WideModalSection title={t('subcontractors.lien_waiver.filed', { defaultValue: 'Filed waivers' })} columns={1}>
        {filed.data && filed.data.length === 0 && (
          <p className="text-sm text-content-tertiary">{t('subcontractors.lien_waiver.none_filed', { defaultValue: 'None filed yet.' })}</p>
        )}
        <ul className="space-y-1 text-sm" data-testid="lien-waiver-filed">
          {filed.data?.map((w) => (
            <li key={w.id} className="flex items-center gap-2">
              <span>{t(`subcontractors.waiver_type.${w.waiver_type}`, { defaultValue: w.waiver_type })}</span>
              <MoneyDisplay amount={Number(w.amount) || 0} currency={w.currency || undefined} />
              {w.through_date && <DateDisplay value={w.through_date} />}
            </li>
          ))}
        </ul>
      </WideModalSection>
    </WideModal>
  );
}
