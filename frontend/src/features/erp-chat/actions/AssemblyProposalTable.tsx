/**
 * Component table of an `assembly.create` proposal: quantity per unit with its derivation,
 * unit price with its source (catalog, cost database, user) and any stated regional factor.
 * A component without a source shows "needs your price"; no price is ever filled in here.
 */
import { useTranslation } from 'react-i18next';
import { fmtQuantity } from '@/shared/lib/formatters';
import type { ChatAction } from './types';

interface Source {
  kind?: string;
  label?: string;
  region?: string | null;
  date?: string | null;
  unit?: string | null;
}

interface Row {
  name: string;
  unit: string;
  quantity: string;
  derivation?: string;
  waste_pct?: string | null;
  unit_price: string | null;
  cost: string | null;
  source: Source | null;
  region_factor?: { factor?: string; source?: string; date?: string | null } | null;
}

function fmt(value: string | null | undefined, digits = 2): string {
  if (value == null || value === '') return '';
  const n = Number(value);
  return Number.isFinite(n) ? fmtQuantity(n, digits) : value;
}

export function AssemblyProposalTable({ action }: { action: ChatAction }) {
  const { t } = useTranslation();
  const p = action.payload as Record<string, unknown>;
  const rows = (Array.isArray(p.components) ? p.components : []) as Row[];
  const currency = typeof p.currency === 'string' ? p.currency : '';
  const assumptions = (Array.isArray(p.assumptions) ? p.assumptions : []) as string[];
  return (
    <div className="space-y-1 text-xs" data-testid="assembly-proposal">
      <table className="w-full">
        <thead>
          <tr className="text-left text-content-tertiary">
            <th>{t('erp_chat.assembly.component', { defaultValue: 'Component' })}</th>
            <th className="text-right">{t('erp_chat.assembly.qty_per_unit', { defaultValue: 'Qty / unit' })}</th>
            <th className="text-right">{t('erp_chat.assembly.unit_price', { defaultValue: 'Unit price' })}</th>
            <th className="text-right">{t('erp_chat.assembly.cost', { defaultValue: 'Cost' })}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="align-top">
              <td>
                <div>{r.name}</div>
                {r.derivation && <div className="text-content-tertiary">{r.derivation}</div>}
                {r.source ? (
                  <div className="text-content-tertiary">
                    {t('erp_chat.assembly.source', { defaultValue: 'Source' })}: {r.source.label}
                    {r.source.region ? `, ${r.source.region}` : ''}
                    {r.source.date ? `, ${r.source.date}` : ''}
                    {r.region_factor
                      ? ` \u00d7 ${r.region_factor.factor} (${r.region_factor.source ?? ''}${r.region_factor.date ? `, ${r.region_factor.date}` : ''})`
                      : ''}
                  </div>
                ) : null}
              </td>
              <td className="text-right whitespace-nowrap">
                {fmt(r.quantity, 4)} {r.unit}
                {r.waste_pct ? ` +${fmt(r.waste_pct)}%` : ''}
              </td>
              <td className="text-right whitespace-nowrap">
                {r.unit_price != null ? (
                  `${fmt(r.unit_price)} ${currency}`
                ) : (
                  <span className="text-amber-600" data-testid="needs-price">
                    {t('erp_chat.assembly.needs_price', { defaultValue: 'New resource: needs your price' })}
                  </span>
                )}
              </td>
              <td className="text-right whitespace-nowrap">{fmt(r.cost)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="font-medium" data-testid="assembly-rate">
        {t('erp_chat.assembly.rate', { defaultValue: 'Rate' })}:{' '}
        {typeof p.rate === 'string' ? `${fmt(p.rate)} ${currency} / ${String(p.unit ?? '')}` : '\u2014'}
      </div>
      {assumptions.length > 0 && (
        <ul className="list-disc pl-4 text-content-tertiary">
          {assumptions.map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
