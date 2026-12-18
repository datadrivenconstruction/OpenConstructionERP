// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Preisspiegel of a package: positions down, bidders across, the lowest and
 * median unit price beside every line, far-off prices marked and a missing
 * price written as a dash, never as zero.
 */

import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, Scale } from 'lucide-react';
import { Card, EmptyState } from '@/shared/ui';
import { formatCurrency } from '@/shared/lib/money';
import { getPriceMirror, type MirrorCell } from './api';

const FLAG_CLASS = {
  high: 'bg-semantic-error-bg text-semantic-error',
  low: 'bg-semantic-warning-bg text-semantic-warning',
} as const;

function cellClass(c: MirrorCell): string {
  if (c.flag) return FLAG_CLASS[c.flag];
  return c.lowest ? 'font-semibold' : '';
}

export function PriceMirrorTable({ packageId, currency }: { packageId: string; currency: string }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ['price-mirror', packageId], queryFn: () => getPriceMirror(packageId) });
  const cur = q.data?.currency || currency;
  const rate = (v: string | null) => (v == null ? '–' : formatCurrency(Number(v), cur));

  if (q.isLoading) return <Card className="p-4 text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</Card>;
  if (q.isError || !q.data) {
    return <Card className="p-4 text-sm text-semantic-error">{t('tendering.mirror_error', { defaultValue: 'The price mirror could not be loaded.' })}</Card>;
  }
  const m = q.data;
  if (m.bidders.length === 0 || m.rows.length === 0) {
    return (
      <EmptyState
        icon={<Scale size={20} />}
        title={t('tendering.mirror_empty', { defaultValue: 'No bids to compare yet' })}
        description={t('tendering.mirror_empty_desc', { defaultValue: 'Import an X84 offer or enter a bid to see the price mirror.' })}
      />
    );
  }
  const issues = (m.validation ?? []).filter((r) => !r.passed);

  return (
    <Card className="p-4" data-testid="price-mirror">
      <p className="mb-3 text-xs text-content-tertiary">
        {t('tendering.mirror_summary', {
          defaultValue: '{{lines}} lines, {{missing}} missing prices, {{outliers}} prices {{pct}}% or more from the median',
          lines: m.totals.line_count,
          missing: m.totals.missing_prices,
          outliers: m.totals.outliers,
          pct: m.outlier_threshold_pct,
        })}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-content-tertiary">
              <th className="py-1 pr-3">{t('tendering.mirror_col_oz', { defaultValue: 'Item' })}</th>
              <th className="py-1 pr-3">{t('tendering.mirror_col_text', { defaultValue: 'Description' })}</th>
              <th className="py-1 pr-3 text-right">{t('tendering.mirror_col_min', { defaultValue: 'Lowest' })}</th>
              <th className="py-1 pr-3 text-right">{t('tendering.mirror_col_median', { defaultValue: 'Median' })}</th>
              {m.bidders.map((b) => (
                <th key={b.bid_id} className="py-1 pr-3 text-right">
                  {b.company_name}
                  {!b.comparable && (
                    <span className="block text-2xs font-normal">
                      {t('tendering.mirror_other_currency', { defaultValue: 'other currency ({{cur}})', cur: b.currency })}
                    </span>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {m.rows.map((r) => (
              <tr key={r.position_id ?? r.ordinal} className="border-t border-border-light">
                <td className="py-1.5 pr-3 font-mono text-xs">{r.ordinal}</td>
                <td className="py-1.5 pr-3">{r.description}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{rate(r.min_rate)}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{rate(r.median_rate)}</td>
                {r.bids.map((c) => (
                  <td key={c.bid_id} className={`py-1.5 pr-3 text-right tabular-nums ${cellClass(c)}`} data-flag={c.flag ?? ''}>
                    {c.flag && (
                      <>
                        {c.flag === 'high' ? (
                          <ArrowUp size={12} className="mr-0.5 inline" aria-hidden="true" />
                        ) : (
                          <ArrowDown size={12} className="mr-0.5 inline" aria-hidden="true" />
                        )}
                        <span className="sr-only">
                          {c.flag === 'high'
                            ? t('tendering.outlier_high', { defaultValue: 'High outlier vs median' })
                            : t('tendering.outlier_low', { defaultValue: 'Low outlier vs median' })}
                          {': '}
                        </span>
                      </>
                    )}
                    {rate(c.rate)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-border-light text-xs">
              <td colSpan={4} className="py-1.5 pr-3 font-medium">
                {t('tendering.mirror_missing_row', { defaultValue: 'Lines without a price' })}
              </td>
              {m.bidders.map((b) => (
                <td key={b.bid_id} className="py-1.5 pr-3 text-right tabular-nums">
                  {b.missing}
                </td>
              ))}
            </tr>
          </tfoot>
        </table>
      </div>
      {issues.length > 0 && (
        <ul className="mt-3 space-y-1 text-xs text-semantic-warning" data-testid="mirror-issues">
          {issues.map((r, i) => (
            <li key={`${r.rule_id}-${r.element_ref}-${i}`}>{r.message}</li>
          ))}
        </ul>
      )}
    </Card>
  );
}
