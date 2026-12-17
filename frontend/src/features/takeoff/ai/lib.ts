// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers of the AI takeoff review panel. */
import { fmtFixed, fmtList } from '@/shared/lib/formatters';
import type { MeasurementSystem } from '@/stores/usePreferencesStore';
import { convertQuantity } from '../lib/takeoff-display-units';
import type { AiCandidate, AiProfile, AiRunFilter } from './aiTakeoffApi';

export type CandidateFilter = 'all' | 'confident' | 'unsure' | 'decided';

export function filterCandidates(list: AiCandidate[], f: CandidateFilter): AiCandidate[] {
  switch (f) {
    case 'confident':
      return list.filter((c) => c.review_status === 'proposed' && !c.unsure);
    case 'unsure':
      return list.filter((c) => c.review_status === 'proposed' && c.unsure);
    case 'decided':
      return list.filter((c) => c.review_status !== 'proposed');
    default:
      return list;
  }
}

/** Ids a bulk "accept" may send without acknowledging doubt: proposed, not unsure, has a quantity. */
export function safeAcceptIds(list: AiCandidate[]): string[] {
  return list.filter((c) => c.review_status === 'proposed' && !c.unsure && c.value != null).map((c) => c.id);
}

export function countByStatus(list: AiCandidate[]): { proposed: number; confirmed: number; rejected: number; unsure: number } {
  const out = { proposed: 0, confirmed: 0, rejected: 0, unsure: 0 };
  for (const c of list) {
    out[c.review_status] += 1;
    if (c.review_status === 'proposed' && c.unsure) out.unsure += 1;
  }
  return out;
}

/** Classes of the profile whose geometry fits the candidate (an area cannot become a count). */
export function classesFor(profile: AiProfile | undefined, c: AiCandidate) {
  const want = c.type === 'distance' ? 'length' : c.type;
  return (profile?.classes ?? []).filter((k) => k.geometry === want);
}

export function isTerminalRun(status: string): boolean {
  return ['review', 'applied', 'failed', 'cancelled', 'undone'].includes(status);
}

export function costLabel(usd: number): string {
  return usd > 0 && usd < 0.01 ? '< $0.01' : `$${fmtFixed(usd, 2)}`;
}

/** Shape the viewer drops on the canvas as a provisional suggestion. */
export interface ViewerSuggestion {
  id: string;
  serverId: string;
  type: 'area' | 'distance' | 'count';
  points: { x: number; y: number }[];
  value: number;
  unit: string;
  label: string;
  annotation: string;
  page: number;
  suggested: true;
  confidence?: number;
}

/** A candidate's quantity in the unit system the canvas uses; stored values stay metric. */
export function candidateQuantity(c: Pick<AiCandidate, 'value' | 'unit'>, system: MeasurementSystem, digits = 2): string | null {
  if (c.value == null) return null;
  const d = convertQuantity(Number(c.value), c.unit, system);
  return `${fmtFixed(d.value, digits)} ${d.unit}`;
}

/** Proposed candidates bucketed by class, for accept or reject per class. */
export function proposedByClass(list: AiCandidate[]): { key: string; label: string; ids: string[] }[] {
  const out = new Map<string, { key: string; label: string; ids: string[] }>();
  for (const c of list) {
    if (c.review_status !== 'proposed') continue;
    const key = c.class_key ?? '';
    const row = out.get(key) ?? { key, label: c.group_name, ids: [] };
    row.ids.push(c.id);
    out.set(key, row);
  }
  return [...out.values()];
}

/** Dropped-candidate reasons, largest first. */
export function droppedReasons(f: AiRunFilter | null | undefined): [string, number][] {
  return Object.entries(f?.dropped ?? {}).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
}

export function toSuggestion(
  c: AiCandidate,
  runId: string,
  group: string,
  system: MeasurementSystem = 'metric',
): ViewerSuggestion & { group: string } {
  const value = c.type === 'count' ? (c.count ?? c.points.length) : (c.value ?? 0);
  return {
    id: `aip_${runId}_${c.id}`,
    serverId: c.id,
    type: c.type,
    points: c.points.map((p) => ({ x: p.x, y: p.y })),
    value: Number(value) || 0,
    unit: c.unit,
    label:
      c.value == null && c.type !== 'count'
        ? ''
        : c.type === 'count'
          ? `${fmtFixed(Number(value), 0)} ${c.unit}`
          : (candidateQuantity(c, system) ?? ''),
    annotation: c.annotation || c.group_name,
    page: c.page,
    group,
    suggested: true,
    confidence: c.confidence ?? undefined,
  };
}

/** One item of the review: its candidates, the summed quantity and how many disagree with the drawing. */
export interface CandidateGroup {
  key: string;
  label: string;
  unit: string;
  total: number;
  flagged: number;
  items: AiCandidate[];
}

export function groupCandidates(list: AiCandidate[]): CandidateGroup[] {
  const map = new Map<string, CandidateGroup>();
  for (const c of list) {
    const key = c.class_key || c.group_name || 'unclassified';
    let g = map.get(key);
    if (!g) {
      g = { key, label: c.group_name || key, unit: c.review?.unit || c.unit, total: 0, flagged: 0, items: [] };
      map.set(key, g);
    }
    g.items.push(c);
    const q = c.review?.quantity ?? (c.type === 'count' ? c.count : c.value);
    if (q != null && c.review_status !== 'rejected') g.total = Math.round((g.total + Number(q)) * 1000) / 1000;
    if (c.review?.label_flag) g.flagged += 1;
  }
  return [...map.values()];
}

/** "3-5, 8" -> [3, 4, 5, 8]; anything that is not a page number is ignored. */
export function parsePagesInput(text: string): number[] {
  const out = new Set<number>();
  for (const part of text.split(',')) {
    const m = part.trim().match(/^(\d+)\s*(?:-|–)\s*(\d+)$|^(\d+)$/);
    if (!m) continue;
    const lo = Number(m[1] ?? m[3]);
    const hi = Number(m[2] ?? m[3]);
    for (let n = Math.min(lo, hi); n <= Math.max(lo, hi) && n - lo < 200; n += 1) if (n > 0) out.add(n);
  }
  return [...out].sort((a, b) => a - b);
}

/** Accepted candidates not yet in a bill: what "send to BOQ" will create positions for. */
export function sendableIds(list: AiCandidate[]): string[] {
  return list.filter((c) => c.review_status === 'confirmed' && !c.linked_boq_position_id).map((c) => c.id);
}

/** Short text of a run's overrides, e.g. "only: path lights · ignore: existing hardscape". */
export function overridesSummary(o: Record<string, unknown> | undefined | null): string {
  if (!o) return '';
  const parts: string[] = [];
  for (const [k, v] of Object.entries(o)) {
    if (v == null || (Array.isArray(v) && v.length === 0)) continue;
    if (k === 'classes' && typeof v === 'object') {
      for (const [name, change] of Object.entries(v as Record<string, Record<string, unknown>>)) {
        parts.push(`${name}: ${fmtList(Object.entries(change).map(([a, b]) => `${a} ${String(b)}`))}`);
      }
    } else parts.push(`${k}: ${Array.isArray(v) ? fmtList(v.map(String)) : String(v)}`);
  }
  return parts.join(' · ');
}

export const DISCIPLINE_ORDER = ['site', 'structure', 'envelope', 'interiors', 'mep', 'energy', 'buildings'];

/** i18n key of a built-in profile name; custom profiles keep the name an admin typed. */
export function profileNameKey(p: AiProfile): string | null {
  return p.origin === 'custom' ? null : `takeoff_ai.trade.${p.key}`;
}

/** Enabled profiles grouped by discipline in a fixed order, filtered by a search on name, key or class. */
export function groupProfiles(
  profiles: AiProfile[],
  query: string,
  label: (p: AiProfile) => string = (p) => p.name,
): { discipline: string; profiles: AiProfile[] }[] {
  const q = query.trim().toLowerCase();
  const hit = (p: AiProfile) =>
    !q || [label(p), p.name, p.key, ...p.classes.map((c) => c.label)].some((s) => s.toLowerCase().includes(q));
  const map = new Map<string, AiProfile[]>();
  for (const p of profiles) {
    if (!p.enabled || !hit(p)) continue;
    const d = p.discipline || 'other';
    map.set(d, [...(map.get(d) ?? []), p]);
  }
  const rank = (d: string) => (DISCIPLINE_ORDER.indexOf(d) + 1 || 99);
  return [...map.entries()]
    .sort((a, b) => rank(a[0]) - rank(b[0]))
    .map(([discipline, list]) => ({ discipline, profiles: list.sort((a, b) => label(a).localeCompare(label(b))) }));
}
