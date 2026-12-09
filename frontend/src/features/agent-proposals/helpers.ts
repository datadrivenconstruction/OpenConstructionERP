// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure helpers of the agent-proposals surface: which statuses a tab asks for,
 * how proposals are grouped and ordered, and what the selection shortcuts pick.
 * No React, no I/O, so each rule is tested on its own.
 */
import { compareNames } from '@/shared/lib/collator';
import type { ActionStatus, ChatAction, ChatActionCounts } from '@/features/erp-chat/actions';
import { isFlagged, isVerified } from './provenance';

export type ProposalTab = 'waiting' | 'applied' | 'rejected' | 'all';

export const PROPOSAL_TABS: readonly ProposalTab[] = ['waiting', 'applied', 'rejected', 'all'] as const;

/** Failed writes stay under Waiting: they still need a person's attention. */
const TAB_STATUSES: Record<ProposalTab, readonly ActionStatus[] | undefined> = {
  waiting: ['proposed', 'failed'],
  applied: ['applied'],
  rejected: ['rejected'],
  all: undefined,
};

export function tabStatuses(tab: ProposalTab): readonly ActionStatus[] | undefined {
  return TAB_STATUSES[tab];
}

export function tabCount(tab: ProposalTab, counts: ChatActionCounts): number {
  switch (tab) {
    case 'waiting':
      return counts.proposed + counts.failed;
    case 'applied':
      return counts.applied;
    case 'rejected':
      return counts.rejected;
    default:
      return counts.proposed + counts.failed + counts.applied + counts.rejected + counts.reverted;
  }
}

export interface BatchGroup {
  /** `batch_id`, or null for the proposals an agent made one at a time. */
  batchId: string | null;
  items: ChatAction[];
  /** Newest `created_at` inside the group, for ordering. */
  latest: number;
}

export interface ProjectGroup {
  projectId: string | null;
  projectName: string | null;
  batches: BatchGroup[];
  count: number;
}

function time(iso: string): number {
  const t = Date.parse(iso);
  return Number.isFinite(t) ? t : 0;
}

/**
 * Project -> run. Projects are ordered by name (no project last), runs newest
 * first, and the proposals inside a run in the order the agent made them, which
 * is the order a reviewer reads them in.
 */
export function groupProposals(items: readonly ChatAction[]): ProjectGroup[] {
  const projects = new Map<string, ProjectGroup & { runs: Map<string, BatchGroup> }>();
  for (const a of items) {
    const pk = a.project_id ?? '';
    let project = projects.get(pk);
    if (!project) {
      project = { projectId: a.project_id, projectName: a.project_name, batches: [], count: 0, runs: new Map() };
      projects.set(pk, project);
    }
    project.projectName = project.projectName ?? a.project_name;
    const rk = a.batch_id ?? '';
    let run = project.runs.get(rk);
    if (!run) {
      run = { batchId: a.batch_id, items: [], latest: 0 };
      project.runs.set(rk, run);
    }
    run.items.push(a);
    run.latest = Math.max(run.latest, time(a.created_at));
    project.count += 1;
  }
  const out: ProjectGroup[] = [];
  for (const p of projects.values()) {
    const batches = [...p.runs.values()];
    for (const b of batches) {
      b.items.sort((x, y) => time(x.created_at) - time(y.created_at) || (x.id < y.id ? -1 : x.id > y.id ? 1 : 0));
    }
    // The loose proposals (no run) sort after the real runs of the same recency.
    batches.sort((x, y) => y.latest - x.latest || (x.batchId === null ? 1 : 0) - (y.batchId === null ? 1 : 0));
    out.push({ projectId: p.projectId, projectName: p.projectName, batches, count: p.count });
  }
  out.sort((a, b) => {
    if (!a.projectId !== !b.projectId) return a.projectId ? -1 : 1;
    return compareNames(a.projectName, b.projectName);
  });
  return out;
}

/** The ids in the order they appear on screen; keyboard navigation walks this list. */
export function flattenGroups(groups: readonly ProjectGroup[]): string[] {
  return groups.flatMap((g) => g.batches.flatMap((b) => b.items.map((a) => a.id)));
}

/** Distinct projects of a result, for the project filter (name order). */
export function projectOptions(items: readonly ChatAction[]): { id: string; name: string }[] {
  const seen = new Map<string, string>();
  for (const a of items) if (a.project_id && !seen.has(a.project_id)) seen.set(a.project_id, a.project_name ?? a.project_id);
  return [...seen].map(([id, name]) => ({ id, name })).sort((a, b) => compareNames(a.name, b.name));
}

/** A proposal the caller may approve now. */
export function isApprovable(a: ChatAction): boolean {
  return a.status === 'proposed' && a.can_apply;
}

/** A proposal the caller may reject now. */
export function isRejectable(a: ChatAction): boolean {
  return a.status === 'proposed' && a.can_reject;
}

/** Shortcut: every waiting, approvable proposal (optionally of one project). Flagged ones are never included. */
export function selectAllWaiting(items: readonly ChatAction[], projectId?: string | null): string[] {
  return items
    .filter((a) => isApprovable(a) && !isFlagged(a) && (projectId == null || a.project_id === projectId))
    .map((a) => a.id);
}

/** Shortcut: approvable proposals whose every number traces to a source. */
export function selectOnlyVerified(items: readonly ChatAction[]): string[] {
  return items.filter((a) => isApprovable(a) && isVerified(a)).map((a) => a.id);
}

/** Selected ids that still exist, are still waiting and may still be acted on. */
export function pruneSelection(selected: ReadonlySet<string>, items: readonly ChatAction[]): Set<string> {
  const live = new Set(items.filter((a) => a.status === 'proposed').map((a) => a.id));
  return new Set([...selected].filter((id) => live.has(id)));
}

export function toggleId(selected: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(selected);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

export interface SelectionPlan {
  approve: string[];
  reject: string[];
  /** Selected ids carrying an ungrounded number: approving them needs an explicit confirm. */
  flagged: string[];
}

export function planSelection(selected: ReadonlySet<string>, items: readonly ChatAction[]): SelectionPlan {
  const picked = items.filter((a) => selected.has(a.id));
  return {
    approve: picked.filter(isApprovable).map((a) => a.id),
    reject: picked.filter(isRejectable).map((a) => a.id),
    flagged: picked.filter((a) => isApprovable(a) && isFlagged(a)).map((a) => a.id),
  };
}

/** The next/previous id in `order`, clamped at the ends; no current id starts at the first. */
export function stepId(order: readonly string[], current: string | null, delta: 1 | -1): string | null {
  if (order.length === 0) return null;
  const at = current ? order.indexOf(current) : -1;
  if (at < 0) return order[delta === 1 ? 0 : order.length - 1] ?? null;
  return order[Math.min(order.length - 1, Math.max(0, at + delta))] ?? null;
}

/** Whole-number age in the largest fitting unit, for `Intl.RelativeTimeFormat`. */
export function ageParts(iso: string, now: number = Date.now()): { value: number; unit: 'second' | 'minute' | 'hour' | 'day' } {
  const secs = Math.max(0, Math.round((now - time(iso)) / 1000));
  if (secs < 60) return { value: -secs, unit: 'second' };
  if (secs < 3600) return { value: -Math.round(secs / 60), unit: 'minute' };
  if (secs < 86400) return { value: -Math.round(secs / 3600), unit: 'hour' };
  return { value: -Math.round(secs / 86400), unit: 'day' };
}
