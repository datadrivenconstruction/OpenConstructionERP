// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
/**
 * Dashboard widget registry - which component draws which widget type.
 *
 * Mirrors the backend registry (`GET /bi-dashboards/widget-types`): the
 * backend decides which types may be stored, this map decides how each one
 * renders. A module contributes a widget by calling `registerWidget` at
 * import time; an unregistered type still renders, through the fallback card
 * of whoever calls `getWidget`.
 */

import type { ComponentType } from 'react';
import type { DrillPath, WidgetRenderResult } from './api';

/** What every widget renderer receives. */
export interface WidgetRenderProps {
  widget: WidgetRenderResult;
  /** The headline value as a number (0 when absent). */
  value: number;
  currency: string | null;
  /** History points for charts, oldest first. */
  trendValues: number[];
  /** Dashboard cross-filter is on and the widget has a drill path. */
  drillable: boolean;
  drillPath: DrillPath | null;
  /** Click on the whole card applies the widget's cross-filter. */
  onCardClick?: () => void;
  onCellClick?: (row?: Record<string, unknown>) => void;
}

export interface WidgetDefinition {
  code: string;
  /** i18n key and English default for the type's name in pickers. */
  labelKey: string;
  defaultLabel: string;
  /** Takes both grid columns (tables, breakdowns). */
  spanFull?: boolean;
  /** Offered in the "Add widget" picker. */
  addable?: boolean;
  component: ComponentType<WidgetRenderProps>;
}

const REGISTRY = new Map<string, WidgetDefinition>();

/** Register (or replace) the renderer for a widget type. */
export function registerWidget(definition: WidgetDefinition): void {
  REGISTRY.set(definition.code, definition);
}

export function getWidget(code: string | null | undefined): WidgetDefinition | undefined {
  return code ? REGISTRY.get(code) : undefined;
}

/**
 * Types the "Add widget" picker offers, in registration order. With
 * `serverCodes` (the backend's registered types) a type the backend would
 * refuse is left out.
 */
export function listAddableWidgets(serverCodes?: readonly string[] | null): WidgetDefinition[] {
  const allowed = serverCodes && serverCodes.length > 0 ? new Set(serverCodes) : null;
  return [...REGISTRY.values()].filter((d) => d.addable && (!allowed || allowed.has(d.code)));
}

/** One bar of a breakdown: a group name and the number drawn for it. */
export interface BreakdownBar {
  key: string;
  value: number;
}

function numberOf(raw: unknown, valueKey?: string | null): number | null {
  if (typeof raw === 'number') return Number.isFinite(raw) ? raw : null;
  if (typeof raw === 'string') {
    const n = Number(raw);
    return Number.isFinite(n) ? n : null;
  }
  if (raw && typeof raw === 'object') {
    const rec = raw as Record<string, unknown>;
    const pick = valueKey ? rec[valueKey] : (rec['value'] ?? rec['pct'] ?? rec['total']);
    return numberOf(pick);
  }
  return null;
}

/**
 * The bars a `breakdown_bar` widget draws: the `groupKey` mapping of the
 * breakdown (or its first mapping), biggest first, capped at `maxBars`.
 */
export function breakdownBars(
  breakdown: Record<string, unknown> | undefined,
  groupKey?: string | null,
  valueKey?: string | null,
  maxBars = 12,
): BreakdownBar[] {
  if (!breakdown) return [];
  const source = groupKey
    ? breakdown[groupKey]
    : Object.values(breakdown).find((v) => v && typeof v === 'object' && !Array.isArray(v));
  if (!source || typeof source !== 'object' || Array.isArray(source)) return [];
  const bars: BreakdownBar[] = [];
  for (const [key, raw] of Object.entries(source as Record<string, unknown>)) {
    const value = numberOf(raw, valueKey);
    if (value !== null) bars.push({ key, value });
  }
  return bars.sort((a, b) => b.value - a.value).slice(0, Math.max(1, maxBars));
}

/** A drill link with the clicked group appended as a query parameter. */
export function drillHref(link: string, param?: string | null, groupValue?: string | null): string {
  if (!param || groupValue == null || groupValue === '') return link;
  const sep = link.includes('?') ? '&' : '?';
  return `${link}${sep}${encodeURIComponent(param)}=${encodeURIComponent(groupValue)}`;
}

/** Only in-app routes are followed; anything else is ignored. */
export function isInternalLink(link: unknown): link is string {
  return typeof link === 'string' && link.startsWith('/') && !link.startsWith('//') && !link.includes('\\');
}
