// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** E-mail an offer with its PDF attached, and the record of every attempt. Nothing leaves without a click here. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { Mail, Paperclip } from 'lucide-react';
import { Skeleton } from '@/shared/ui';
import { Button } from '@/shared/ui/Button';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { WideModal } from '@/shared/ui/WideModal';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { fetchEmailPreview, useOfferEmail, useSendOfferEmail, type Offer, type OfferDelivery, type OfferEmailDraft } from './api';

const inputCls = 'oe-input w-full';

/** The mail may have arrived: say so before anybody sends a second one. */
function unconfirmedText(t: TFunction, to: string): string {
  return t('offers.email.unconfirmed', { to, defaultValue: 'Delivery to {{to}} is not confirmed. Ask the recipient before sending again.' });
}

export function EmailAction({ offer, canSend, includeImages }: { offer: Offer; canSend: boolean; includeImages: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const refusal = useOfferEmail(offer.id).data?.refusal ?? '';
  if (!['draft', 'sent', 'accepted'].includes(offer.status)) return null;
  return (
    <>
      <Button variant="secondary" icon={<Mail size={16} />} disabled={!!refusal || (offer.status === 'draft' && !canSend)} onClick={() => setOpen(true)}>
        {t('offers.email.action', { defaultValue: 'Send by e-mail' })}
      </Button>
      {refusal && <span data-testid="offer-email-refused" className="text-xs text-content-secondary">{refusal}</span>}
      {open && <EmailDialog offer={offer} includeImages={includeImages} onClose={() => setOpen(false)} />}
    </>
  );
}

function EmailDialog({ offer, includeImages, onClose }: { offer: Offer; includeImages: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const draftQ = useOfferEmail(offer.id);
  // The proposal is read once per opening; a refetch must not overwrite what was typed.
  const [proposal, setProposal] = useState<OfferEmailDraft>();
  useEffect(() => {
    if (!proposal && draftQ.data && !draftQ.isFetching) setProposal(draftQ.data);
  }, [proposal, draftQ.data, draftQ.isFetching]);

  if (proposal?.configured) return <EmailForm offer={offer} proposal={proposal} includeImages={includeImages} onClose={onClose} />;
  return (
    <WideModal
      open
      size="sm"
      title={t('offers.email.title', { number: `${offer.number} ${offer.revision}`, defaultValue: 'E-mail offer {{number}}' })}
      onClose={onClose}
      footer={<Button variant="secondary" onClick={onClose}>{t('common.close', { defaultValue: 'Close' })}</Button>}
    >
      {draftQ.isError ? (
        <p role="alert" className="text-sm text-semantic-error">{getErrorMessage(draftQ.error)}</p>
      ) : proposal ? (
        <p role="status" data-testid="offer-email-off" className="text-sm">
          {t('offers.email.not_configured', {
            defaultValue:
              'No mail server is set up, so the app cannot send e-mail. Download the PDF and send it yourself; issuing the offer works without e-mail.',
          })}
        </p>
      ) : (
        <Skeleton height={120} />
      )}
    </WideModal>
  );
}

function EmailForm({ offer, proposal, includeImages, onClose }: { offer: Offer; proposal: OfferEmailDraft; includeImages: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const send = useSendOfferEmail(offer.id);
  const [to, setTo] = useState(proposal.to);
  const [subject, setSubject] = useState(proposal.subject);
  const [message, setMessage] = useState(proposal.message);
  const [problem, setProblem] = useState('');
  const complete = !!to.trim() && !!subject.trim() && !!message.trim();
  const dir = proposal.rtl ? 'rtl' : 'ltr';

  const submit = () => {
    setProblem('');
    send.mutate(
      { to: to.trim(), subject, message, issue: offer.status === 'draft', include_images: includeImages },
      {
        onSuccess: ({ delivery }) => {
          if (delivery.status === 'sent') {
            addToast({ type: 'success', title: t('offers.email.sent_to', { to: delivery.recipient, defaultValue: 'E-mailed to {{to}}' }) });
            onClose();
            return;
          }
          if (delivery.status !== 'failed') {
            setProblem(unconfirmedText(t, delivery.recipient));
            return;
          }
          const text = t('offers.email.failed', {
            defaultValue: 'The e-mail was not sent. The offer is issued; try again or send the PDF yourself.',
          });
          setProblem(delivery.reason ? `${text} (${delivery.reason})` : text);
        },
        onError: (e) => setProblem(getErrorMessage(e)),
      },
    );
  };

  return (
    <WideModal
      open
      size="xl"
      busy={send.isPending}
      title={t('offers.email.title', { number: `${offer.number} ${offer.revision}`, defaultValue: 'E-mail offer {{number}}' })}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" disabled={send.isPending} onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button icon={<Mail size={16} />} disabled={!complete || send.isPending} loading={send.isPending} onClick={submit}>
            {t('common.send', { defaultValue: 'Send' })}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-3">
          <label className="block text-sm">
            {t('offers.email.to', { defaultValue: 'Recipient' })}
            <input type="email" dir="ltr" className={inputCls} value={to} maxLength={320} onChange={(e) => setTo(e.target.value)} />
          </label>
          <label className="block text-sm">
            {t('offers.email.subject', { defaultValue: 'Subject' })}
            <input dir={dir} className={inputCls} value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} />
          </label>
          <label className="block text-sm">
            {t('offers.email.message', { defaultValue: 'Message' })}
            <textarea dir={dir} className={`${inputCls} oe-textarea h-56 py-2`} value={message} maxLength={8000} onChange={(e) => setMessage(e.target.value)} />
          </label>
          <p className="flex items-center gap-1.5 text-xs text-content-secondary">
            <Paperclip size={12} aria-hidden />
            {t('offers.email.attachment', { file: proposal.filename, defaultValue: 'Attached: {{file}}' })}
          </p>
          {proposal.reply_to && (
            <p className="text-xs text-content-secondary">
              {t('offers.email.reply_to', { address: proposal.reply_to, defaultValue: 'Replies go to {{address}}' })}
            </p>
          )}
          {offer.status === 'draft' && (
            <p role="note" data-testid="offer-email-issues" className="rounded-lg bg-semantic-warning-bg px-3 py-2 text-sm text-semantic-warning">
              {t('offers.email.issues', {
                defaultValue: 'Sending issues the offer: its prices are fixed, and later changes need a new revision.',
              })}
            </p>
          )}
          {problem && <p role="alert" className="text-sm text-semantic-error">{problem}</p>}
        </div>
        <EmailPreview offerId={offer.id} subject={subject} message={message} />
      </div>
    </WideModal>
  );
}

function EmailPreview({ offerId, subject, message }: { offerId: string; subject: string; message: string }) {
  const { t } = useTranslation();
  const [html, setHtml] = useState('');
  const [problem, setProblem] = useState('');
  const label = t('offers.email.preview', { defaultValue: 'What the recipient sees' });

  useEffect(() => {
    if (!subject.trim() || !message.trim()) return undefined;
    let live = true;
    const timer = window.setTimeout(() => {
      fetchEmailPreview(offerId, { subject, message }).then(
        (res) => {
          if (!live) return;
          setHtml(res.html);
          setProblem('');
        },
        (e: unknown) => live && setProblem(getErrorMessage(e)),
      );
    }, 400);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [offerId, subject, message]);

  return (
    <div className="flex min-h-[20rem] flex-col text-sm">
      <span>{label}</span>
      {problem && <p className="text-xs text-semantic-error">{problem}</p>}
      {/* No sandbox permissions: the letter is shown, nothing in it runs. */}
      <iframe title={label} sandbox="" srcDoc={html} className="mt-1 w-full flex-1 rounded-lg border border-border-light bg-white" />
    </div>
  );
}

/** Every attempt to e-mail an issued offer, newest first. */
export function EmailDeliveries({ offerId }: { offerId: string }) {
  const { t } = useTranslation();
  const rows = useOfferEmail(offerId).data?.deliveries ?? [];
  if (rows.length === 0) return null;
  const say = (row: OfferDelivery) => {
    const to = row.recipient;
    if (row.status === 'sent') return t('offers.email.sent_to', { to, defaultValue: 'E-mailed to {{to}}' });
    if (row.status === 'failed') return t('offers.email.failed_to', { to, defaultValue: 'Not delivered to {{to}}' });
    return unconfirmedText(t, to);
  };
  return (
    <ul className="mt-2 space-y-1 text-xs" data-testid="offer-deliveries">
      {rows.map((row) => (
        <li key={row.id} className={row.status === 'sent' ? '' : 'text-semantic-error'}>
          <DateDisplay value={row.requested_at} format="datetime" /> · {say(row)}
          {row.status === 'failed' && row.reason ? ` (${row.reason})` : ''}
        </li>
      ))}
    </ul>
  );
}
