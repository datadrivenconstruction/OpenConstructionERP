// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { memo } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import { ActionStatusPill, actionIcon, actionTitle, formatActionTime, useActionPending, type ChatAction } from '@/features/erp-chat/actions';
import { isFlagged, isVerified, readProvenance } from './provenance';

export interface ProposalRowProps {
  action: ChatAction;
  active: boolean;
  selected: boolean;
  onSelect: (id: string) => void;
  onToggle: (id: string) => void;
}

function ProposalRowImpl({ action, active, selected, onSelect, onToggle }: ProposalRowProps) {
  const { t } = useTranslation();
  const pending = useActionPending(action.id);
  const Icon = actionIcon(action.action_type);
  const prov = readProvenance(action);
  const flagged = isFlagged(action);
  const verified = isVerified(action);
  const selectable = action.status === 'proposed';
  const title = actionTitle(action, t);
  return (
    <li
      className={clsx(
        'group flex items-stretch gap-1 rounded-lg border transition-colors motion-reduce:transition-none',
        active ? 'border-[var(--act-accent)] bg-[var(--act-accent-subtle)]' : 'border-transparent hover:bg-[var(--act-surface)]',
      )}
      data-testid="proposal-row"
      data-action-id={action.id}
      data-active={active || undefined}
    >
      <label className={clsx('flex w-9 shrink-0 items-center justify-center', !selectable && 'invisible')}>
        <input
          type="checkbox"
          checked={selected}
          disabled={!selectable}
          onChange={() => onToggle(action.id)}
          aria-label={String(t('agent_proposals.select_aria', { defaultValue: 'Select: {{title}}', title }))}
          className="h-4 w-4 rounded border-[var(--act-border)] accent-[var(--act-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]"
        />
      </label>
      <button
        type="button"
        data-row-button
        data-action-id={action.id}
        aria-current={active ? 'true' : undefined}
        onClick={() => onSelect(action.id)}
        className="flex min-w-0 flex-1 items-center gap-3 rounded-lg py-2.5 pe-3 text-start focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]"
      >
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-[var(--act-surface-2)] text-[var(--act-text-2)]">
          <Icon size={16} aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-[var(--act-text)]">{title}</span>
          <span className="mt-0.5 flex min-w-0 items-center gap-2 text-xs text-[var(--act-text-2)]">
            <span className="truncate">{action.summary ?? action.subtitle ?? ''}</span>
          </span>
          <span className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-2xs text-[var(--act-text-3)]">
            {prov.actor?.client || prov.actor?.tokenPrefix ? <span>{prov.actor?.client ?? `${prov.actor?.tokenPrefix}…`}</span> : null}
            {action.confidence !== null ? (
              <span className="tabular-nums">{t('agent_proposals.confidence', { defaultValue: 'Confidence {{pct}}%', pct: Math.round(action.confidence * 100) })}</span>
            ) : null}
            {flagged ? (
              <span className="inline-flex items-center gap-1 font-medium text-[var(--act-warning)]" data-testid="row-flagged">
                <AlertTriangle size={11} aria-hidden="true" />
                {t('agent_proposals.row.unsourced', { defaultValue: 'Number without a source' })}
              </span>
            ) : verified ? (
              <span className="inline-flex items-center gap-1 text-[var(--act-success)]" data-testid="row-verified">
                <CheckCircle2 size={11} aria-hidden="true" />
                {t('agent_proposals.row.sourced', { defaultValue: 'Sources checked' })}
              </span>
            ) : null}
            <span>{formatActionTime(action.created_at)}</span>
          </span>
        </span>
        <ActionStatusPill status={action.status} busyOp={pending} />
      </button>
    </li>
  );
}

export const ProposalRow = memo(ProposalRowImpl);
