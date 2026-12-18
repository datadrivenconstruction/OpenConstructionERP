import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { FolderInput, PenLine } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import {
  useAcceptSigned,
  useContractValue,
  useHandover,
  useRequestOfferSignature,
  type HandoverResult,
  type Offer,
} from './api';

/** E-signature, contract value over the baseline and the one-click hand-over of a sent or accepted offer. */
export function ProposalLifecycle({ offer }: { offer: Offer }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const accepted = offer.status === 'accepted';
  const sign = useRequestOfferSignature(offer.id);
  const acceptSigned = useAcceptSigned(offer.id);
  const handover = useHandover(offer.id);
  const value = useContractValue(offer.project_id, accepted);
  const [link, setLink] = useState<string | null>(null);
  const [result, setResult] = useState<HandoverResult | null>(null);

  const fail = (e: unknown) =>
    addToast({ type: 'error', title: t('offers.proposal.title', { defaultValue: 'Proposal to hand-over' }), message: getErrorMessage(e) });

  return (
    <div className="rounded-lg border border-border-light px-3 py-2 text-sm space-y-2" data-testid="proposal-lifecycle">
      <div className="font-medium">{t('offers.proposal.title', { defaultValue: 'Proposal to hand-over' })}</div>
      <div className="flex flex-wrap items-center gap-2">
        {offer.status === 'sent' && (
          <>
            <Button size="sm" variant="secondary" icon={<PenLine size={14} aria-hidden />} onClick={() => sign.mutate(undefined, { onSuccess: (r) => setLink(r.link), onError: fail })}>
              {t('offers.proposal.request_signature', { defaultValue: 'Request e-signature' })}
            </Button>
            <Button size="sm" onClick={() => acceptSigned.mutate(undefined, { onError: fail })}>
              {t('offers.proposal.accept_signed', { defaultValue: 'Accept on signature' })}
            </Button>
          </>
        )}
        {link && (
          <Link className="underline" to={link}>
            {t('offers.proposal.signature_link', { defaultValue: 'Open signing session' })}
          </Link>
        )}
        {accepted && (
          <Button size="sm" icon={<FolderInput size={14} aria-hidden />} onClick={() => handover.mutate(undefined, { onSuccess: setResult, onError: fail })}>
            {t('offers.proposal.handover', { defaultValue: 'Hand over to project' })}
          </Button>
        )}
      </div>
      {result && (
        <div className="text-content-secondary">
          {result.already
            ? t('offers.proposal.handover_already', { defaultValue: 'Already handed over.' })
            : t('offers.proposal.handover_done', {
                activities: result.activities,
                progress: result.progress_entries,
                tasks: result.tasks,
                defaultValue: 'Handed over: {{activities}} schedule items, {{progress}} progress positions, {{tasks}} tasks.',
              })}
        </div>
      )}
      {accepted && value.data && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:max-w-md">
          <dt>{t('offers.proposal.baseline', { defaultValue: 'Baseline' })}</dt>
          <dd className="text-right tabular-nums">{value.data.baseline} {value.data.currency}</dd>
          <dt>{t('offers.proposal.approved_changes', { defaultValue: 'Approved change orders' })}</dt>
          <dd className="text-right tabular-nums">{value.data.approved_changes} {value.data.currency}</dd>
          <dt className="font-medium">{t('offers.proposal.contract_value', { defaultValue: 'Contract value' })}</dt>
          <dd className="text-right font-medium tabular-nums">{value.data.contract_value} {value.data.currency}</dd>
          <dt>{t('offers.proposal.pending_changes', { defaultValue: 'Pending change orders' })}</dt>
          <dd className="text-right tabular-nums">{value.data.pending_changes} {value.data.currency}</dd>
        </dl>
      )}
    </div>
  );
}
