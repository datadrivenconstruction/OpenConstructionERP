// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Typed reading of the origin record an agent proposal carries
 * (`ChatAction.provenance`). The wire value is free-form JSON, so every part is
 * checked here once; components then rely on plain, complete shapes.
 */
import type { ChatAction } from '@/features/erp-chat/actions';

export type EvidenceStatus = 'verified' | 'unverified' | 'missing';
export type GroundingLevel = 'verified' | 'flagged';
export type ClaimStatus = 'verified' | 'flagged' | 'ungrounded';

export interface AgentEvidence {
  kind: string;
  id: string;
  page: number | null;
  bbox: number[] | null;
  quote: string | null;
  value: string | null;
  status: EvidenceStatus;
  label: string | null;
  /** In-app path (`/takeoff?...`, `/boq/<id>?highlight=...`), never an absolute URL. */
  url: string | null;
}

export interface GroundingClaim {
  field: string;
  value: string;
  status: ClaimStatus;
  source: string | null;
}

export interface Grounding {
  level: GroundingLevel;
  claims: GroundingClaim[];
  untracedInRationale: string[];
}

export interface AgentActor {
  kind: string;
  tokenPrefix: string | null;
  role: string | null;
  client: string | null;
}

export interface AgentReview {
  by: string | null;
  at: string | null;
  decision: 'approved' | 'rejected';
  note: string | null;
}

export interface AgentProvenance {
  actor: AgentActor | null;
  method: string | null;
  evidence: AgentEvidence[];
  grounding: Grounding | null;
  reviewed: AgentReview | null;
}

const EMPTY: AgentProvenance = { actor: null, method: null, evidence: [], grounding: null, reviewed: null };

function rec(v: unknown): Record<string, unknown> | null {
  return typeof v === 'object' && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

function text(v: unknown): string | null {
  if (typeof v === 'number' && Number.isFinite(v)) return String(v);
  return typeof v === 'string' && v.trim() ? v : null;
}

/** An in-app path only: a link that leaves the app (or a script) is dropped. */
export function safeInAppPath(url: string | null): string | null {
  if (!url) return null;
  return url.startsWith('/') && !url.startsWith('//') ? url : null;
}

function readEvidence(v: unknown): AgentEvidence | null {
  const r = rec(v);
  const id = r && text(r.id);
  if (!r || !id) return null;
  const status = r.status === 'verified' || r.status === 'missing' ? r.status : 'unverified';
  const bbox =
    Array.isArray(r.bbox) && r.bbox.length === 4 && r.bbox.every((n) => typeof n === 'number')
      ? (r.bbox as number[])
      : null;
  return {
    kind: text(r.kind) ?? 'document',
    id,
    page: typeof r.page === 'number' && r.page >= 1 ? r.page : null,
    bbox,
    quote: text(r.quote),
    value: text(r.value),
    status,
    label: text(r.label),
    url: safeInAppPath(text(r.url)),
  };
}

function readGrounding(v: unknown): Grounding | null {
  const r = rec(v);
  if (!r) return null;
  const claims: GroundingClaim[] = [];
  for (const c of Array.isArray(r.claims) ? r.claims : []) {
    const cr = rec(c);
    const field = cr && text(cr.field);
    if (!cr || !field) continue;
    claims.push({
      field,
      value: text(cr.value) ?? '',
      status: cr.status === 'verified' || cr.status === 'flagged' ? cr.status : 'ungrounded',
      source: text(cr.source),
    });
  }
  const untraced = (Array.isArray(r.untraced_in_rationale) ? r.untraced_in_rationale : [])
    .map(text)
    .filter((s): s is string => s !== null);
  // A flagged claim or an unsourced number in the rationale outranks a stored level that says "verified".
  const flagged = r.level === 'flagged' || untraced.length > 0 || claims.some((c) => c.status === 'flagged');
  return { level: flagged ? 'flagged' : 'verified', claims, untracedInRationale: untraced };
}

/** Everything the review surface needs from `action.provenance`; absent parts read as empty. */
export function readProvenance(action: Pick<ChatAction, 'provenance'>): AgentProvenance {
  const p = rec(action.provenance);
  if (!p) return EMPTY;
  const actor = rec(p.actor);
  const reviewed = rec(p.reviewed);
  return {
    actor: actor
      ? {
          kind: text(actor.kind) ?? 'agent',
          tokenPrefix: text(actor.token_prefix),
          role: text(actor.role),
          client: text(actor.client),
        }
      : null,
    method: text(p.method),
    evidence: (Array.isArray(p.evidence) ? p.evidence : []).map(readEvidence).filter((e): e is AgentEvidence => !!e),
    grounding: readGrounding(p.grounding),
    reviewed:
      reviewed && (reviewed.decision === 'approved' || reviewed.decision === 'rejected')
        ? { by: text(reviewed.by), at: text(reviewed.at), decision: reviewed.decision, note: text(reviewed.note) }
        : null,
  };
}

/** True when the proposal has a number no cited source supports. */
export function isFlagged(action: Pick<ChatAction, 'provenance'>): boolean {
  return readProvenance(action).grounding?.level === 'flagged';
}

export function isVerified(action: Pick<ChatAction, 'provenance'>): boolean {
  return readProvenance(action).grounding?.level === 'verified';
}
