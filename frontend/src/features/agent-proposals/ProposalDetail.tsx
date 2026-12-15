// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** One proposal in full: what changes (diff), who proposed it and how, what it rests on, and the decision. */
import { fmtList } from '@/shared/lib/formatters';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, ArrowLeft, Bot, Check, CheckCircle2, Undo2, X } from 'lucide-react';
import clsx from 'clsx';
import {
  ActionButton,
  ActionConfirmDialog,
  ActionFieldTable,
  ActionStatusPill,
  actionTitle,
  blockedReason,
  decisionLine,
  describeFailure,
  describeRequestError,
  undoConfirmMessage,
  useActionPending,
  useActionRequestError,
  type ChatAction,
} from '@/features/erp-chat/actions';
import { EvidenceList } from './EvidenceList';
import { ClaimsTable } from './ClaimsTable';
import { readProvenance } from './provenance';
import { fmtList } from '@/shared/lib/formatters';

export interface ProposalDetailProps {
  action: ChatAction;
  onApprove: (a: ChatAction) => void;
  onReject: (a: ChatAction) => void;
  onUndo: (a: ChatAction) => void;
  /** Narrow screens show the detail instead of the list and need a way back. */
  onBack?: () => void;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-2xs font-semibold uppercase tracking-wide text-[var(--act-text-3)]">{title}</h3>
      {children}
    </section>
  );
}

export function ProposalDetail({ action, onApprove, onReject, onUndo, onBack }: ProposalDetailProps) {
  const { t } = useTranslation();
  const prov = readProvenance(action);
  const pending = useActionPending(action.id);
  const requestError = useActionRequestError(action.id);
  const [confirmUndo, setConfirmUndo] = useState(false);
  const flagged = prov.grounding?.level === 'flagged';
  const decision = decisionLine(action, t);
  const waiting = action.status === 'proposed';
  const actor = prov.actor;
  const actorLine = [
    actor?.client,
    actor?.role,
    actor?.tokenPrefix ? `${actor.tokenPrefix}…` : null,
  ].filter(Boolean).join(' · ');

  return (
    <article className="flex min-h-0 flex-col" aria-labelledby={`prop-title-${action.id}`} data-testid="proposal-detail" data-action-id={action.id}>
      <header className="space-y-2 border-b border-[var(--act-border-subtle)] pb-4">
        {onBack ? (
          <button
            type="button"
            onClick={onBack}
            className="-ms-1 inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-[var(--act-text-2)] hover:bg-[var(--act-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)] lg:hidden"
          >
            <ArrowLeft size={14} aria-hidden="true" className="rtl:rotate-180" />
            {t('agent_proposals.back', { defaultValue: 'All proposals' })}
          </button>
        ) : null}
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id={`prop-title-${action.id}`} className="text-base font-semibold leading-snug text-[var(--act-text)]">
              {actionTitle(action, t)}
            </h2>
            {action.subtitle || action.project_name ? (
              <p className="mt-0.5 truncate text-xs text-[var(--act-text-2)]">{[action.subtitle, action.project_name].filter(Boolean).join(' · ')}</p>
            ) : null}
          </div>
          <ActionStatusPill status={action.status} busyOp={pending} />
        </div>
        {action.summary ? <p className="text-sm text-[var(--act-text)]">{action.summary}</p> : null}
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--act-text-2)]">
          <Bot size={13} aria-hidden="true" className="shrink-0 text-[var(--act-text-3)]" />
          <span>{actorLine || t('agent_proposals.actor_unknown', { defaultValue: 'External agent' })}</span>
          {prov.method ? <span className="rounded bg-[var(--act-surface-2)] px-1.5 py-0.5 text-2xs">{prov.method}</span> : null}
          {action.confidence !== null ? (
            <span data-testid="detail-confidence">
              {t('agent_proposals.confidence', { defaultValue: 'Confidence {{pct}}%', pct: Math.round(action.confidence * 100) })}
            </span>
          ) : null}
        </p>
      </header>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto py-4">
        {flagged ? (
          <div role="alert" className="flex gap-2 rounded-lg border border-[var(--act-warning)]/50 bg-[var(--act-warning)]/10 px-3 py-2.5 text-xs text-[var(--act-text)]" data-testid="flagged-banner">
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-[var(--act-warning)]" aria-hidden="true" />
            <p>
              {t('agent_proposals.flagged', {
                defaultValue: 'A number in this proposal does not trace to a cited source. Check it against the sheet before you approve.',
              })}
            </p>
          </div>
        ) : null}

        {action.rationale ? (
          <Section title={t('agent_proposals.rationale', { defaultValue: 'Agent rationale' })}>
            <p className="whitespace-pre-line text-sm text-[var(--act-text)]">{action.rationale}</p>
            {prov.grounding && prov.grounding.untracedInRationale.length > 0 ? (
              <p className="text-xs text-[var(--act-warning)]" data-testid="untraced">
                {t('agent_proposals.untraced', {
                  defaultValue: 'No source for: {{values}}',
                  values: fmtList(prov.grounding.untracedInRationale),
                })}
              </p>
            ) : null}
          </Section>
        ) : null}

        <Section title={t('agent_proposals.changes', { defaultValue: 'What will change' })}>
          <ActionFieldTable fields={action.fields} notes={action.notes} />
        </Section>

        {prov.grounding && prov.grounding.claims.length > 0 ? (
          <Section title={t('agent_proposals.grounding', { defaultValue: 'Where the numbers come from' })}>
            <ClaimsTable claims={prov.grounding.claims} />
          </Section>
        ) : null}

        <Section title={t('agent_proposals.sources', { defaultValue: 'Sources' })}>
          <EvidenceList evidence={prov.evidence} />
        </Section>

        {decision ? (
          <p className="flex items-center gap-1.5 text-xs text-[var(--act-text-2)]" data-testid="decision-line">
            <CheckCircle2 size={13} aria-hidden="true" />
            {decision}
            {action.decision_note ? ` — ${action.decision_note}` : ''}
          </p>
        ) : null}
        {action.status === 'failed' ? (
          <p role="alert" className="text-xs text-[var(--act-error)]">{describeFailure(action, t)}</p>
        ) : null}
        {requestError ? (
          <p role="alert" className="text-xs text-[var(--act-error)]" data-testid="detail-error">{describeRequestError(requestError, t)}</p>
        ) : null}
      </div>

      <footer className={clsx('flex flex-wrap items-center gap-2 border-t border-[var(--act-border-subtle)] pt-3', !waiting && action.status !== 'applied' && 'hidden')}>
        {waiting ? (
          <>
            <ActionButton
              tone="primary"
              icon={<Check size={14} />}
              busy={pending === 'apply'}
              busyLabel={String(t('erp_chat.action.busy.apply', { defaultValue: 'Applying…' }))}
              disabled={pending !== null || !action.can_apply}
              onClick={() => onApprove(action)}
              data-testid="detail-approve"
            >
              {t('agent_proposals.approve', { defaultValue: 'Approve' })}
            </ActionButton>
            <ActionButton
              tone="secondary"
              icon={<X size={14} />}
              busy={pending === 'reject'}
              busyLabel={String(t('erp_chat.action.busy.reject', { defaultValue: 'Rejecting…' }))}
              disabled={pending !== null || !action.can_reject}
              onClick={() => onReject(action)}
              data-testid="detail-reject"
            >
              {t('agent_proposals.reject', { defaultValue: 'Reject' })}
            </ActionButton>
            {!action.can_apply ? <span className="text-xs text-[var(--act-text-2)]">{blockedReason(action, t)}</span> : null}
          </>
        ) : (
          <ActionButton
            tone="secondary"
            icon={<Undo2 size={14} />}
            busy={pending === 'revert'}
            busyLabel={String(t('erp_chat.action.busy.revert', { defaultValue: 'Undoing…' }))}
            disabled={pending !== null || !action.can_revert}
            onClick={() => setConfirmUndo(true)}
            data-testid="detail-undo"
          >
            {t('agent_proposals.undo', { defaultValue: 'Undo' })}
          </ActionButton>
        )}
      </footer>
      <ActionConfirmDialog
        open={confirmUndo}
        title={String(t('agent_proposals.undo_title', { defaultValue: 'Undo this change?' }))}
        message={undoConfirmMessage(action, t)}
        confirmLabel={String(t('agent_proposals.undo', { defaultValue: 'Undo' }))}
        cancelLabel={String(t('common.cancel', { defaultValue: 'Cancel' }))}
        onConfirm={() => {
          setConfirmUndo(false);
          onUndo(action);
        }}
        onCancel={() => setConfirmUndo(false)}
      />
    </article>
  );
}
