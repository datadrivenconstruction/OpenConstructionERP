// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { productSpecsApi } from './api';
import { fmtList } from '@/shared/lib/formatters';

/**
 * "Derived items (not modelled)" for one BIM element: the assembly lines priced
 * through the BOQ positions the element is linked to (screws, tape, labour),
 * plus the product specs those positions carry. Renders nothing when empty.
 */
export function DerivedItemsSection({ elementId }: { elementId: string }) {
  const { t } = useTranslation();
  const q = useQuery({
    queryKey: ['product-specs', 'derived', elementId],
    queryFn: () => productSpecsApi.derivedItems(elementId),
    staleTime: 60_000,
    retry: false,
  });
  const positions = (q.data?.positions ?? []).filter((p) => p.components.length > 0 || p.spec_codes.length > 0);
  if (positions.length === 0) return null;
  return (
    <div className="rounded-md border border-border-light p-2" data-testid="derived-items">
      <h4 className="mb-1 text-xs font-semibold">{t('product_specs.derived.title', { defaultValue: 'Derived items (not modelled)' })}</h4>
      <ul className="space-y-1 text-2xs">
        {positions.map((p) => (
          <li key={p.position_id}>
            <div className="font-mono text-content-secondary">
              {p.ordinal}
              {p.spec_codes.length > 0 && (
                <span className="ms-1 font-sans">{t('product_specs.derived.spec', { defaultValue: 'Spec: {{codes}}', codes: fmtList(p.spec_codes) })}</span>
              )}
            </div>
            <ul className="ps-2">
              {p.components.map((c, i) => (
                <li key={c.component_id ?? i} className="flex justify-between gap-2 tabular-nums">
                  <span className="truncate">{c.description}</span>
                  <span className="text-content-tertiary">{c.quantity_formula || c.quantity} {c.unit}</span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </div>
  );
}
