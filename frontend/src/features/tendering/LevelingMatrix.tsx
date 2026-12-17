// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Bid leveling matrix — rows = reference BOQ lines, columns = bids. Each
 * cell shows the raw vs leveled price for one (line × bidder) pair and is
 * colour-coded against the line's median across bids:
 *
 *   >1.2× median → red   (likely over-priced)
 *   <0.8× median → green (likely under-priced)
 *
 * Empty cells (the bid omitted that line) get an "imputed" badge. A
 * "Run leveling" CTA triggers the backend recompute and refreshes the
 * matrix in place.
 */

import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  BarChart3,
  Building2,
  Calculator,
  Scale,
} from 'lucide-react';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  SkeletonTable,
} from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import { localizedUnitCode } from '@/shared/lib/unitLabels';
import { getLevelingMatrix, levelBids, type LevelingMatrixCell as LevelingMatrixCellData } from './api';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { currencyFractionDigits, formatCurrency as formatMoney } from '@/shared/lib/money';

interface Props {
  packageId: string;
  currency: string;
}

/** A plain grouped number to a caller-chosen number of decimals.
 *
 *  The default of two belongs to the reference quantity beside each line,
 *  which is a physical measurement and has nothing to do with any currency.
 *  Every money cell passes {@link currencyFractionDigits} instead, so the
 *  column is written to the minor units the currency actually has. */
function formatNumber(n: number, decimals = 2): string {
  return new Intl.NumberFormat(getNumberLocale(), {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(n);
}

/** Format a leveled amount with its currency, for the totals row.
 *
 *  This used to build its own formatter pinned to zero decimals at both ends
 *  while the cells above it were written to two, so the footer of a euro
 *  package read "1.235 €" directly under rows reading "1.234,56" - a total
 *  rounded away from the very figures it sums, in the same column. The pair
 *  of literal zeroes was also a claim about every currency reaching this
 *  screen, which is the same override that commit 8bbd6daf3 removed from six
 *  other surfaces.
 *
 *  How many decimals a currency has is a property of the currency, so the
 *  shared formatter owns it. Nothing here decides which currency gets how
 *  many; this only stops contradicting the answer. The rest of the policy is
 *  unchanged and is the shared formatter's policy too: a blank or malformed
 *  code renders a bare grouped number and never a substituted one. */
function formatCurrency(amount: number, currency?: string): string {
  return formatMoney(amount, currency);
}

function median(values: number[]): number {
  const nonzero = values.filter((v) => v > 0);
  if (nonzero.length === 0) return 0;
  const sorted = [...nonzero].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[mid - 1]! + sorted[mid]!) / 2
    : sorted[mid]!;
}

function cellColorClass(value: number, rowMedian: number): string {
  if (value <= 0 || rowMedian <= 0) return 'text-content-primary';
  const ratio = value / rowMedian;
  if (ratio > 1.2) return 'text-semantic-error font-semibold';
  if (ratio < 0.8) return 'text-semantic-success font-semibold';
  return 'text-content-primary';
}

/** What an imputed cell says about where its rate came from. */
export function imputedLabel(
  cell: Pick<LevelingMatrixCellData, 'imputed_rule' | 'imputed_from'>,
  t: ReturnType<typeof useTranslation>['t'],
): string {
  if (cell.imputed_rule === 'median_of_bids') {
    return t('tendering.leveling.imputed_median', {
      defaultValue: 'Imputed: median of {{count}} bids',
      count: cell.imputed_from ?? 0,
    });
  }
  if (cell.imputed_rule === 'reference_rate') {
    return t('tendering.leveling.imputed_reference', { defaultValue: 'Imputed: estimate rate' });
  }
  if (cell.imputed_rule === 'none') {
    return t('tendering.leveling.imputed_none', { defaultValue: 'Imputed: no rate to use' });
  }
  return t('tendering.leveling.imputed', 'Imputed');
}

function statusBadge(
  cell: Pick<LevelingMatrixCellData, 'status' | 'imputed_rule' | 'imputed_from'>,
  t: ReturnType<typeof useTranslation>['t'],
) {
  const status = cell.status;
  if (status === 'imputed') {
    return (
      <Badge variant="warning" size="sm">
        {imputedLabel(cell, t)}
      </Badge>
    );
  }
  if (status === 'scaled') {
    return (
      <Badge variant="blue" size="sm">
        {t('tendering.leveling.scaled', 'Scaled')}
      </Badge>
    );
  }
  return null;
}

export function LevelingMatrix({ packageId, currency }: Props) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  // Issue #270: the reference quantity beside each line is a physical quantity;
  // show it in the user's measurement system. The leveled money totals are
  // invariant and are never converted.
  const q = useDisplayQuantity();

  const {
    data: matrix,
    isLoading,
    isError,
  } = useQuery({
    queryKey: ['tendering-leveling-matrix', packageId],
    queryFn: () => getLevelingMatrix(packageId),
  });

  const runMutation = useMutation({
    mutationFn: () => levelBids(packageId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ['tendering-leveling-matrix', packageId],
      });
      queryClient.invalidateQueries({
        queryKey: ['tendering-package', packageId],
      });
      addToast({
        type: 'success',
        title: t('tendering.leveling.run_success', {
          defaultValue: 'Bid leveling complete',
        }),
      });
    },
    onError: (error: Error) => {
      addToast({
        type: 'error',
        title: t('toasts.error', { defaultValue: 'Error' }),
        message: error.message,
      });
    },
  });

  // The matrix is computed in the package currency (authoritative). Fall back
  // to the project currency prop only when the backend did not report one.
  const matrixCurrency = matrix?.currency || currency;

  // A column is written in one currency from its cells to its total. The
  // footer already read the bid's own code, so deriving the cells' digit
  // count from the package code instead would reintroduce the very mismatch
  // this table was fixed for, one bid wide, whenever the two differ. Keyed by
  // bid so both ends of a column ask the same question.
  const columnCurrency = useMemo(() => {
    const m = new Map<string, string>();
    for (const bs of matrix?.bid_summaries ?? []) {
      m.set(bs.bid_id, bs.currency || matrixCurrency);
    }
    return m;
  }, [matrix, matrixCurrency]);

  const rowMedians = useMemo(() => {
    if (!matrix) return new Map<string, number>();
    const m = new Map<string, number>();
    for (const row of matrix.rows) {
      const key = `${row.position_id ?? ''}|${row.line_code}`;
      m.set(key, median(row.cells.map((c) => c.leveled_total)));
    }
    return m;
  }, [matrix]);

  if (isLoading) {
    return (
      <div className="mt-4">
        <SkeletonTable rows={4} columns={4} />
      </div>
    );
  }

  if (isError) {
    return (
      <Card className="mt-4 py-10">
        <EmptyState
          icon={<AlertTriangle size={28} strokeWidth={1.5} />}
          title={t('common.error', { defaultValue: 'Error' })}
          description={t('tendering.leveling.load_error', {
            defaultValue:
              'Failed to load the leveling matrix. Please try again.',
          })}
        />
      </Card>
    );
  }

  return (
    <Card className="mt-4">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h4 className="text-sm font-semibold text-content-primary flex items-center gap-2">
            <Scale size={16} className="text-oe-blue" />
            {t('tendering.leveling.title', 'Bid Leveling')}
            {matrixCurrency && (
              <Badge variant="neutral" size="sm">
                {matrixCurrency}
              </Badge>
            )}
          </h4>
          <p className="mt-1 text-xs text-content-secondary">
            {t('tendering.leveling.subtitle_median', {
              defaultValue:
                'Normalize competing bids onto the reference BOQ. A line a bidder left unpriced is filled with the median rate the other bids gave that line (else the estimate rate), so a short quote cannot win on price.',
            })}
          </p>
        </div>
        <Button
          variant="primary"
          size="sm"
          icon={<Calculator size={14} />}
          loading={runMutation.isPending}
          onClick={() => runMutation.mutate()}
        >
          {t('tendering.leveling.run', 'Run Leveling')}
        </Button>
      </div>

      {/* Off-currency exclusion notice — leveling normalises every bid onto
          the same reference quantities and never blends currencies, so bids
          quoted in a currency other than the package currency are dropped. */}
      {matrix && matrix.excluded_off_currency > 0 && (
        <div className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg/30 px-3 py-2 text-xs text-content-secondary">
          <AlertTriangle
            size={14}
            className="mt-0.5 shrink-0 text-semantic-warning"
          />
          <span>
            {t('tendering.leveling.excluded_currency', {
              defaultValue:
                '{{count}} bid(s) excluded: quoted in a different currency than the package ({{currency}}). Leveling never blends currencies; re-quote or FX-convert them first.',
              count: matrix.excluded_off_currency,
              currency: matrixCurrency || '-',
            })}
          </span>
        </div>
      )}

      {!matrix || matrix.rows.length === 0 ? (
        <EmptyState
          icon={<BarChart3 size={28} strokeWidth={1.5} />}
          title={t('tendering.leveling.empty_title', {
            defaultValue: 'No reference lines',
          })}
          description={t('tendering.leveling.empty_desc', {
            defaultValue:
              'Link the package to a BOQ and add bids, then run leveling to see the matrix.',
          })}
        />
      ) : (
        <>
          {/* Bid summary chips */}
          {matrix.bid_summaries.length > 0 && (
            <div className="mb-4 flex flex-wrap gap-2">
              {matrix.bid_summaries.map((bs) => (
                <div
                  key={bs.bid_id}
                  className="rounded-lg border border-border-light bg-surface-secondary/40 px-3 py-2"
                >
                  <div className="flex items-center gap-2">
                    <Building2
                      size={12}
                      className="text-content-tertiary"
                    />
                    <span className="text-xs font-semibold text-content-primary">
                      {bs.company_name}
                    </span>
                  </div>
                  <div className="mt-1 flex items-center gap-3 text-2xs">
                    <span className="text-content-secondary">
                      {t('tendering.leveling.raw', 'Raw')}:{' '}
                      <span className="tabular-nums text-content-primary">
                        {formatCurrency(Number(bs.raw_amount), bs.currency || matrixCurrency)}
                      </span>
                    </span>
                    <span className="text-content-secondary">
                      {t('tendering.leveling.leveled', 'Leveled')}:{' '}
                      <span className="tabular-nums font-semibold text-content-primary">
                        {formatCurrency(
                          Number(bs.leveled_amount),
                          bs.currency || matrixCurrency,
                        )}
                      </span>
                    </span>
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-2xs text-content-tertiary">
                    <span>{bs.matched_lines}m</span>
                    <span>·</span>
                    <span>{bs.scaled_lines}s</span>
                    <span>·</span>
                    <span>{bs.imputed_lines}i</span>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Matrix */}
          <div className="overflow-x-auto relative">
            <table className="oe-table">
              <thead className="sticky top-0 z-10">
                <tr>
                  <th className="sticky left-0 z-20">
                    {t('tendering.leveling.line', 'Line')}
                  </th>
                  <th className="text-right">
                    {t('tendering.leveling.reference', 'Reference')}
                  </th>
                  {matrix.bid_summaries.map((bs) => (
                    <th
                      key={bs.bid_id}
                      className="text-right"
                    >
                      <span className="flex items-center justify-end gap-1.5">
                        <Building2
                          size={12}
                          className="text-content-tertiary"
                        />
                        {bs.company_name}
                      </span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {matrix.rows.map((row, idx) => {
                  const key = `${row.position_id ?? ''}|${row.line_code}`;
                  const m = rowMedians.get(key) ?? 0;
                  return (
                    <tr
                      key={`${key}-${idx}`}
                      className="group"
                    >
                      <td className="sticky left-0 group-hover:bg-surface-secondary/30">
                        {row.line_code && (
                          <span className="text-xs text-content-tertiary mr-2 tabular-nums">
                            {row.line_code}
                          </span>
                        )}
                        <span className="text-content-primary">
                          {row.description || '-'}
                        </span>
                        <span className="ml-2 text-xs text-content-tertiary">
                          {(() => {
                            const d = q.convert(row.reference_quantity, row.unit || '');
                            // The unit as the BOQ editor shows it (m², psch), not the stored token.
                            const unit = row.unit ? localizedUnitCode(d.unit, i18n.language) : '';
                            return `${formatNumber(d.value)} ${unit}`.trim();
                          })()}
                        </span>
                      </td>
                      <td className="whitespace-nowrap text-right tabular-nums text-content-secondary">
                        {/* Money, so the digit count is the currency's. The
                            footer under this column sums exactly these cells
                            and asks the same code. */}
                        {formatNumber(
                          row.reference_total,
                          currencyFractionDigits(matrixCurrency),
                        )}
                      </td>
                      {row.cells.map((cell) => (
                        <td
                          key={`${key}-${cell.bid_id}`}
                          className="whitespace-nowrap text-right tabular-nums"
                        >
                          <div className="flex items-center justify-end gap-1.5">
                            <span className={cellColorClass(cell.leveled_total, m)}>
                              {cell.leveled_total > 0
                                ? formatNumber(
                                    cell.leveled_total,
                                    currencyFractionDigits(
                                      columnCurrency.get(cell.bid_id) ?? matrixCurrency,
                                    ),
                                  )
                                : '-'}
                            </span>
                            {statusBadge(cell, t)}
                          </div>
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr className="border-t-2 bg-surface-secondary/30">
                  <td className="sticky left-0">
                    {t('tendering.leveling.total_leveled', 'TOTAL LEVELED')}
                  </td>
                  <td className="whitespace-nowrap text-right tabular-nums">
                    {/* Reference total */}
                    {formatCurrency(
                      matrix.rows.reduce(
                        (s, r) => s + r.reference_total, 0,
                      ),
                      matrixCurrency,
                    )}
                  </td>
                  {matrix.bid_summaries.map((bs) => (
                    <td
                      key={`total-${bs.bid_id}`}
                      className="whitespace-nowrap text-right tabular-nums"
                    >
                      {formatCurrency(
                        Number(bs.leveled_amount),
                        columnCurrency.get(bs.bid_id) ?? matrixCurrency,
                      )}
                    </td>
                  ))}
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}
    </Card>
  );
}
