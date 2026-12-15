// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers of the AI takeoff review panel. */
import { fmtFixed } from '@/shared/lib/formatters';
import type { AiCandidate, AiProfile } from './aiTakeoffApi';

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

export function toSuggestion(c: AiCandidate, runId: string, group: string): ViewerSuggestion & { group: string } {
  const value = c.type === 'count' ? (c.count ?? c.points.length) : (c.value ?? 0);
  return {
    id: `aip_${runId}_${c.id}`,
    serverId: c.id,
    type: c.type,
    points: c.points.map((p) => ({ x: p.x, y: p.y })),
    value: Number(value) || 0,
    unit: c.unit,
    label: c.value == null && c.type !== 'count' ? '' : `${fmtFixed(Number(value), c.type === 'count' ? 0 : 2)} ${c.unit}`,
    annotation: c.annotation || c.group_name,
    page: c.page,
    group,
    suggested: true,
    confidence: c.confidence ?? undefined,
  };
}
