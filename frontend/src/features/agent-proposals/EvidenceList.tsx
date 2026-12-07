// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The sources an agent cited for a proposal; each one jumps to the sheet, BOQ row or record it names. */
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import clsx from 'clsx';
import { AlertTriangle, CheckCircle2, CircleHelp, ExternalLink, FileText, Ruler, Table2 } from 'lucide-react';
import type { AgentEvidence, EvidenceStatus } from './provenance';

const KIND_ICON: Record<string, typeof FileText> = {
  sheet_text: FileText,
  sheet_region: FileText,
  measurement: Ruler,
  boq_position: Table2,
};

export function evidenceKindLabel(kind: string, t: (k: string, o: { defaultValue: string }) => unknown): string {
  switch (kind) {
    case 'sheet_text':
      return String(t('agent_proposals.evidence.sheet_text', { defaultValue: 'Sheet text' }));
    case 'sheet_region':
      return String(t('agent_proposals.evidence.sheet_region', { defaultValue: 'Sheet region' }));
    case 'measurement':
      return String(t('agent_proposals.evidence.measurement', { defaultValue: 'Measurement' }));
    case 'boq_position':
      return String(t('agent_proposals.evidence.boq_position', { defaultValue: 'BOQ position' }));
    default:
      return String(t('agent_proposals.evidence.document', { defaultValue: 'Document' }));
  }
}

function StatusMark({ status }: { status: EvidenceStatus }) {
  const { t } = useTranslation();
  if (status === 'verified') {
    return (
      <span className="inline-flex items-center gap-1 text-2xs font-medium text-[var(--act-success)]">
        <CheckCircle2 size={12} aria-hidden="true" />
        {t('agent_proposals.evidence.verified', { defaultValue: 'Checked in the project' })}
      </span>
    );
  }
  if (status === 'missing') {
    return (
      <span className="inline-flex items-center gap-1 text-2xs font-medium text-[var(--act-error)]">
        <AlertTriangle size={12} aria-hidden="true" />
        {t('agent_proposals.evidence.missing', { defaultValue: 'Not found in the project' })}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-2xs font-medium text-[var(--act-text-3)]">
      <CircleHelp size={12} aria-hidden="true" />
      {t('agent_proposals.evidence.unverified', { defaultValue: 'Not checked' })}
    </span>
  );
}

export function EvidenceList({ evidence }: { evidence: readonly AgentEvidence[] }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  if (evidence.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-[var(--act-border)] px-3 py-2.5 text-xs text-[var(--act-text-2)]" data-testid="evidence-empty">
        {t('agent_proposals.evidence.none', { defaultValue: 'The agent cited no source for this proposal.' })}
      </p>
    );
  }
  return (
    <ul className="space-y-1.5" data-testid="evidence-list">
      {evidence.map((e, i) => {
        const Icon = KIND_ICON[e.kind] ?? FileText;
        const kind = evidenceKindLabel(e.kind, t as never);
        const title = e.label ?? e.value ?? kind;
        return (
          <li
            key={`${e.kind}:${e.id}:${i}`}
            className={clsx(
              'flex items-start gap-2.5 rounded-lg border px-3 py-2',
              e.status === 'missing' ? 'border-[var(--act-error)]/40 bg-[var(--act-error)]/5' : 'border-[var(--act-border-subtle)] bg-[var(--act-surface)]',
            )}
          >
            <Icon size={15} className="mt-0.5 shrink-0 text-[var(--act-text-3)]" aria-hidden="true" />
            <div className="min-w-0 flex-1 space-y-0.5">
              <p className="truncate text-xs font-medium text-[var(--act-text)]">
                {title}
                {e.page ? <span className="font-normal text-[var(--act-text-3)]">{` · ${t('agent_proposals.evidence.page', { defaultValue: 'page {{page}}', page: e.page })}`}</span> : null}
              </p>
              {e.quote ? (
                <p className="line-clamp-3 border-s-2 border-[var(--act-border)] ps-2 text-xs italic text-[var(--act-text-2)]">{e.quote}</p>
              ) : null}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
                <span className="text-2xs text-[var(--act-text-3)]">{kind}</span>
                <StatusMark status={e.status} />
              </div>
            </div>
            {e.url ? (
              <button
                type="button"
                onClick={() => navigate(e.url as string)}
                aria-label={String(t('agent_proposals.evidence.open_aria', { defaultValue: 'Open source: {{title}}', title }))}
                className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-2xs font-medium text-[var(--act-accent)] hover:bg-[var(--act-accent-subtle)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--act-accent)]"
              >
                {t('agent_proposals.evidence.open', { defaultValue: 'Open' })}
                <ExternalLink size={11} aria-hidden="true" />
              </button>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
