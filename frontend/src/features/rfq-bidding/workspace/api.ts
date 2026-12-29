// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Client of the request workspace. Mirrors
// backend/app/modules/rfq_bidding/workspace_schemas.py; quantities and money are
// decimal strings, and a field the server left out is one that has no value.

import { ApiError, apiGet, apiPost } from '@/shared/lib/api';
import { fetchAllPages, type Page } from '@/shared/lib/apiHelpers';

export type RequestKind = 'rfq' | 'tender_package';

/** An RFQ or tender package that already asks for something of the bill. */
export interface RequestRef {
  kind: RequestKind;
  id: string;
  title: string;
  status: string;
}

export interface WorkspaceComponent {
  key: string;
  name: string;
  code?: string;
  /** labor, material, machinery, equipment, subcontractor or other. */
  category: string;
  unit: string;
  /** Per unit of the bill line. */
  norm: string;
  /** For the whole bill line. */
  quantity: string;
  /** Cost per unit of the bill line; the weight of this resource in its line. */
  cost: string;
  /** Asked for by itself; absent when no request names this resource alone. */
  requested?: string;
  /** Indexes into `Workspace.requests`. */
  requested_by?: number[];
}

export interface WorkspaceNode {
  id: string;
  parent_id?: string;
  ordinal: string;
  description: string;
  is_line: boolean;
  unit?: string;
  quantity?: string;
  total?: string;
  /** False for a deduction, which nobody can be asked to price. */
  requestable?: boolean;
  /** Quantity of the whole line asked for. */
  requested?: string;
  requested_by?: number[];
  components?: WorkspaceComponent[];
}

export interface Workspace {
  boq_id: string;
  boq_name: string;
  project_id: string;
  currency: string;
  requests: RequestRef[];
  nodes: WorkspaceNode[];
}

export interface DraftPayload {
  client_id: string;
  kind: RequestKind;
  title: string;
  /** An existing request the lines are added to; absent creates a new one. */
  target_id?: string;
  deadline?: string;
  contact_ids?: string[];
  lines: Array<{
    resource_key: string | null;
    quantity?: string;
    /** Empty for a resource: all the bill holds of it. */
    portions: Array<{ position_id: string; quantity: string }>;
  }>;
}

export interface CreatedRequest {
  client_id: string;
  kind: RequestKind;
  id: string;
  title: string;
  /** The lines went to a request that existed before. */
  added?: boolean;
  /** The draft addendum that carries the lines of an issued package. */
  addendum_no?: number | null;
}

/** An existing request that can still take lines of the bill. */
export interface RequestTarget extends RequestRef {
  via_addendum: boolean;
}

interface BudgetLineShare {
  position_id: string;
  ordinal: string;
  name: string;
  amount: string;
  requests: RequestRef[];
}

/** contracts - overlap + unassigned + not_requestable = direct_cost; plus markups = grand_total. */
export interface BudgetSplit {
  currency: string;
  contracts: Array<{
    request: RequestRef;
    nature?: 'purchase' | 'service' | 'mixed';
    lines: number;
    amount: string;
    shared: string;
  }>;
  overlap: string;
  unassigned: string;
  not_requestable: string;
  direct_cost: string;
  markups_total: string;
  grand_total: string;
  overlaps: BudgetLineShare[];
  overlap_count: number;
  open_lines: BudgetLineShare[];
  open_count: number;
  validation: { results?: Array<{ rule_id: string; passed: boolean; message: string }> };
}

const boqPath = (boqId: string) => `/v1/bid-management/tenders/rfq/workspace/boq/${encodeURIComponent(boqId)}`;

/** Both keys sit under the workspace's own, so whatever refreshes it refreshes them. */
export const targetsQueryKey = (boqId: string) => ['request-workspace', boqId, 'targets'] as const;
export const budgetQueryKey = (boqId: string) => ['request-workspace', boqId, 'budget'] as const;

/** Every page: a draft whose request is not in the list loses it. */
export async function fetchTargets(boqId: string): Promise<RequestTarget[]> {
  const read = await fetchAllPages((offset, limit) =>
    apiGet<Page<RequestTarget>>(`${boqPath(boqId)}/targets/?offset=${offset}&limit=${limit}`),
  );
  return read.items;
}

export function fetchBudgetSplit(boqId: string): Promise<BudgetSplit> {
  return apiGet<BudgetSplit>(`${boqPath(boqId)}/budget/`);
}

export function fetchWorkspace(boqId: string): Promise<Workspace> {
  return apiGet<Workspace>(`/v1/bid-management/tenders/rfq/workspace/boq/${encodeURIComponent(boqId)}/`);
}

/** Create or extend a request from every draft, or none: the server does it in one transaction. */
export function saveWorkspace(
  boqId: string,
  drafts: DraftPayload[],
  acceptExcess: boolean,
): Promise<{ created: CreatedRequest[] }> {
  return apiPost<{ created: CreatedRequest[] }>(`/v1/bid-management/tenders/rfq/workspace/boq/${encodeURIComponent(boqId)}/requests/`, {
    drafts,
    accept_excess: acceptExcess,
  });
}

/** The reason the server gives for refusing a save, or '' for any other error. */
export function saveRefusal(error: unknown): string {
  if (!(error instanceof ApiError)) return '';
  const detail = (error.body as { detail?: { code?: unknown } } | null)?.detail;
  return detail && typeof detail === 'object' && typeof detail.code === 'string' ? detail.code : '';
}

/** The draft a refusal is about and why, in the words of the server; '' when it names none. */
export function refusedDraft(error: unknown): string {
  if (saveRefusal(error) !== 'draft_refused') return '';
  const { title, message } = ((error as ApiError).body as { detail: { title?: string; message?: string } }).detail;
  return `${title ?? ''}: ${message ?? ''}`;
}

/** Where a request is opened. */
export function requestPath(request: Pick<RequestRef, 'kind' | 'id'>): string {
  return request.kind === 'rfq'
    ? `/tenders/edit/rfq?rfq=${encodeURIComponent(request.id)}`
    : `/tenders/edit/tendering?package=${encodeURIComponent(request.id)}`;
}
