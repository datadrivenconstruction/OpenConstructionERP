// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The arithmetic behind the request workspace, live in the browser. It follows
// backend/app/modules/rfq_bidding/request_workspace.py and is tested on the same
// worked example; the server recomputes everything when the drafts are saved.
//
// Shares are plain numbers, because they only colour a row and feed a
// percentage. Quantities stay the strings the server sent, and money is summed
// in integers.

import { addDecimalStrings, isDecimalString } from '@/shared/lib/exactDecimal';
import type { DraftPayload, RequestKind, Workspace, WorkspaceComponent, WorkspaceNode } from './api';

/** Relative size of a rounding difference, not a business tolerance. */
const NOISE = 1e-9;

export interface DraftLine {
  /** The resource key, or the id of the bill line when the whole line is requested. */
  key: string;
  resourceKey: string | null;
  /** The quantity the buyer typed; null means the sum of the portions. */
  quantity: string | null;
  /** What the line takes from each bill line, by its id. */
  portions: Record<string, string>;
}

export interface Draft {
  id: string;
  kind: RequestKind;
  title: string;
  deadline: string;
  contactIds: string[];
  lines: DraftLine[];
  /** An existing request the lines go to; its own page keeps the deadline and the invited firms. */
  target?: { id: string; title: string };
}

export interface Item {
  positionId: string;
  resourceKey: string | null;
  quantity: string;
}

export interface BillIndex {
  nodes: Map<string, WorkspaceNode>;
  /** Rows under a row, in bill order; '' holds the top level. */
  children: Map<string, WorkspaceNode[]>;
  lines: WorkspaceNode[];
}

export function indexBill(workspace: Pick<Workspace, 'nodes'>): BillIndex {
  const nodes = new Map(workspace.nodes.map((n) => [n.id, n]));
  const children = new Map<string, WorkspaceNode[]>();
  for (const node of workspace.nodes) {
    const parent = node.parent_id && nodes.has(node.parent_id) ? node.parent_id : '';
    const list = children.get(parent);
    if (list) list.push(node);
    else children.set(parent, [node]);
  }
  return { nodes, children, lines: workspace.nodes.filter((n) => n.is_line) };
}

/** Every bill line at or below a row. */
export function linesUnder(index: BillIndex, nodeId: string): WorkspaceNode[] {
  const out: WorkspaceNode[] = [];
  const walk = (id: string) => {
    const node = index.nodes.get(id);
    if (node?.is_line) out.push(node);
    for (const child of index.children.get(id) ?? []) walk(child.id);
  };
  walk(nodeId);
  return out;
}

export function componentOf(node: WorkspaceNode | undefined, key: string): WorkspaceComponent | undefined {
  return node?.components?.find((c) => c.key === key);
}

/* ── What the drafts ask for ─────────────────────────────────────────── */

interface Asked {
  quantity: number;
  /** Ids of the drafts asking. */
  by: string[];
}

/** Quantities asked for by the drafts on the page: bill line -> '' (whole line) or resource key. */
export type Drafted = Map<string, Map<string, Asked>>;

/** Sum of the portions of a draft line, as the quantity shown when the buyer typed none. */
export function portionSum(line: DraftLine): string {
  let sum = '0';
  for (const q of Object.values(line.portions)) sum = addDecimalStrings(sum, q) ?? sum;
  return roundQuantity(sum);
}

/** Four decimals, the precision an RFQ line is stored with; trailing zeros dropped. */
export function roundQuantity(value: string): string {
  if (!isDecimalString(value)) return value;
  const [whole = '0', fraction = ''] = value.split('.');
  if (fraction.length <= 4) return trimZeros(value);
  const negative = whole.startsWith('-');
  let scaled = BigInt(`${whole.replace('-', '')}${fraction.slice(0, 4)}`);
  if (fraction.charCodeAt(4) >= 53) scaled += 1n;
  const digits = scaled.toString().padStart(5, '0');
  return trimZeros(`${negative ? '-' : ''}${digits.slice(0, -4)}.${digits.slice(-4)}`);
}

function trimZeros(value: string): string {
  return value.includes('.') ? value.replace(/\.?0+$/, '') : value;
}

function plain(value: number): string {
  const text = String(Number(value.toPrecision(14)));
  return text.includes('e') ? trimZeros(value.toFixed(18)) : text;
}

/** The quantity a draft line takes from each bill line; a tender package always takes the bill's. */
function effectivePortions(draft: Draft, line: DraftLine, index: BillIndex): Array<[string, number]> {
  const entries = Object.entries(line.portions);
  if (draft.kind === 'tender_package') {
    return entries.map(([pid]) => {
      const node = index.nodes.get(pid);
      const full = line.resourceKey ? componentOf(node, line.resourceKey)?.quantity : node?.quantity;
      return [pid, Number(full ?? 0)];
    });
  }
  const numbers = entries.map(([pid, q]) => [pid, Number(q)] as [string, number]);
  if (line.quantity === null || line.quantity === portionSum(line)) return numbers;
  const wanted = Number(line.quantity);
  const total = numbers.reduce((sum, [, q]) => sum + q, 0);
  if (!Number.isFinite(wanted)) return numbers;
  return numbers.map(([pid, q]) => [pid, total > 0 ? (q * wanted) / total : wanted / numbers.length]);
}

export function draftedQuantities(drafts: readonly Draft[], index: BillIndex): Drafted {
  const out: Drafted = new Map();
  for (const draft of drafts) {
    for (const line of draft.lines) {
      for (const [pid, quantity] of effectivePortions(draft, line, index)) {
        let row = out.get(pid);
        if (!row) out.set(pid, (row = new Map()));
        const key = line.resourceKey ?? '';
        const asked = row.get(key) ?? { quantity: 0, by: [] };
        asked.quantity += quantity;
        asked.by.push(draft.id);
        row.set(key, asked);
      }
    }
  }
  return out;
}

/* ── Shares, coverage and quantities asked for twice ─────────────────── */

export interface Part {
  component: WorkspaceComponent | null;
  full: number;
  requested: number;
  /** How many requests and drafts ask for it. */
  asks: number;
  /** Drafts of the page among them. */
  drafts: string[];
  weight: number;
}

/** The priced parts of a bill line: its resources, or the line itself when it has none. */
export function partsOf(node: WorkspaceNode, drafted: Drafted): Part[] {
  const mine = drafted.get(node.id);
  const wholeDraft = mine?.get('');
  const whole = Number(node.requested ?? 0) + (wholeDraft?.quantity ?? 0);
  const wholeAsks = (node.requested_by?.length ?? 0) + (wholeDraft?.by.length ?? 0);
  if (!node.components?.length) {
    return [
      {
        component: null,
        full: Number(node.quantity ?? 0),
        requested: whole,
        asks: wholeAsks,
        drafts: wholeDraft?.by ?? [],
        weight: 1,
      },
    ];
  }
  const costed = node.components.some((c) => Number(c.cost) > 0);
  return node.components.map((component) => {
    const own = mine?.get(component.key);
    return {
      component,
      full: Number(component.quantity),
      requested: Number(component.norm) * whole + Number(component.requested ?? 0) + (own?.quantity ?? 0),
      asks: wholeAsks + (component.requested_by?.length ?? 0) + (own?.by.length ?? 0),
      drafts: [...(wholeDraft?.by ?? []), ...(own?.by ?? [])],
      weight: costed ? Number(component.cost) : 1,
    };
  });
}

/** The requested part of a quantity, 0 to 1; a quantity of zero is requested once somebody asks. */
export function partShare(part: Part): number {
  if (part.full <= 0) return part.asks > 0 ? 1 : 0;
  const share = Math.min(part.requested / part.full, 1);
  return 1 - share <= NOISE ? 1 : share;
}

export function isExcess(part: Part): boolean {
  if (part.asks === 0) return false;
  return part.full > 0 ? part.requested > part.full * (1 + NOISE) : part.asks > 1 || part.requested > 0;
}

/** The cost-weighted share of a bill line that is requested. */
export function lineShare(parts: readonly Part[]): number {
  const shares = parts.map(partShare);
  if (shares.every((s) => s === 1)) return 1;
  const weight = parts.reduce((sum, p) => sum + p.weight, 0);
  const share = parts.reduce((sum, p, i) => sum + p.weight * shares[i]!, 0) / weight;
  // One resource without a cost still open: the line is not finished.
  return Math.min(share, 1 - NOISE);
}

export type LineState = 'open' | 'partial' | 'full';

export interface RowStatus {
  share: number;
  state: LineState;
  excess: boolean;
}

export interface BillStatus {
  /** Lines and sections by id. */
  rows: Map<string, RowStatus>;
  lines: { total: number; full: number; partial: number; open: number; notCounted: number };
  /** Decimal strings with two decimals. */
  valueTotal: string;
  valueRequested: string;
  /** 0 to 100; of the lines when nothing in the bill has a value. */
  percent: number;
  /** Quantities beyond the bill that a draft of the page is part of. */
  excesses: Array<{ node: WorkspaceNode; part: Part }>;
}

function toMinor(value: string | undefined): bigint {
  if (!value || !isDecimalString(value)) return 0n;
  const [whole = '0', fraction = ''] = value.split('.');
  const digits = BigInt(`${whole.replace('-', '')}${fraction.padEnd(6, '0').slice(0, 6)}`);
  return value.startsWith('-') ? -digits : digits;
}

function fromMinor(value: bigint): string {
  const cents = (value + 5000n) / 10000n;
  const digits = cents.toString().padStart(3, '0');
  return `${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

const SHARE_SCALE = 1_000_000_000_000;

/** The state of every row and the coverage figure of the bill, drafts included. */
export function billStatus(index: BillIndex, drafted: Drafted): BillStatus {
  const rows = new Map<string, RowStatus>();
  const sections = new Map<string, { value: number; done: number; lines: number; share: number; full: number; asked: number; excess: boolean }>();
  const lines = { total: 0, full: 0, partial: 0, open: 0, notCounted: 0 };
  const excesses: BillStatus['excesses'] = [];
  let total = 0n;
  let requested = 0n;
  let shareSum = 0;

  for (const node of index.lines) {
    if (!node.requestable) {
      lines.notCounted += 1;
      continue;
    }
    const parts = partsOf(node, drafted);
    const share = lineShare(parts);
    const state: LineState = share === 1 ? 'full' : parts.some((p) => p.asks > 0) ? 'partial' : 'open';
    const over = parts.filter(isExcess);
    rows.set(node.id, { share, state, excess: over.length > 0 });
    for (const part of over) if (part.drafts.length > 0) excesses.push({ node, part });
    lines.total += 1;
    lines[state] += 1;
    shareSum += share;
    const value = toMinor(node.total);
    total += value;
    requested += share === 1 ? value : (value * BigInt(Math.round(share * SHARE_SCALE))) / BigInt(SHARE_SCALE);

    const amount = Number(node.total ?? 0);
    const seen = new Set<string>();
    for (let up = node.parent_id; up && !seen.has(up); up = index.nodes.get(up)?.parent_id) {
      seen.add(up);
      const s = sections.get(up) ?? { value: 0, done: 0, lines: 0, share: 0, full: 0, asked: 0, excess: false };
      s.value += amount;
      s.done += amount * share;
      s.lines += 1;
      s.share += share;
      s.full += state === 'full' ? 1 : 0;
      s.asked += state === 'open' ? 0 : 1;
      s.excess ||= over.length > 0;
      sections.set(up, s);
    }
  }
  for (const [id, s] of sections) {
    const complete = s.full === s.lines;
    rows.set(id, {
      share: complete ? 1 : s.value > 0 ? s.done / s.value : s.share / s.lines,
      state: complete ? 'full' : s.asked > 0 ? 'partial' : 'open',
      excess: s.excess,
    });
  }
  return {
    rows,
    lines,
    valueTotal: fromMinor(total),
    valueRequested: fromMinor(requested),
    percent: total > 0n ? Number((requested * 1000n) / total) / 10 : lines.total ? (shareSum / lines.total) * 100 : 0,
    excesses,
  };
}

/* ── Moving things into a draft ──────────────────────────────────────── */

/** An id of a tree row: a bill row, or one resource of a line. */
export const rowId = (nodeId: string, resourceKey?: string): string =>
  resourceKey ? `c:${nodeId}:${resourceKey}` : `n:${nodeId}`;

export function parseRowId(id: string): { nodeId: string; resourceKey: string | null } {
  const [type, nodeId = '', resourceKey] = id.split(':');
  return { nodeId, resourceKey: type === 'c' ? (resourceKey ?? null) : null };
}

/** What of a line nobody asks for yet: the line, or only the resources of it that are still open. */
export function openItems(node: WorkspaceNode, drafted: Drafted, kinds: ReadonlySet<string>): Item[] {
  if (!node.requestable) return [];
  const parts = partsOf(node, drafted);
  const left = (part: Part, full: string): string =>
    part.asks === 0 ? full : plain(Math.max(part.full - part.requested, 0));
  const isOpen = (part: Part) => partShare(part) < 1;
  if (!node.components?.length) {
    const part = parts[0]!;
    if (kinds.size > 0 || !isOpen(part)) return [];
    return [{ positionId: node.id, resourceKey: null, quantity: left(part, node.quantity ?? '0') }];
  }
  if (kinds.size === 0) {
    const shares = parts.map(partShare);
    const first = shares[0]!;
    if (first < 1 && shares.every((s) => Math.abs(s - first) <= NOISE)) {
      const full = Number(node.quantity ?? 0);
      return [
        {
          positionId: node.id,
          resourceKey: null,
          quantity: first === 0 ? (node.quantity ?? '0') : plain(full * (1 - first)),
        },
      ];
    }
  }
  return parts
    .filter((p) => isOpen(p) && (kinds.size === 0 || kinds.has(p.component!.category)))
    .map((p) => ({
      positionId: node.id,
      resourceKey: p.component!.key,
      quantity: left(p, p.component!.quantity),
    }));
}

export interface Picked {
  items: Item[];
  /** Lines and resources left out because they are requested already. */
  skipped: number;
}

/**
 * Turn tree rows into what goes into a draft. Sections and several rows take
 * only what is still open. A single line or resource picked on purpose is taken
 * even when it is requested already; the page then shows the warning.
 */
export function pickItems(
  rowIds: readonly string[],
  index: BillIndex,
  drafted: Drafted,
  kinds: ReadonlySet<string>,
): Picked {
  const wanted = new Map<string, Set<string> | null>();
  for (const id of rowIds) {
    const { nodeId, resourceKey } = parseRowId(id);
    if (resourceKey === null) {
      for (const line of linesUnder(index, nodeId)) wanted.set(line.id, null);
    } else if (wanted.get(nodeId) !== null || !wanted.has(nodeId)) {
      wanted.set(nodeId, (wanted.get(nodeId) ?? new Set<string>()).add(resourceKey));
    }
  }
  const only = rowIds.length === 1 ? parseRowId(rowIds[0]!) : null;
  const onPurpose = only !== null && !!index.nodes.get(only.nodeId)?.is_line;

  const items: Item[] = [];
  let skipped = 0;
  for (const [pid, keys] of wanted) {
    const node = index.nodes.get(pid);
    if (!node?.requestable) continue;
    if (keys === null) {
      const open = openItems(node, drafted, kinds);
      items.push(...open);
      if (open.length === 0) {
        const inScope =
          kinds.size === 0 ? [null] : (node.components ?? []).filter((c) => kinds.has(c.category));
        if (inScope.length === 0) continue;
        if (!onPurpose) skipped += 1;
        else if (kinds.size === 0) items.push({ positionId: pid, resourceKey: null, quantity: node.quantity ?? '0' });
        else for (const c of inScope) items.push({ positionId: pid, resourceKey: c!.key, quantity: c!.quantity });
      }
      continue;
    }
    for (const part of partsOf(node, drafted)) {
      if (!part.component || !keys.has(part.component.key)) continue;
      if (partShare(part) < 1) {
        const quantity = part.asks === 0 ? part.component.quantity : plain(part.full - part.requested);
        items.push({ positionId: pid, resourceKey: part.component.key, quantity });
      } else if (onPurpose) {
        items.push({ positionId: pid, resourceKey: part.component.key, quantity: part.component.quantity });
      } else {
        skipped += 1;
      }
    }
  }
  return { items, skipped };
}

/** Put items into a draft. One resource from many bill lines is one line of the request. */
export function addItems(draft: Draft, items: readonly Item[]): Draft {
  const lines = new Map(draft.lines.map((l) => [l.key, l]));
  const copied = new Set<string>();
  for (const item of items) {
    const key = item.resourceKey ?? item.positionId;
    let line = lines.get(key);
    if (!line) line = { key, resourceKey: item.resourceKey, quantity: null, portions: {} };
    else if (!copied.has(key)) line = { ...line, portions: { ...line.portions } };
    if (!copied.has(key)) {
      copied.add(key);
      lines.set(key, line);
    }
    const before = line.portions[item.positionId];
    line.portions[item.positionId] = before ? (addDecimalStrings(before, item.quantity) ?? before) : item.quantity;
    if (line.quantity !== null) {
      line.quantity = roundQuantity(addDecimalStrings(line.quantity, item.quantity) ?? line.quantity);
    }
  }
  return { ...draft, lines: [...lines.values()] };
}

/** The quantity a draft line asks for, typed or summed. */
export const lineQuantity = (line: DraftLine): string => line.quantity ?? portionSum(line);

/** Move one line from a draft to another, with the quantity it had. */
export function moveLine(drafts: readonly Draft[], fromId: string, lineKey: string, toId: string): Draft[] {
  const line = drafts.find((d) => d.id === fromId)?.lines.find((l) => l.key === lineKey);
  if (!line || fromId === toId || !drafts.some((d) => d.id === toId)) return [...drafts];
  return drafts.map((d) => {
    if (d.id === fromId) return { ...d, lines: d.lines.filter((l) => l.key !== lineKey) };
    if (d.id !== toId) return d;
    if (!d.lines.some((l) => l.key === lineKey)) return { ...d, lines: [...d.lines, line] };
    const items = Object.entries(line.portions).map(([positionId, quantity]) => ({
      positionId,
      resourceKey: line.resourceKey,
      quantity,
    }));
    const merged = addItems(d, items);
    const there = d.lines.find((l) => l.key === lineKey)!;
    if (line.quantity === null && there.quantity === null) return merged;
    // Somebody typed one of the two quantities: the merged line keeps their sum.
    const sum = addDecimalStrings(lineQuantity(there), lineQuantity(line));
    return { ...merged, lines: merged.lines.map((l) => (l.key === lineKey && sum ? { ...l, quantity: sum } : l)) };
  });
}

/** Drop what the bill no longer holds, e.g. after somebody edited it. */
export function pruneDrafts(drafts: readonly Draft[], index: BillIndex): { drafts: Draft[]; dropped: number } {
  let dropped = 0;
  const out = drafts.map((draft) => {
    const lines: DraftLine[] = [];
    let changed = false;
    for (const line of draft.lines) {
      const entries = Object.entries(line.portions);
      const kept = entries.filter(([pid]) => {
        const node = index.nodes.get(pid);
        return !!node?.requestable && (line.resourceKey === null || !!componentOf(node, line.resourceKey));
      });
      dropped += entries.length - kept.length;
      if (kept.length === entries.length) lines.push(line);
      else changed = true;
      if (kept.length > 0 && kept.length < entries.length) {
        lines.push({ ...line, quantity: null, portions: Object.fromEntries(kept) });
      }
    }
    return changed ? { ...draft, lines } : draft;
  });
  return { drafts: out, dropped };
}

/** A typed quantity the server takes: a plain decimal, at most four places, not negative. */
export function isQuantity(value: string): boolean {
  return /^\d{1,13}(\.\d{1,4})?$/.test(value);
}

/** The server's limit; a supplier cannot price a longer list either. */
export const MAX_RFQ_LINES = 2000;

/** What still keeps a draft from being saved. */
export function draftProblem(draft: Draft): 'title' | 'lines' | 'size' | 'quantity' | null {
  if (draft.lines.length === 0) return 'lines';
  if (draft.kind === 'rfq' && draft.lines.length > MAX_RFQ_LINES) return 'size';
  if (!draft.target && !draft.title.trim()) return 'title';
  if (draft.kind === 'rfq' && draft.lines.some((l) => l.quantity !== null && !isQuantity(l.quantity))) return 'quantity';
  return null;
}

export function toPayload(draft: Draft): DraftPayload {
  const rfq = draft.kind === 'rfq';
  return {
    client_id: draft.id,
    kind: draft.kind,
    title: draft.target?.title ?? draft.title.trim(),
    ...(draft.target ? { target_id: draft.target.id } : {}),
    ...(!draft.target && draft.deadline ? { deadline: draft.deadline } : {}),
    ...(!draft.target && rfq && draft.contactIds.length ? { contact_ids: draft.contactIds } : {}),
    lines: draft.lines.map((line) => ({
      resource_key: line.resourceKey,
      ...(rfq && line.quantity !== null ? { quantity: line.quantity } : {}),
      portions: Object.entries(line.portions).map(([position_id, quantity]) => ({ position_id, quantity })),
    })),
  };
}

/* ── Tree rows ───────────────────────────────────────────────────────── */

export interface TreeRow {
  id: string;
  node: WorkspaceNode;
  component?: WorkspaceComponent;
  depth: number;
  expandable: boolean;
  expanded: boolean;
}

export interface TreeFilter {
  search: string;
  kinds: ReadonlySet<string>;
  /** Only lines that are not fully requested. */
  openOnly: boolean;
}

/** The rows on screen, top to bottom, for the open branches and the filter. */
export function visibleRows(
  index: BillIndex,
  expanded: ReadonlySet<string>,
  filter: TreeFilter,
  status: BillStatus,
): TreeRow[] {
  const q = filter.search.trim().toLowerCase();
  const hit = (...texts: Array<string | undefined>) => !q || texts.some((x) => x?.toLowerCase().includes(q));
  const partsShown = (node: WorkspaceNode) =>
    (node.components ?? []).filter((c) => filter.kinds.size === 0 || filter.kinds.has(c.category));

  const walk = (node: WorkspaceNode, depth: number, inherited: boolean): TreeRow[] => {
    const own = inherited || hit(node.ordinal, node.description);
    const id = rowId(node.id);
    if (!node.is_line) {
      const under = (index.children.get(node.id) ?? []).flatMap((c) => walk(c, depth + 1, !!q && own));
      if (under.length === 0) return [];
      const open = !!q || expanded.has(id);
      return [{ id, node, depth, expandable: true, expanded: open }, ...(open ? under : [])];
    }
    const components = partsShown(node);
    if (filter.kinds.size > 0 && components.length === 0) return [];
    if (filter.openOnly && status.rows.get(node.id)?.state === 'full') return [];
    const found = q ? components.filter((c) => hit(c.name, c.code)) : [];
    if (!own && found.length === 0) return [];
    const open = expanded.has(id) || (!own && found.length > 0);
    const row: TreeRow = { id, node, depth, expandable: components.length > 0, expanded: open };
    const shown = own ? components : found;
    return [
      row,
      ...(open
        ? shown.map((component) => ({
            id: rowId(node.id, component.key),
            node,
            component,
            depth: depth + 1,
            expandable: false,
            expanded: false,
          }))
        : []),
    ];
  };
  return (index.children.get('') ?? []).flatMap((n) => walk(n, 0, false));
}
