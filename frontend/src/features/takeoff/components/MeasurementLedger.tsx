// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Measurement Ledger — sortable, filterable table of ALL measurements.
 *
 * Rendered in the right sidebar when the "Ledger" tab is active.  Uses
 * the pure helpers in `lib/takeoff-ledger.ts` for sort/filter/subtotal
 * math so the component itself stays purely presentational.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  FileSpreadsheet,
  Filter,
  HelpCircle,
  Link2,
  ListPlus,
  X,
} from 'lucide-react';
import { MEASURE_ICON } from '@/shared/ui/icons/conceptIcons';
import type { Measurement } from '../lib/takeoff-types';
import {
  emptyFilter,
  filterMeasurements,
  groupSubtotals,
  ledgerToCsv,
  sortMeasurements,
  typeGrandTotals,
  uniqueFilterOptions,
  withOrdinals,
  type GroupSubtotal,
  type LedgerFilter,
  type LedgerSortColumn,
  type SortDirection,
} from '../lib/takeoff-ledger';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { convertQuantity } from '../lib/takeoff-display-units';
import { formatCountQuantity, formatQuantity } from '../lib/measurement-format';
import { displayGroupName } from '../lib/group-labels';
import { localizedUnitCode } from '@/shared/lib/unitLabels';
import {
  effectiveQuantity,
  effectiveUnit,
  isWallMeasurement,
  quantityAdjustmentLabel,
  wallOpeningsCount,
} from '../lib/takeoff-quantity';

export interface MeasurementLedgerProps {
  measurements: Measurement[];
  /** Map of group name → hex color, for the row chip. */
  groupColorMap: Readonly<Record<string, string>>;
  /** Called when a row is clicked — parent navigates to the measurement. */
  onRowClick?: (measurement: Measurement) => void;
  /** Current selection, to highlight the matching row. */
  selectedMeasurementId?: string | null;
  /** Per-measurement "Add to BOQ" action. When provided, a trailing
   *  action column appears on measurable rows (distance / polyline /
   *  area / volume / count) so a calibrated measurement can be pushed
   *  into a BOQ position straight from the ledger. */
  onAddToBoq?: (measurement: Measurement) => void;
  /** Bulk "Add all to BOQ" over the currently filtered, linkable rows
   *  (unconfirmed AI suggestions and annotation rows are excluded). */
  onAddAllToBoq?: (measurements: Measurement[]) => void;
  /** Per-measurement "Create RFI" action. When provided, a second trailing
   *  action button appears on linkable rows so an estimator can raise a
   *  request for information tied to the measurement straight from the
   *  ledger. Gated the same way as {@link onAddToBoq}. */
  onCreateRfi?: (measurement: Measurement) => void;
}

/** Measurement types that carry a pushable quantity. Annotation types
 *  (cloud / arrow / text / rectangle / highlight) have no value to send
 *  to a BOQ. Mirrors the backend's measurable-type set. */
const LINKABLE_TYPES: ReadonlySet<string> = new Set([
  'distance',
  'polyline',
  'area',
  'volume',
  'count',
]);

/** A row the BOQ actions apply to: measurable type, human-confirmed. */
function isLinkable(m: Measurement): boolean {
  return LINKABLE_TYPES.has(m.type) && !m.suggested;
}

/** Column definitions — i18n key, sort key, right-alignment.  Labels
 *  are resolved at render time so the table follows the active locale. */
const COLUMNS: {
  key: LedgerSortColumn;
  i18nKey: string;
  fallback: string;
  align: 'left' | 'right';
}[] = [
  { key: 'ordinal', i18nKey: 'takeoff_viewer.col_ordinal', fallback: '#', align: 'right' },
  { key: 'type', i18nKey: 'takeoff_viewer.col_type', fallback: 'Type', align: 'left' },
  { key: 'annotation', i18nKey: 'takeoff_viewer.col_annotation', fallback: 'Annotation', align: 'left' },
  { key: 'group', i18nKey: 'takeoff_viewer.col_group', fallback: 'Group', align: 'left' },
  { key: 'value', i18nKey: 'takeoff_viewer.col_value', fallback: 'Value', align: 'right' },
  { key: 'unit', i18nKey: 'takeoff_viewer.col_unit', fallback: 'Unit', align: 'left' },
  { key: 'page', i18nKey: 'takeoff_viewer.col_page', fallback: 'Page', align: 'right' },
];

export function MeasurementLedger({
  measurements,
  groupColorMap,
  onRowClick,
  selectedMeasurementId,
  onAddToBoq,
  onAddAllToBoq,
  onCreateRfi,
}: MeasurementLedgerProps) {
  const { t, i18n } = useTranslation();
  // Display the canonical-metric quantities in the user's preferred system.
  // Storage stays metric (D-TKC-016); this only converts at the view +
  // CSV-export boundary, matching how QuantityDisplay reads the preference.
  const measurementSystem = usePreferencesStore((s) => s.measurementSystem);
  const [sortCol, setSortCol] = useState<LedgerSortColumn>('ordinal');
  const [sortDir, setSortDir] = useState<SortDirection>('asc');
  const [filter, setFilter] = useState<LedgerFilter>(emptyFilter());
  const [showFilters, setShowFilters] = useState(false);

  const options = useMemo(() => uniqueFilterOptions(measurements), [measurements]);

  const filtered = useMemo(
    () => filterMeasurements(measurements, filter),
    [measurements, filter],
  );

  const sorted = useMemo(
    () => sortMeasurements(filtered, sortCol, sortDir),
    [filtered, sortCol, sortDir],
  );

  const rows = useMemo(() => withOrdinals(sorted), [sorted]);
  const footers = useMemo(() => typeGrandTotals(sorted), [sorted]);

  /** Rows the bulk "Add all to BOQ" action applies to (respects the
   *  active filters so "add all" means "add everything I'm looking at"). */
  const linkableRows = useMemo(() => sorted.filter(isLinkable), [sorted]);
  const hasActionColumn = Boolean(onAddToBoq) || Boolean(onCreateRfi);
  const columnCount = COLUMNS.length + (hasActionColumn ? 1 : 0);

  // Build a grouped structure so we can slot subtotal rows between groups.
  const rowsByGroup = useMemo(() => {
    const map = new Map<string, typeof rows>();
    for (const row of rows) {
      const g = row.measurement.group || 'General';
      if (!map.has(g)) map.set(g, []);
      map.get(g)!.push(row);
    }
    return Array.from(map.entries());
  }, [rows]);

  const subtotals = useMemo(() => groupSubtotals(sorted), [sorted]);
  const subtotalByGroup = useMemo(() => {
    const map = new Map<string, typeof subtotals[number]>();
    for (const s of subtotals) map.set(s.group, s);
    return map;
  }, [subtotals]);

  /* ── Scroll the selected row into view + brief flash ──────────────────
   * Triggered when ``selectedMeasurementId`` changes from outside (e.g.
   * the /markups deep-link or programmatic selection from the viewer
   * canvas). The flash class is removed after the CSS animation has had
   * time to play so a subsequent re-select on the same row re-runs it. */
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!selectedMeasurementId) return;
    const container = scrollContainerRef.current;
    if (!container) return;
    const row = container.querySelector<HTMLTableRowElement>(
      `tr[data-measurement-id="${CSS.escape(selectedMeasurementId)}"]`,
    );
    if (!row) return;
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    row.classList.add('ledger-row-flash');
    const timer = window.setTimeout(() => {
      row.classList.remove('ledger-row-flash');
    }, 1600);
    return () => window.clearTimeout(timer);
  }, [selectedMeasurementId, rows]);

  const toggleSort = (col: LedgerSortColumn) => {
    if (sortCol === col) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortCol(col);
      setSortDir('asc');
    }
  };

  const toggleInSet = <T,>(set: Set<T>, value: T): Set<T> => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    return next;
  };

  const clearFilters = () =>
    setFilter({ groups: new Set(), types: new Set(), pages: new Set() });

  const hasFilters =
    filter.groups.size > 0 || filter.types.size > 0 || filter.pages.size > 0;

  const handleExport = () => {
    const csv = ledgerToCsv(sorted, measurementSystem);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `takeoff-ledger-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div
      className="rounded-md border border-border/80 bg-surface-primary/80 backdrop-blur-sm p-3 shadow-sm"
      data-testid="measurement-ledger"
    >
      <div className="flex items-center justify-between mb-2 gap-2">
        <p className="text-xs font-semibold text-content-primary">
          {t('takeoff_viewer.ledger', { defaultValue: 'Ledger' })}{' '}
          <span className="text-content-tertiary tabular-nums">
            ({rows.length}/{measurements.length})
          </span>
        </p>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setShowFilters((v) => !v)}
            className={clsx(
              'flex items-center gap-1 px-1.5 py-1 rounded text-2xs transition-colors',
              showFilters || hasFilters
                ? 'bg-oe-blue/10 text-oe-blue border border-oe-blue/30'
                : 'hover:bg-surface-secondary text-content-tertiary border border-transparent',
            )}
            aria-pressed={showFilters}
            data-testid="ledger-filter-toggle"
          >
            <Filter size={10} />
            {t('takeoff_viewer.filters', { defaultValue: 'Filters' })}
            {hasFilters && (
              <span className="ml-0.5 h-1.5 w-1.5 rounded-full bg-oe-blue" />
            )}
          </button>
          <button
            type="button"
            onClick={handleExport}
            disabled={rows.length === 0}
            className="flex items-center gap-1 px-1.5 py-1 rounded text-2xs hover:bg-surface-secondary text-content-tertiary disabled:opacity-40 disabled:pointer-events-none transition-colors"
            title={t('takeoff_viewer.export_filtered_csv', {
              defaultValue: 'Export filtered view as CSV',
            })}
            data-testid="ledger-export-csv"
          >
            <FileSpreadsheet size={10} />
            CSV
          </button>
          {onAddAllToBoq && (
            <button
              type="button"
              onClick={() => onAddAllToBoq(linkableRows)}
              disabled={linkableRows.length === 0}
              className="flex items-center gap-1 px-1.5 py-1 rounded text-2xs bg-oe-blue/10 text-oe-blue border border-oe-blue/30 hover:bg-oe-blue/20 disabled:opacity-40 disabled:pointer-events-none transition-colors"
              title={t('takeoff_viewer.ledger_add_all_to_boq_hint', {
                defaultValue:
                  'Send every filtered measurement to a BOQ as new positions',
              })}
              data-testid="ledger-add-all-to-boq"
            >
              <ListPlus size={12} aria-hidden />
              {t('takeoff_viewer.ledger_add_all_to_boq', {
                defaultValue: 'Add to BOQ',
              })}{' '}
              ({linkableRows.length})
            </button>
          )}
        </div>
      </div>

      {showFilters && (
        <div
          className="mb-2 rounded border border-border-light bg-surface-secondary/50 p-2 space-y-1.5"
          data-testid="ledger-filters"
        >
          <FilterChipGroup
            label={t('takeoff_viewer.filter_groups', { defaultValue: 'Groups' })}
            options={options.groups}
            active={filter.groups}
            onToggle={(v) =>
              setFilter((f) => ({ ...f, groups: toggleInSet(f.groups, v) }))
            }
            renderLabel={(g) => g}
            dataTestId="filter-group"
          />
          <FilterChipGroup
            label={t('takeoff_viewer.filter_types', { defaultValue: 'Types' })}
            options={options.types}
            active={filter.types}
            onToggle={(v) =>
              setFilter((f) => ({ ...f, types: toggleInSet(f.types, v) }))
            }
            renderLabel={(tp) => tp}
            dataTestId="filter-type"
          />
          <FilterChipGroup
            label={t('takeoff_viewer.filter_pages', { defaultValue: 'Pages' })}
            options={options.pages}
            active={filter.pages}
            onToggle={(v) =>
              setFilter((f) => ({ ...f, pages: toggleInSet(f.pages, v) }))
            }
            renderLabel={(p) => `p${p}`}
            dataTestId="filter-page"
          />
          {hasFilters && (
            <button
              type="button"
              onClick={clearFilters}
              className="flex items-center gap-1 text-2xs text-content-tertiary hover:text-content-primary transition-colors"
            >
              <X size={9} />
              {t('takeoff_viewer.clear_filters', { defaultValue: 'Clear filters' })}
            </button>
          )}
        </div>
      )}

      {measurements.length === 0 ? (
        <p
          className="text-xs text-content-tertiary py-6 text-center"
          data-testid="ledger-empty"
        >
          {t('takeoff_viewer.ledger_empty', {
            defaultValue: 'No measurements yet - pick a tool to start.',
          })}
        </p>
      ) : (
        <div ref={scrollContainerRef} className="max-h-[500px] overflow-auto">
          <table
            className="oe-table-compact text-2xs tabular-nums"
            data-testid="ledger-table"
          >
            <thead className="sticky top-0 backdrop-blur-sm z-10">
              <tr>
                {COLUMNS.map((col) => {
                  const isActive = sortCol === col.key;
                  const Arrow =
                    isActive && sortDir === 'asc'
                      ? ArrowUp
                      : isActive && sortDir === 'desc'
                        ? ArrowDown
                        : ArrowUpDown;
                  const label = t(col.i18nKey, { defaultValue: col.fallback });
                  return (
                    <th
                      key={col.key}
                      onClick={() => toggleSort(col.key)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          toggleSort(col.key);
                        }
                      }}
                      tabIndex={0}
                      role="columnheader"
                      scope="col"
                      aria-sort={
                        isActive
                          ? sortDir === 'asc'
                            ? 'ascending'
                            : 'descending'
                          : 'none'
                      }
                      className={clsx(
                        'px-1.5 py-1 font-semibold text-content-secondary cursor-pointer select-none hover:bg-surface-secondary transition-colors',
                        'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 focus-visible:ring-inset',
                        col.align === 'right' ? 'text-right' : 'text-left',
                      )}
                      data-testid={`ledger-header-${col.key}`}
                      data-sort={isActive ? sortDir : undefined}
                    >
                      <span className="inline-flex items-center gap-0.5">
                        {label}
                        <Arrow
                          size={9}
                          aria-hidden
                          className={clsx(
                            'shrink-0',
                            isActive ? 'text-oe-blue' : 'text-content-quaternary',
                          )}
                        />
                      </span>
                    </th>
                  );
                })}
                {hasActionColumn && (
                  <th
                    scope="col"
                    className="text-right"
                    aria-label={t('takeoff_viewer.col_actions', {
                      defaultValue: 'Actions',
                    })}
                    data-testid="ledger-header-actions"
                  />
                )}
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td
                    colSpan={columnCount}
                    className="text-center text-content-tertiary"
                    data-testid="ledger-no-matches"
                  >
                    {t('takeoff_viewer.ledger_no_matches', {
                      defaultValue: 'No measurements match the current filters.',
                    })}
                  </td>
                </tr>
              )}
              {rowsByGroup.map(([group, groupRows]) => {
                const color = groupColorMap[group] ?? '#3B82F6';
                const sub = subtotalByGroup.get(group);
                return (
                  <GroupRows
                    key={group}
                    group={group}
                    groupRows={groupRows}
                    color={color}
                    subtotal={sub}
                    selectedId={selectedMeasurementId ?? null}
                    onRowClick={onRowClick}
                    onAddToBoq={onAddToBoq}
                    onCreateRfi={onCreateRfi}
                    measurementSystem={measurementSystem}
                  />
                );
              })}
            </tbody>
            {footers.length > 0 && (
              <tfoot className="border-t-2 border-border bg-surface-secondary/40">
                {footers.map((gt) => {
                  const disp = convertQuantity(gt.total, gt.unit, measurementSystem);
                  return (
                  <tr
                    key={gt.type}
                    data-testid="ledger-grand-total"
                    data-type={gt.type}
                  >
                    <td className="text-right text-content-tertiary" />
                    <td className="capitalize">
                      {t('takeoff_viewer.total_of_type', {
                        defaultValue: 'Total {{type}}',
                        type: gt.type,
                      })}
                    </td>
                    <td className="text-content-tertiary">
                      {gt.count} {t('takeoff_viewer.items', { defaultValue: 'items' })}
                    </td>
                    <td />
                    <td className="text-right">
                      {/* Count totals are whole pieces (K-14). */}
                      {gt.type === 'count'
                        ? formatCountQuantity(disp.value)
                        : formatQuantity(disp.value)}
                    </td>
                    <td className="text-content-secondary">
                      {localizedUnitCode(disp.unit, i18n.language)}
                    </td>
                    <td />
                    {hasActionColumn && <td />}
                  </tr>
                  );
                })}
              </tfoot>
            )}
          </table>
        </div>
      )}
    </div>
  );
}

/** Rows for a single group, followed by subtotal rows (one per unit). */
function GroupRows({
  group,
  groupRows,
  color,
  subtotal,
  selectedId,
  onRowClick,
  onAddToBoq,
  onCreateRfi,
  measurementSystem,
}: {
  group: string;
  groupRows: { ordinal: number; measurement: Measurement }[];
  color: string;
  subtotal?: GroupSubtotal;
  selectedId: string | null;
  onRowClick?: (m: Measurement) => void;
  onAddToBoq?: (m: Measurement) => void;
  onCreateRfi?: (m: Measurement) => void;
  measurementSystem: import('@/stores/usePreferencesStore').MeasurementSystem;
}) {
  const { t, i18n } = useTranslation();
  const hasRowActions = Boolean(onAddToBoq) || Boolean(onCreateRfi);
  return (
    <>
      {groupRows.map(({ ordinal, measurement }) => {
        const selected = selectedId === measurement.id;
        // Reported (effective) quantity: folds slope / wastage / typical-
        // multiplier and the opening-deduction sign, so the row reconciles with
        // the net subtotal below and matches the export.
        const signed = effectiveQuantity(measurement);
        const adjustment = quantityAdjustmentLabel(measurement);
        // Paired with the REPORTED unit: a wall row reads m², not m.
        const disp = convertQuantity(signed, effectiveUnit(measurement) || '', measurementSystem);
        const isWall = isWallMeasurement(measurement);
        const openingCount = isWall ? wallOpeningsCount(measurement) : 0;
        return (
          <tr
            key={measurement.id}
            onClick={() => onRowClick?.(measurement)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onRowClick?.(measurement);
              }
            }}
            tabIndex={0}
            role="row"
            aria-selected={selected}
            className={clsx(
              'border-b border-border-light cursor-pointer transition-colors',
              'focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40 focus-visible:ring-inset',
              selected ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary/60',
            )}
            data-testid="ledger-row"
            data-measurement-id={measurement.id}
            data-selected={selected}
          >
            <td className="px-1.5 py-1 text-right text-content-tertiary font-mono">
              {ordinal}
            </td>
            <td className="px-1.5 py-1 capitalize">
              {measurement.type}
              {measurement.isDeduction && (
                <span
                  className="ml-1 text-2xs font-semibold uppercase text-semantic-error"
                  data-testid="ledger-deduction-badge"
                >
                  {t('takeoff_viewer.deduction', { defaultValue: 'deduction' })}
                </span>
              )}
              {isWall && (
                <span
                  className="ml-1 text-2xs font-semibold uppercase text-oe-blue"
                  data-testid="ledger-wall-badge"
                  title={t('takeoff_wall.ledger_badge_hint', {
                    defaultValue: 'Wall area: length x height, minus openings',
                  })}
                >
                  {openingCount > 0
                    ? t('takeoff_wall.ledger_badge_openings', {
                        defaultValue: 'wall, {{count}} openings',
                        count: openingCount,
                      })
                    : t('takeoff_wall.ledger_badge', { defaultValue: 'wall' })}
                </span>
              )}
              {adjustment && (
                <span
                  className="ml-1 text-2xs font-semibold text-oe-blue tabular-nums"
                  data-testid="ledger-adjustment-badge"
                  title={t('takeoff_viewer.adjustment_hint', {
                    defaultValue:
                      'Reported quantity adjusted (slope / wastage / typical multiplier)',
                  })}
                >
                  {adjustment}
                </span>
              )}
            </td>
            <td
              className="px-1.5 py-1 text-content-primary truncate max-w-[140px]"
              title={measurement.annotation}
            >
              {(() => {
                const TypeIcon = MEASURE_ICON[measurement.type];
                return TypeIcon ? (
                  <>
                    <TypeIcon size={12} className="mr-1 inline text-content-tertiary" aria-hidden />
                    <span className="sr-only">
                      {t(`takeoff_viewer.tool_${measurement.type}`, { defaultValue: measurement.type })}
                      {': '}
                    </span>
                  </>
                ) : null;
              })()}
              {measurement.annotation || '—'}
            </td>
            <td className="px-1.5 py-1">
              <span className="inline-flex items-center gap-1">
                <span
                  className="h-2 w-2 rounded-full shrink-0"
                  style={{ backgroundColor: color }}
                />
                {displayGroupName(group)}
              </span>
            </td>
            <td
              className={clsx(
                'px-1.5 py-1 text-right font-mono',
                measurement.isDeduction && 'text-semantic-error',
              )}
            >
              {/* Voids display as a negative so the column reconciles with the
                  net subtotal below (gross - openings). Value is shown in the
                  user's measurement system (stored metric, D-TKC-016). Counts
                  are whole pieces, never "17,00" (K-14). */}
              {measurement.type === 'count'
                ? formatCountQuantity(disp.value)
                : formatQuantity(disp.value)}
            </td>
            <td className="px-1.5 py-1 text-content-secondary">
              {localizedUnitCode(disp.unit, i18n.language)}
            </td>
            <td className="px-1.5 py-1 text-right text-content-tertiary">{measurement.page}</td>
            {hasRowActions && (
              <td className="px-1 py-1 text-end">
                {isLinkable(measurement) && (
                  <span className="inline-flex items-center justify-end gap-0.5">
                    {onAddToBoq && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onAddToBoq(measurement);
                        }}
                        className={clsx(
                          'p-0.5 rounded transition-colors',
                          measurement.linkedPositionId
                            ? 'text-semantic-success hover:bg-semantic-success-bg'
                            : 'text-content-tertiary hover:text-oe-blue hover:bg-oe-blue/10',
                        )}
                        aria-label={t('takeoff_viewer.ledger_add_to_boq', {
                          defaultValue: 'Add to BOQ',
                        })}
                        title={
                          measurement.linkedPositionId
                            ? t('takeoff_viewer.ledger_relink_to_boq', {
                                // "ordinal" is a reserved i18next option
                                // (ordinal plurals) - use posOrdinal.
                                defaultValue:
                                  'Linked to {{posOrdinal}} - re-link or unlink',
                                posOrdinal: measurement.linkedPositionOrdinal ?? '',
                              })
                            : t('takeoff_viewer.ledger_add_to_boq_hint', {
                                defaultValue:
                                  "Send this measurement's quantity to a BOQ position",
                              })
                        }
                        data-testid="ledger-add-to-boq"
                      >
                        <Link2 size={12} />
                      </button>
                    )}
                    {onCreateRfi && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onCreateRfi(measurement);
                        }}
                        className="p-0.5 rounded text-content-tertiary hover:text-oe-blue hover:bg-oe-blue/10 transition-colors"
                        aria-label={t('takeoff_crosslink.create_rfi', {
                          defaultValue: 'Create RFI',
                        })}
                        title={t('takeoff_crosslink.create_rfi_hint', {
                          defaultValue: 'Raise an RFI tied to this measurement',
                        })}
                        data-testid="ledger-create-rfi"
                      >
                        <HelpCircle size={12} />
                      </button>
                    )}
                  </span>
                )}
              </td>
            )}
          </tr>
        );
      })}
      {subtotal && Object.keys(subtotal.totals).length > 0 && (
        <>
          {Object.entries(subtotal.totals).map(([unit, total]) => {
            const disp = convertQuantity(total, unit, measurementSystem);
            const isCount = subtotal.countOnly[unit] === true;
            return (
            <tr
              key={`${group}-subtotal-${unit}`}
              className="bg-surface-secondary/40 border-b border-border-light italic"
              data-testid="ledger-subtotal"
              data-group={group}
              data-unit={disp.unit}
            >
              <td />
              <td className="px-1.5 py-1 text-content-tertiary">
                {t('takeoff_viewer.subtotal', { defaultValue: 'subtotal' })}
              </td>
              <td className="px-1.5 py-1 text-content-secondary">
                {displayGroupName(group)} · {subtotal.count}
              </td>
              <td />
              <td className="px-1.5 py-1 text-right font-semibold text-content-primary">
                {isCount ? formatCountQuantity(disp.value) : formatQuantity(disp.value)}
              </td>
              <td className="px-1.5 py-1 text-content-secondary">
                {localizedUnitCode(disp.unit, i18n.language)}
              </td>
              <td />
              {hasRowActions && <td />}
            </tr>
            );
          })}
        </>
      )}
    </>
  );
}

function FilterChipGroup<T extends string | number>({
  label,
  options,
  active,
  onToggle,
  renderLabel,
  dataTestId,
}: {
  label: string;
  options: T[];
  active: Set<T>;
  onToggle: (value: T) => void;
  renderLabel: (value: T) => string;
  dataTestId: string;
}) {
  if (options.length === 0) return null;
  return (
    <div>
      <p className="text-2xs font-semibold uppercase tracking-wider text-content-tertiary mb-0.5">
        {label}
      </p>
      <div className="flex flex-wrap gap-1">
        {options.map((opt) => {
          const on = active.has(opt);
          return (
            <button
              key={String(opt)}
              type="button"
              onClick={() => onToggle(opt)}
              className={clsx(
                'px-1.5 py-0.5 rounded-full text-2xs border transition-colors',
                on
                  ? 'bg-oe-blue/15 text-oe-blue border-oe-blue/30'
                  : 'bg-surface-primary text-content-secondary border-border hover:border-oe-blue/40',
              )}
              data-testid={dataTestId}
              data-value={String(opt)}
              data-active={on}
            >
              {renderLabel(opt)}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default MeasurementLedger;
