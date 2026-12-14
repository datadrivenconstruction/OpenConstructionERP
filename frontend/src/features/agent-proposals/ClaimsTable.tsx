// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Per-number grounding: each figure the agent proposed, and the source that backs it (or the lack of one). */
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import type { ClaimStatus, GroundingClaim } from './provenance';

const TONE: Record<ClaimStatus, string> = {
  verified: 'text-[var(--act-success)]',
  flagged: 'text-[var(--act-warning)]',
  ungrounded: 'text-[var(--act-error)]',
};

export function ClaimsTable({ claims }: { claims: readonly GroundingClaim[] }) {
  const { t } = useTranslation();
  const label = (s: ClaimStatus) =>
    s === 'verified'
      ? t('agent_proposals.claim.verified', { defaultValue: 'Traced' })
      : s === 'flagged'
        ? t('agent_proposals.claim.flagged', { defaultValue: 'Check' })
        : t('agent_proposals.claim.ungrounded', { defaultValue: 'No source' });
  return (
    <table className="w-full text-xs" data-testid="claims-table">
      <thead className="sr-only">
        <tr>
          <th>{t('agent_proposals.claim.field', { defaultValue: 'Field' })}</th>
          <th>{t('agent_proposals.claim.value', { defaultValue: 'Value' })}</th>
          <th>{t('agent_proposals.claim.status', { defaultValue: 'Status' })}</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--act-border-subtle)]">
        {claims.map((c, i) => (
          <tr key={`${c.field}-${i}`}>
            <td className="py-1.5 pe-3 text-[var(--act-text-2)]">{c.field}</td>
            <td className="py-1.5 pe-3 font-medium tabular-nums text-[var(--act-text)]">{c.value}</td>
            <td className="py-1.5 text-end">
              <span className={clsx('font-medium', TONE[c.status])}>{label(c.status)}</span>
              {c.source ? <span className="ms-1.5 text-[var(--act-text-3)]">{c.source}</span> : null}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
