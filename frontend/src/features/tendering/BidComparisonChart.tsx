// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList, fmtPercent } from '@/shared/lib/formatters';
import { formatCompactCurrency } from '@/shared/lib/money';
import { unpricedLineCount } from './analysis';
import { comparableBidIds, type SectionSubtotal } from './comparisonView';
import { getNumberLocale } from '@/stores/usePreferencesStore';

/* ── Types ─────────────────────────────────────────────────────────────── */

interface BidTotal {
  bid_id: string;
  company_name: string;
  total: number;
  currency: string;
  /** Null when the distance to the budget cannot be stated. */
  deviation_pct: number | null;
  matched_lines?: number;
  total_lines?: number;
  /** Lines left out of ``total``; read from the coverage when absent. */
  unpriced?: number;
  /** Whether the bid may be named the lowest; a complete bid may. */
  rankable?: boolean;
}

const leftOut = (b: BidTotal) => b.unpriced ?? unpricedLineCount(b);
const canBeLowest = (b: BidTotal) => b.rankable ?? leftOut(b) === 0;

interface BidComparisonChartProps {
  bidTotals: BidTotal[];
  budgetTotal: number;
  currency: string;
  /** What a partial chart covers; absent when it shows whole bids. */
  coverage?: string;
}

/* ── Helpers ───────────────────────────────────────────────────────────── */

const CHART_PADDING_TOP = 40;
const CHART_PADDING_BOTTOM = 80;
const CHART_PADDING_LEFT = 80;
const CHART_PADDING_RIGHT = 24;
const BAR_GAP_RATIO = 0.3;
const MIN_CHART_HEIGHT = 300;
// The bottom strip the legend used to be drawn in, inside the SVG.
const LEGEND_STRIP = 20;
const TICK_COUNT = 5;

function formatCompact(amount: number, currency: string): string {
  // currency may be "", which renders a clean number with no symbol rather
  // than a wrong one (task #217).
  return formatCompactCurrency(amount, currency);
}

function formatFull(amount: number, currency: string): string {
  const code = (currency || '').trim().toUpperCase();
  // NEVER hard-fallback to EUR (task #217): render a symbol-less number
  // when the currency is unknown.
  if (!/^[A-Z]{3}$/.test(code)) {
    return new Intl.NumberFormat(getNumberLocale(), {
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
    }).format(amount);
  }
  try {
    return new Intl.NumberFormat(getNumberLocale(), {
      style: 'currency',
      currency: code,
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${amount.toFixed(0)} ${code}`;
  }
}

function getBarColor(
  total: number,
  lowestTotal: number,
  highestTotal: number,
  bidCount: number,
  rankable: boolean,
): string {
  if (bidCount <= 1) return 'var(--color-oe-blue, #3b82f6)';
  if (rankable && total === lowestTotal) return 'var(--oe-success, #15803d)';
  if (total === highestTotal) return 'var(--oe-error, #dc2626)';
  return 'var(--color-oe-blue, #3b82f6)';
}

function niceNum(range: number, round: boolean): number {
  const exponent = Math.floor(Math.log10(range));
  const fraction = range / Math.pow(10, exponent);
  let niceFraction: number;
  if (round) {
    if (fraction < 1.5) niceFraction = 1;
    else if (fraction < 3) niceFraction = 2;
    else if (fraction < 7) niceFraction = 5;
    else niceFraction = 10;
  } else {
    if (fraction <= 1) niceFraction = 1;
    else if (fraction <= 2) niceFraction = 2;
    else if (fraction <= 5) niceFraction = 5;
    else niceFraction = 10;
  }
  return niceFraction * Math.pow(10, exponent);
}

function computeYAxis(maxValue: number): { min: number; max: number; step: number } {
  if (maxValue <= 0) return { min: 0, max: 100, step: 20 };
  const range = niceNum(maxValue * 1.15, false);
  const step = niceNum(range / TICK_COUNT, true);
  const max = Math.ceil(maxValue * 1.15 / step) * step;
  return { min: 0, max, step };
}

/* ── Component ─────────────────────────────────────────────────────────── */

export function BidComparisonChart({
  bidTotals,
  budgetTotal,
  currency,
  coverage,
}: BidComparisonChartProps) {
  const { t } = useTranslation();
  const svgRef = useRef<SVGSVGElement>(null);
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  const [svgWidth, setSvgWidth] = useState(600);

  // A single value axis can only honestly compare bids quoted in the SAME
  // currency — plotting EUR and USD bars side by side on one axis labelled
  // with one currency silently treats 1 EUR = 1 USD. So we pick a single
  // "comparison currency" (the one carried by the most bids, falling back to
  // the project currency) and plot only those bids, surfacing a notice for
  // any bids excluded because they are in a different currency.
  const { chartCurrency, plottedBids, excludedCount, excludedCurrencies } =
    useMemo(() => {
      const norm = (c: string) => (c || '').trim().toUpperCase();
      const counts = new Map<string, number>();
      for (const b of bidTotals) {
        const c = norm(b.currency);
        if (c) counts.set(c, (counts.get(c) ?? 0) + 1);
      }
      const projectCcy = norm(currency);
      let dominant = projectCcy;
      let best = -1;
      for (const [c, n] of counts) {
        if (n > best || (n === best && c === projectCcy)) {
          best = n;
          dominant = c;
        }
      }
      // When no bid carries a currency at all, fall back to plotting every
      // bid (legacy behavior) under the project currency label.
      const anyCurrency = counts.size > 0;
      const plotted = anyCurrency
        ? bidTotals.filter((b) => norm(b.currency) === dominant)
        : bidTotals;
      const excluded = bidTotals.length - plotted.length;
      const excludedCcys = anyCurrency
        ? [...new Set(bidTotals
            .filter((b) => norm(b.currency) !== dominant)
            .map((b) => norm(b.currency))
            .filter(Boolean))]
        : [];
      return {
        chartCurrency: anyCurrency ? dominant : projectCcy,
        plottedBids: plotted,
        excludedCount: excluded,
        excludedCurrencies: excludedCcys,
      };
    }, [bidTotals, currency]);

  const containerNodeRef = useRef<HTMLDivElement | null>(null);

  const containerRef = useCallback((node: HTMLDivElement | null) => {
    containerNodeRef.current = node;
    if (node) setSvgWidth(node.clientWidth);
  }, []);

  useEffect(() => {
    const node = containerNodeRef.current;
    if (!node || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setSvgWidth(entry.contentRect.width);
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const { lowestTotal, highestTotal, yAxis, chartArea, bars, budgetY } = useMemo(() => {
    const allValues = plottedBids.map((b) => b.total);
    // Only a complete bid can be the lowest: one that left lines unpriced is
    // cheaper by exactly what it left out. NaN matches no bar.
    const completeValues = plottedBids.filter(canBeLowest).map((b) => b.total);
    const lowest = completeValues.length > 0 ? Math.min(...completeValues) : Number.NaN;
    const highest = allValues.length > 0 ? Math.max(...allValues) : 0;

    const maxVal = Math.max(highest, budgetTotal);
    const yAx = computeYAxis(maxVal);

    const area = {
      x: CHART_PADDING_LEFT,
      y: CHART_PADDING_TOP,
      width: svgWidth - CHART_PADDING_LEFT - CHART_PADDING_RIGHT,
      height: MIN_CHART_HEIGHT - CHART_PADDING_TOP - CHART_PADDING_BOTTOM,
    };

    const barCount = plottedBids.length;
    const totalBarWidth = barCount > 0 ? area.width / barCount : area.width;
    const barWidth = totalBarWidth * (1 - BAR_GAP_RATIO);
    const gapWidth = totalBarWidth * BAR_GAP_RATIO;

    const barsArr = plottedBids.map((bid, i) => {
      const barHeight = yAx.max > 0 ? (bid.total / yAx.max) * area.height : 0;
      return {
        x: area.x + i * totalBarWidth + gapWidth / 2,
        y: area.y + area.height - Math.max(barHeight, 0),
        width: Math.max(barWidth, 0),
        height: Math.max(barHeight, 0),
        bid,
      };
    });

    const budgetYPos =
      yAx.max > 0
        ? area.y + area.height - (budgetTotal / yAx.max) * area.height
        : area.y + area.height;

    return {
      lowestTotal: lowest,
      highestTotal: highest,
      yAxis: yAx,
      chartArea: area,
      bars: barsArr,
      budgetY: budgetYPos,
    };
  }, [plottedBids, budgetTotal, svgWidth]);

  const yTicks = useMemo(() => {
    const ticks: number[] = [];
    for (let v = yAxis.min; v <= yAxis.max; v += yAxis.step) {
      ticks.push(v);
    }
    return ticks;
  }, [yAxis]);

  if (plottedBids.length === 0) {
    return null;
  }

  return (
    <div className="mb-4">
      <h5 className="text-xs font-semibold text-content-secondary uppercase tracking-wider mb-3">
        {t('tendering.bid_totals_chart', 'Bid Totals Overview')}
        {chartCurrency && (
          <span className="ml-2 font-normal normal-case text-content-tertiary">
            ({chartCurrency})
          </span>
        )}
      </h5>
      <CoverageNote text={coverage} />
      {excludedCount > 0 && (
        <p className="mb-2 text-xs text-semantic-warning">
          {t('tendering.chart_mixed_currency', {
            defaultValue:
              '{{count}} bid(s) in {{currencies}} are not shown - bids in a different currency cannot be plotted on the {{base}} axis without conversion.',
            count: excludedCount,
            currencies: fmtList(excludedCurrencies),
            base: chartCurrency,
          })}
        </p>
      )}
      <div ref={containerRef} className="w-full">
        <svg
          ref={svgRef}
          width={svgWidth}
          height={MIN_CHART_HEIGHT - LEGEND_STRIP}
          className="select-none"
          role="img"
          aria-label={t('tendering.bid_comparison_chart_label', 'Bar chart comparing bid totals')}
        >
          {/* Y-axis grid lines and labels */}
          {yTicks.map((tick) => {
            const y =
              chartArea.y +
              chartArea.height -
              (yAxis.max > 0 ? (tick / yAxis.max) * chartArea.height : 0);
            return (
              <g key={tick}>
                <line
                  x1={chartArea.x}
                  y1={y}
                  x2={chartArea.x + chartArea.width}
                  y2={y}
                  stroke="var(--color-border-light, #e5e7eb)"
                  strokeWidth={1}
                />
                <text
                  x={chartArea.x - 8}
                  y={y + 4}
                  textAnchor="end"
                  className="text-2xs"
                  fill="var(--color-content-tertiary, #9ca3af)"
                >
                  {formatCompact(tick, chartCurrency)}
                </text>
              </g>
            );
          })}

          {/* Budget reference line */}
          {budgetTotal > 0 && (
            <g>
              <line
                x1={chartArea.x}
                y1={budgetY}
                x2={chartArea.x + chartArea.width}
                y2={budgetY}
                stroke="var(--oe-warning, #f59e0b)"
                strokeWidth={1.5}
                strokeDasharray="6 4"
              />
              <text
                x={chartArea.x + chartArea.width + 2}
                y={budgetY - 6}
                className="text-2xs font-medium"
                fill="var(--oe-warning, #f59e0b)"
                textAnchor="end"
              >
                {t('tendering.budget', 'Budget')}
              </text>
            </g>
          )}

          {/* Bars */}
          {bars.map((bar, i) => {
            const color = getBarColor(
              bar.bid.total,
              lowestTotal,
              highestTotal,
              plottedBids.length,
              canBeLowest(bar.bid),
            );
            const missing = leftOut(bar.bid);
            const deviation = bar.bid.deviation_pct;
            const isHovered = hoveredIndex === i;
            return (
              <g
                key={bar.bid.bid_id}
                onMouseEnter={() => setHoveredIndex(i)}
                onMouseLeave={() => setHoveredIndex(null)}
                className="cursor-pointer"
              >
                {/* Bar */}
                <rect
                  x={bar.x}
                  y={bar.y}
                  width={bar.width}
                  height={Math.max(bar.height, 1)}
                  rx={3}
                  fill={color}
                  opacity={isHovered ? 1 : 0.85}
                  className="transition-opacity duration-150"
                  stroke={missing > 0 ? 'var(--oe-warning, #f59e0b)' : undefined}
                  strokeWidth={missing > 0 ? 2 : undefined}
                  strokeDasharray={missing > 0 ? '5 3' : undefined}
                />
                {missing > 0 && (
                  <text
                    x={bar.x + bar.width / 2}
                    y={chartArea.y + chartArea.height + 32}
                    textAnchor="middle"
                    className="text-2xs font-semibold"
                    fill="var(--oe-warning, #f59e0b)"
                    data-testid="bid-chart-incomplete"
                  >
                    {t('tendering.compare.not_priced_n', { defaultValue: 'Not priced: {{n}}', n: missing })}
                  </text>
                )}

                {/* Deviation label above bar */}
                {deviation !== null && <text
                  x={bar.x + bar.width / 2}
                  y={bar.y - 8}
                  textAnchor="middle"
                  className="text-2xs font-semibold"
                  fill={
                    // Below budget by what it left out is no saving.
                    deviation < -0.1 && missing === 0
                      ? 'var(--oe-success, #15803d)'
                      : deviation > 0.1
                        ? 'var(--oe-error, #dc2626)'
                        : 'var(--color-content-tertiary, #9ca3af)'
                  }
                >
                  {deviation > 0 ? '+' : ''}
                  {fmtPercent(deviation)}
                </text>}

                {/* Company name on X axis */}
                <text
                  x={bar.x + bar.width / 2}
                  y={chartArea.y + chartArea.height + 16}
                  textAnchor="middle"
                  className="text-2xs font-medium"
                  fill="var(--color-content-primary, #1f2937)"
                >
                  {bar.bid.company_name.length > 14
                    ? `${bar.bid.company_name.slice(0, 12)}...`
                    : bar.bid.company_name}
                </text>

                {/* Hover tooltip */}
                {isHovered && (
                  <g>
                    <rect
                      x={bar.x + bar.width / 2 - 70}
                      y={bar.y - 44}
                      width={140}
                      height={28}
                      rx={6}
                      fill="var(--color-surface-primary, #ffffff)"
                      stroke="var(--color-border, #d1d5db)"
                      strokeWidth={1}
                      filter="drop-shadow(0 2px 4px rgba(0,0,0,0.08))"
                    />
                    <text
                      x={bar.x + bar.width / 2}
                      y={bar.y - 26}
                      textAnchor="middle"
                      className="text-2xs font-semibold"
                      fill="var(--color-content-primary, #1f2937)"
                    >
                      {formatFull(bar.bid.total, bar.bid.currency)}
                    </text>
                  </g>
                )}
              </g>
            );
          })}

          {/* X-axis base line */}
          <line
            x1={chartArea.x}
            y1={chartArea.y + chartArea.height}
            x2={chartArea.x + chartArea.width}
            y2={chartArea.y + chartArea.height}
            stroke="var(--color-border, #d1d5db)"
            strokeWidth={1}
          />

        </svg>
        {/* Legend. HTML rather than SVG text at fixed x offsets: a translated
            label is as long as its language makes it ("Niedrigstes" ran into
            "Höchstes"), and a flex row with a gap never overlaps. */}
        {(plottedBids.length > 1 || budgetTotal > 0) && (
          <div
            className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-content-secondary"
            style={{ paddingLeft: chartArea.x }}
            data-testid="bid-chart-legend"
          >
            {plottedBids.length > 1 && (
              <>
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--oe-success, #15803d)' }} />
                  {t('tendering.lowest', 'Lowest')}
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--oe-error, #dc2626)' }} />
                  {t('tendering.highest', 'Highest')}
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--color-oe-blue, #3b82f6)' }} />
                  {t('tendering.other', 'Other')}
                </span>
              </>
            )}
            {budgetTotal > 0 && (
              <span className="inline-flex items-center gap-1">
                <span className="inline-block w-5 border-t-[1.5px] border-dashed" style={{ borderColor: 'var(--oe-warning, #f59e0b)' }} />
                {t('tendering.budget_line', 'Budget')}
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/** Says that a chart covers a selection, so nobody reads it as whole bids. */
function CoverageNote({ text }: { text?: string }) {
  const { t } = useTranslation();
  if (!text) return null;
  return (
    <p className="mb-2 text-xs text-content-secondary" data-testid="bid-chart-coverage">
      <span className="font-semibold text-semantic-warning">
        {t('tendering.compare.partial_total', { defaultValue: 'Partial totals, not whole bids' })}
      </span>{' '}
      ({text})
    </p>
  );
}

/** Bidders side by side per section, with our estimate, all on one scale. */
export function SectionComparisonChart({
  sections,
  currency,
  coverage,
}: {
  sections: (Pick<SectionSubtotal, 'id' | 'totals'> & { label: string })[];
  currency: string;
  coverage?: string;
}) {
  const { t } = useTranslation();
  const code = (c: string) => (c || '').trim().toUpperCase();
  const all = sections[0]?.totals.bids ?? [];
  const comparable = comparableBidIds(all);
  const excluded = all.filter((b) => !comparable.has(b.bid_id));
  // One axis carries one currency; an estimate in another one is left off it.
  const axis = code(all.find((b) => comparable.has(b.bid_id) && b.currency)?.currency ?? '') || code(currency);
  const showEstimate = !code(currency) || axis === code(currency);
  const max = Math.max(
    0,
    ...sections.flatMap((s) => [
      showEstimate ? Number(s.totals.budget) : 0,
      ...s.totals.bids.filter((b) => comparable.has(b.bid_id)).map((b) => Number(b.total)),
    ]),
  );
  const width = (v: number) => `${max > 0 ? Math.max(0, (v / max) * 100) : 0}%`;
  if (sections.length === 0) return null;

  return (
    <div className="mb-4" data-testid="section-chart">
      <h5 className="mb-2 text-xs font-semibold text-content-secondary">
        {t('tendering.compare.view_sections', { defaultValue: 'Section totals' })} {axis && `(${axis})`}
      </h5>
      <CoverageNote text={coverage} />
      {excluded.length > 0 && (
        <p className="mb-2 text-xs text-semantic-warning">
          {t('tendering.chart_mixed_currency', {
            defaultValue:
              '{{count}} bid(s) in {{currencies}} are not shown - bids in a different currency cannot be plotted on the {{base}} axis without conversion.',
            count: excluded.length,
            currencies: fmtList([...new Set(excluded.map((b) => b.currency))]),
            base: axis,
          })}
        </p>
      )}
      <div className="max-h-96 space-y-3 overflow-y-auto">
        {sections.map((s) => (
          <div key={s.id || '-'} data-testid="section-chart-group">
            <div className="mb-0.5 truncate text-xs font-medium text-content-primary" title={s.label}>
              {s.label}
            </div>
            {[
              ...(showEstimate
                ? [{ id: 'estimate', name: t('tendering.compare.our_estimate', { defaultValue: 'Our estimate' }), total: s.totals.budget, missing: 0, color: 'var(--oe-warning, #f59e0b)' }]
                : []),
              ...s.totals.bids
                .filter((b) => comparable.has(b.bid_id))
                .map((b) => ({
                  id: b.bid_id,
                  name: b.company_name,
                  total: b.total,
                  missing: b.missing,
                  color: s.totals.lowestBidId === b.bid_id ? 'var(--oe-success, #15803d)' : 'var(--color-oe-blue, #3b82f6)',
                })),
            ].map((bar) => (
              <div key={bar.id} className="flex items-center gap-2 text-2xs" data-testid={`section-bar-${bar.id}`}>
                <span className="w-32 shrink-0 truncate text-content-secondary" title={bar.name}>
                  {bar.name}
                </span>
                <span className="h-2.5 min-w-0 flex-1">
                  <span
                    className={`block h-full rounded-sm ${bar.missing > 0 ? 'border border-dashed border-semantic-warning opacity-50' : ''}`}
                    style={{ width: width(Number(bar.total)), background: bar.color }}
                  />
                </span>
                <span className="w-44 shrink-0 text-right tabular-nums">
                  {formatFull(Number(bar.total), axis)}
                  {bar.missing > 0 && (
                    <span className="ml-1 font-medium text-semantic-warning">
                      {t('tendering.compare.not_priced_n', { defaultValue: 'Not priced: {{n}}', n: bar.missing })}
                    </span>
                  )}
                </span>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
