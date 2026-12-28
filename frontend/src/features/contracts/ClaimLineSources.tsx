// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Which BOQ positions and progress readings a claim line was billed from.

import { useTranslation } from 'react-i18next';

import { fmtPercent } from '@/shared/lib/formatters';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import type { ContractLine, ProgressClaimLineSource } from './api';

export function ClaimSourceList({ sources, testId }: { sources: ProgressClaimLineSource[]; testId?: string }) {
  const { t } = useTranslation();
  return (
    <ul className="text-xs text-content-tertiary" data-testid={testId}>
      {sources.map((source) => (
        <li key={source.boq_position_id}>
          <span className="font-mono">{source.ordinal}</span>{' '}
          {Number(source.amount).toLocaleString(getNumberLocale())}{' · '}
          {source.percent === null
            ? t('contracts.breakdown_no_reading', { defaultValue: 'no progress reading, counts as 0 %' })
            : fmtPercent(Number(source.percent), 2)}
        </li>
      ))}
    </ul>
  );
}

interface StoredSources {
  percent: string;
  sources: ProgressClaimLineSource[];
}

/** The readings the claim keeps for its mapped lines. Lines corrected by hand have none. */
export function ClaimLineSources({
  metadata,
  contractLines,
}: {
  metadata: Record<string, unknown> | null | undefined;
  contractLines: ContractLine[];
}) {
  const { t } = useTranslation();
  const stored = Object.entries((metadata?.line_sources ?? {}) as Record<string, StoredSources>);
  if (stored.length === 0) return null;
  const nameOf = new Map(contractLines.map((line) => [line.id, line.code || line.description]));
  return (
    <details className="mt-3 text-sm" data-testid="claim-line-sources">
      <summary className="cursor-pointer font-medium text-content-primary">
        {t('contracts.sov_link_position', { defaultValue: 'BOQ position' })}
      </summary>
      <ul className="mt-1 space-y-1">
        {stored.map(([lineId, entry]) => (
          <li key={lineId}>
            <span className="font-mono text-xs">{nameOf.get(lineId) || '-'}</span>{' '}
            {fmtPercent(Number(entry.percent), 2)}
            <ClaimSourceList sources={entry.sources} />
          </li>
        ))}
      </ul>
    </details>
  );
}
