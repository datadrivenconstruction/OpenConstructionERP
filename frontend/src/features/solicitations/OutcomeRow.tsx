// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Our result in the bid outcome ledger: the linked entry, or why there is none and what to do about it. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { formatCurrency } from '@/shared/lib/money';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { winLossApi } from '@/features/win-loss/api';
import { solicitationsApi, type Solicitation } from './api';
import { fmtList } from '@/shared/lib/formatters';

export function OutcomeRow({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const edit = useRoleGate('editor'); // solicitations.update and win_loss.update
  const [chosen, setChosen] = useState('');
  const decided = (row.our_result ?? 'pending') !== 'pending' || row.status === 'cancelled';
  const link = useQuery({ queryKey: ['solicitations', 'outcome', row.id], queryFn: () => solicitationsApi.outcome(row.id) });
  const entry = link.data?.entry ?? null;
  const reason = link.data?.reason ?? '';
  const shown = !!link.data && (decided || !!entry || reason === 'hidden');
  const canLink = shown && reason !== 'not_submitted' && reason !== 'hidden';
  const ledger = useQuery({ queryKey: ['win-loss', 'list'], queryFn: winLossApi.list, enabled: canLink });
  const free = (ledger.data ?? []).filter((e) => !e.solicitation_id && (!e.currency || !row.currency || e.currency === row.currency));
  const done = () => {
    setChosen('');
    void qc.invalidateQueries({ queryKey: ['solicitations'] });
    void qc.invalidateQueries({ queryKey: ['win-loss'] });
  };
  const save = useMutation({ mutationFn: (id: string | null) => solicitationsApi.linkOutcome(row.id, id), onSuccess: done });
  const unlink = useMutation({ mutationFn: () => solicitationsApi.unlinkOutcome(row.id), onSuccess: done });
  const busy = save.isPending || unlink.isPending;
  if (!shown) return null;
  return (
    <div className="flex flex-wrap items-end gap-2 text-sm" data-testid="outcome-row">
      <strong>{t('winloss.title', { defaultValue: 'Bid outcomes' })}:</strong>
      {entry && (
        <>
          <span>
            {entry.title}, {t(`winloss.outcome_${entry.outcome}`, { defaultValue: entry.outcome })},{' '}
            {t('winloss.f_our_price', { defaultValue: 'Our price' })} {formatCurrency(entry.our_price, entry.currency || undefined)},{' '}
            {t('winloss.f_winning_price', { defaultValue: 'Winning price' })}{' '}
            {entry.winning_price === null
              ? t('solicitations.unknown', { defaultValue: 'Unknown' })
              : formatCurrency(entry.winning_price, entry.currency || undefined)}
          </span>
          <Button variant="ghost" size="sm" disabledReason={edit.reason} disabled={busy} onClick={() => unlink.mutate()}>
            {t('guarantees.unlink', { defaultValue: 'Unlink' })}
          </Button>
        </>
      )}
      {reason === 'own_price_missing' && (
        <span>{t('api_errors.solicitations.own_price_missing', { defaultValue: 'Record our own offer with its amount first.' })}</span>
      )}
      {reason === 'not_submitted' && (
        <span>{t('api_errors.solicitations.not_submitted', { defaultValue: 'We did not submit this bid, so it has no outcome.' })}</span>
      )}
      {reason === 'hidden' && (
        <span>{t('solicitations.outcome_hidden', { defaultValue: 'The linked bid outcome belongs to a project you cannot open.' })}</span>
      )}
      {reason === 'not_recorded' && (
        <Button size="sm" disabledReason={edit.reason} disabled={busy} onClick={() => save.mutate(null)}>
          {t('solicitations.record_outcome', { defaultValue: 'Record in Bid outcomes' })}
        </Button>
      )}
      {canLink && free.length > 0 && (
        <>
          <label>
            {t('solicitations.link_existing', { defaultValue: 'Link an existing entry' })}
            <select className="oe-select block" value={chosen} onChange={(e) => setChosen(e.target.value)}>
              <option value="">-</option>
              {free.map((e) => (
                <option key={e.id} value={e.id}>
                  {fmtList([e.title, e.client_name, formatCurrency(e.our_price, e.currency || undefined)].filter(Boolean))}
                </option>
              ))}
            </select>
          </label>
          <Button variant="secondary" size="sm" disabledReason={edit.reason} disabled={!chosen || busy} onClick={() => save.mutate(chosen)}>
            {t('solicitations.save', { defaultValue: 'Save' })}
          </Button>
        </>
      )}
    </div>
  );
}
