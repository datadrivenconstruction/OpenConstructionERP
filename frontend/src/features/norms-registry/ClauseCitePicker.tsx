// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Reusable "cite a clause" picker: type words or a clause number, pick a hit.
 * Other modules embed it to attach norm references to their records.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { Badge } from '@/shared/ui/Badge';
import { highlightParts, normsApi, type SearchHit } from './api';

export function Highlight({ text }: { text: string }) {
  return (
    <>
      {highlightParts(text).map((part, i) =>
        part.mark ? (
          <mark key={i} className="rounded-sm bg-semantic-warning-bg px-0.5 text-content-primary">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

export interface ClauseCitePickerProps {
  onSelect: (hit: SearchHit) => void;
  /** Search only the norms applicable to this project. */
  projectId?: string | null;
  currentOnly?: boolean;
  autoFocus?: boolean;
}

export function ClauseCitePicker({ onSelect, projectId, currentOnly, autoFocus }: ClauseCitePickerProps) {
  const { t } = useTranslation();
  const [input, setInput] = useState('');
  const [q, setQ] = useState('');

  useEffect(() => {
    const id = setTimeout(() => setQ(input.trim()), 250);
    return () => clearTimeout(id);
  }, [input]);

  const { data, isFetching } = useQuery({
    queryKey: ['norms-registry', 'cite-search', q, projectId ?? null, !!currentOnly],
    queryFn: () =>
      normsApi.search({ q, project_id: projectId ?? undefined, current_only: currentOnly || undefined, k: 12 }),
    enabled: q.length >= 1,
  });

  return (
    <div className="space-y-2" data-testid="clause-cite-picker">
      <label className="relative block">
        <Search className="pointer-events-none absolute start-2.5 top-2.5 h-4 w-4 text-content-tertiary" />
        <input
          type="search"
          autoFocus={autoFocus}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={t('norms_registry.picker.placeholder', {
            defaultValue: 'Search norms by words or clause number, e.g. 5.2 or EN 1992-1-1 4.4',
          })}
          aria-label={t('norms_registry.picker.label', { defaultValue: 'Cite a clause' })}
          className="w-full rounded-md border border-border bg-surface-primary py-2 ps-8 pe-3 text-sm text-content-primary focus:border-oe-blue focus:outline-none"
        />
      </label>
      {q && !isFetching && data && data.items.length === 0 && (
        <p className="text-xs text-content-tertiary">
          {t('norms_registry.picker.no_results', { defaultValue: 'No clause matches this search.' })}
        </p>
      )}
      {data && data.items.length > 0 && (
        <ul className="max-h-72 divide-y divide-border overflow-y-auto rounded-md border border-border">
          {data.items.map((hit) => (
            <li key={hit.clause_id}>
              <button
                type="button"
                onClick={() => onSelect(hit)}
                className="w-full px-3 py-2 text-left hover:bg-surface-secondary"
              >
                <div className="flex items-center gap-2 text-sm font-medium text-content-primary">
                  <span>{hit.citation}</span>
                  {hit.document_status !== 'current' && (
                    <Badge variant="warning" size="sm">
                      {t(`norms_registry.status.${hit.document_status}`, { defaultValue: hit.document_status })}
                    </Badge>
                  )}
                </div>
                {hit.title && <div className="text-xs text-content-secondary">{hit.title}</div>}
                {hit.highlight && (
                  <div className="mt-0.5 line-clamp-2 text-xs text-content-tertiary">
                    <Highlight text={hit.highlight} />
                  </div>
                )}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
