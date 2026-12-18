// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef } from 'react';
import { create } from 'zustand';
import type { Citation, DocumentKind, DocumentRef } from './DocumentChat/types';

/** Value a page may report as live state: small scalars and short lists of ids or names. */
export type PageStateValue = string | number | boolean | string[];

/**
 * What a module page tells the one global chat about itself: which module it is,
 * the entity open in it and, read at send time, what is on screen right now.
 */
export interface ChatFocus {
  id: string;
  /** Data text for the chip, e.g. the ordinal and description of a position. */
  label: string;
  clear: () => void;
  /** Translated quick questions about it: what the button says and what is sent. */
  prompts?: { label: string; text: string }[];
  /** Messages exchanged about it before it was part of this chat. */
  loadHistory?: () => Promise<{ id: string; role: string; content: string }[]>;
}

export interface ChatPageContext {
  /** Module slug, e.g. `pdf_takeoff`; picks the header label and the starter prompts. */
  module: string;
  /** Name of the open entity (file, model, BOQ), shown in the chat header. */
  title?: string;
  /** The entity the conversation is bound to; history is kept per document. */
  document?: DocumentRef;
  /** The one entity of the document the person is asking about. */
  focus?: ChatFocus;
  /** Live state of the page (layers, selection, units, totals); called when a message is sent. */
  getState?: () => Record<string, unknown>;
  /** The page's own reaction to a clicked citation (scroll, highlight). */
  onCitationClick?: (citation: Citation) => void;
  /** Present when the page draws the region selection itself (PDF page, DWG canvas). */
  regionHost?: { arm(mode: 'rect' | 'lasso'): void; cancel(): void };
}

interface ChatPageContextState {
  context: ChatPageContext | null;
  owner: symbol | null;
  set: (owner: symbol, context: ChatPageContext) => void;
  clear: (owner: symbol) => void;
}

/** The page context the global chat reads. The page that registered last owns it. */
export const useChatPageContextStore = create<ChatPageContextState>((set, get) => ({
  context: null,
  owner: null,
  set: (owner, context) => set({ owner, context }),
  clear: (owner) => {
    if (get().owner === owner) set({ owner: null, context: null });
  },
}));

export function useChatPageContext(): ChatPageContext | null {
  return useChatPageContextStore((s) => s.context);
}

/**
 * Register the page with the global chat while it is mounted. Pass null to
 * register nothing (no entity open yet). Re-registers when the module, the
 * entity or its page/selection change; getters are read through a ref, so a
 * new closure on every render does not churn the store.
 */
export function useRegisterChatPageContext(context: ChatPageContext | null): void {
  const owner = useRef(Symbol('chat-page-context'));
  const latest = useRef(context);
  latest.current = context;
  const doc = context?.document;
  const key = context
    ? JSON.stringify([
        context.module,
        context.title ?? null,
        doc?.kind ?? null,
        doc?.id ?? null,
        doc?.version ?? null,
        doc?.page ?? null,
        doc?.title ?? null,
        doc?.selection ?? null,
        doc?.calibration ?? null,
        context.focus?.id ?? null,
        context.focus?.label ?? null,
      ])
    : null;
  useEffect(() => {
    const me = owner.current;
    const current = latest.current;
    if (!current) {
      useChatPageContextStore.getState().clear(me);
      return undefined;
    }
    useChatPageContextStore.getState().set(me, {
      ...current,
      focus: current.focus
        ? {
            ...current.focus,
            clear: () => latest.current?.focus?.clear(),
            loadHistory: async () => (await latest.current?.focus?.loadHistory?.()) ?? [],
          }
        : undefined,
      getState: current.getState ? () => latest.current?.getState?.() ?? {} : undefined,
      onCitationClick: current.onCitationClick ? (c) => latest.current?.onCitationClick?.(c) : undefined,
      regionHost: current.regionHost
        ? {
            arm: (mode) => latest.current?.regionHost?.arm(mode),
            cancel: () => latest.current?.regionHost?.cancel(),
          }
        : undefined,
    });
    return () => useChatPageContextStore.getState().clear(me);
  }, [key]);
}

const MODULE_OF_KIND: Record<DocumentKind, string> = {
  pdf: 'pdf_takeoff',
  dwg: 'dwg_takeoff',
  bim: 'bim',
  boq: 'boq',
  document: 'documents',
  bid_package: 'tendering',
  change_order: 'change_orders',
};

/** The module a kind of document belongs to. */
export function moduleForDocumentKind(kind: DocumentKind): string {
  return MODULE_OF_KIND[kind];
}

export const KNOWN_MODULES = ['pdf_takeoff', 'dwg_takeoff', 'bim', 'boq', 'tendering', 'change_orders', 'documents'] as const;

const MODULE_LABEL: Record<string, string> = {
  pdf_takeoff: 'PDF takeoff',
  dwg_takeoff: 'DWG takeoff',
  bim: 'BIM model',
  boq: 'Bill of quantities',
  tendering: 'Tendering',
  change_orders: 'Change orders',
  documents: 'Documents',
};

type T = (key: string, options: Record<string, unknown> & { defaultValue: string }) => string;

/** "Chat · PDF takeoff: plan.pdf"; just "Chat" for a page that registered nothing. */
export function chatHeaderLabel(context: ChatPageContext | null, t: T): string {
  if (!context) return t('chat.header.plain', { defaultValue: 'Chat' });
  const fallback = MODULE_LABEL[context.module] ?? context.module;
  const module = t(`chat.module.${context.module}`, { defaultValue: fallback });
  const title = (context.title ?? context.document?.title ?? '').trim();
  return title
    ? t('chat.header.module_entity', { defaultValue: 'Chat · {{module}}: {{title}}', module, title })
    : t('chat.header.module', { defaultValue: 'Chat · {{module}}', module });
}

export interface SuggestedPrompt {
  /** i18n key; the English text is the fallback. */
  key: string;
  text: string;
}

const EXPLAIN: SuggestedPrompt = { key: 'document_chat.prompt.explain_number', text: 'Explain this number' };

/** Starter questions of a page nobody registered, the same ones the dock always offered. */
export const GENERIC_PROMPTS: SuggestedPrompt[] = [
  { key: 'chat.panel.sugg_over_budget', text: 'What are my over-budget projects?' },
  { key: 'chat.panel.sugg_top_risks', text: 'Show me top open risks' },
  { key: 'chat.panel.sugg_validate_boq', text: 'Validate the current BOQ' },
  { key: 'chat.dock.sugg_open_rfis', text: 'Which RFIs are still waiting for an answer?' },
  { key: 'chat.panel.sugg_critical_path', text: "What's the schedule critical path?" },
];

const BY_MODULE: Record<string, SuggestedPrompt[]> = {
  pdf_takeoff: [
    { key: 'document_chat.prompt.pdf.measure', text: 'Measure areas on this page' },
    { key: 'document_chat.prompt.pdf.paved', text: 'Find the driveway, patio and lawn areas on this page' },
    { key: 'document_chat.prompt.pdf.link_boq', text: 'Which measurements on this page are not linked to the BOQ?' },
    { key: 'document_chat.prompt.pdf.scale', text: 'Check the scale of this page' },
    { key: 'document_chat.prompt.pdf.spec', text: 'What does the spec say about this?' },
    EXPLAIN,
  ],
  dwg_takeoff: [
    { key: 'document_chat.prompt.dwg.count', text: 'Count all blocks by name' },
    { key: 'document_chat.prompt.dwg.layers', text: 'Which layers hold the most objects?' },
    { key: 'document_chat.prompt.dwg.selection', text: 'What are the selected objects and their sizes?' },
    { key: 'document_chat.prompt.dwg.unlinked', text: 'Which measurements are not linked to the BOQ?' },
    { key: 'document_chat.prompt.dwg.units', text: 'Check the drawing units and scale' },
    EXPLAIN,
  ],
  bim: [
    { key: 'document_chat.prompt.bim.sum', text: 'Sum the volume of the selected elements' },
    { key: 'document_chat.prompt.bim.unlinked', text: 'Which elements are not linked to the BOQ?' },
    { key: 'document_chat.prompt.bim.categories', text: 'Which categories hold the most elements?' },
    { key: 'document_chat.prompt.bim.selection', text: 'Describe the selected elements' },
    EXPLAIN,
  ],
  boq: [
    { key: 'chat.panel.ctx_boq.validate', text: 'Validate this BOQ' },
    { key: 'document_chat.prompt.boq.missing', text: 'Find missing items' },
    { key: 'document_chat.prompt.boq.largest', text: 'Which positions cost the most?' },
    { key: 'document_chat.prompt.boq.markup', text: 'Add a 10 % markup to this section' },
    EXPLAIN,
  ],
  tendering: [
    { key: 'document_chat.prompt.bid.gaps', text: 'Find missing items in the bids' },
    { key: 'document_chat.prompt.bid.who', text: 'Which bidder left out the most lines?' },
    { key: 'document_chat.prompt.bid.compare', text: 'Compare the bids line by line' },
    { key: 'document_chat.prompt.bid.lowest', text: 'Which bid is lowest once the gaps are priced?' },
  ],
  change_orders: [
    { key: 'document_chat.prompt.co.draft', text: 'Draft a change order for the extra work' },
    { key: 'document_chat.prompt.co.impact', text: 'What is the cost impact of this change?' },
    { key: 'document_chat.prompt.co.schedule', text: 'How does this change affect the schedule?' },
    { key: 'document_chat.prompt.co.reasons', text: 'Summarise the reasons for this change' },
  ],
  documents: [
    { key: 'document_chat.prompt.document.summary', text: 'Summarise this document with page references' },
    { key: 'document_chat.prompt.document.requirements', text: 'List the requirements that affect cost' },
    { key: 'document_chat.prompt.document.dates', text: 'List the dates and deadlines in this document' },
    { key: 'document_chat.prompt.document.risks', text: 'Which clauses carry cost or schedule risk?' },
  ],
};

/** Four to six starter questions of a module; the generic set for a module without its own. */
export function modulePrompts(module: string | null | undefined): SuggestedPrompt[] {
  return (module && BY_MODULE[module]) || GENERIC_PROMPTS;
}

const MAX_STATE_KEYS = 16;
const MAX_STATE_LIST = 25;
const MAX_STATE_TEXT = 200;

/**
 * The page's live state cut to what the server accepts: at most 16 keys of
 * finite numbers, booleans, short strings and short string lists. Anything
 * else is dropped, never sent, so a page cannot leak an object graph.
 */
export function pageStateOf(context: ChatPageContext | null): Record<string, PageStateValue> {
  if (!context?.getState) return {};
  let raw: Record<string, unknown>;
  try {
    raw = context.getState() ?? {};
  } catch {
    return {};
  }
  const out: Record<string, PageStateValue> = {};
  for (const [key, value] of Object.entries(raw)) {
    if (Object.keys(out).length >= MAX_STATE_KEYS) break;
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(key)) continue;
    if (typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value))) out[key] = value;
    else if (typeof value === 'string' && value.trim()) out[key] = value.trim().slice(0, MAX_STATE_TEXT);
    else if (Array.isArray(value)) {
      const items = value
        .filter((v): v is string | number => typeof v === 'string' || (typeof v === 'number' && Number.isFinite(v)))
        .map((v) => String(v).slice(0, MAX_STATE_TEXT))
        .slice(0, MAX_STATE_LIST);
      if (items.length) out[key] = items;
    }
  }
  return out;
}

/** The `module` and `state` fields a chat message adds to its `client_context`. */
export function moduleClientContext(context: ChatPageContext | null): { module?: string; state?: Record<string, PageStateValue> } {
  if (!context) return {};
  const state = pageStateOf(context);
  return { module: context.module, ...(Object.keys(state).length ? { state } : {}) };
}
