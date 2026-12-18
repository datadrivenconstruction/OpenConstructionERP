// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { ChatAction } from '../actions/types';
import type { ToolCallInfo } from '../types';

/** Kinds of document a chat can be bound to; the server has a context provider for each. */
export type DocumentKind = 'pdf' | 'dwg' | 'bim' | 'boq' | 'document' | 'bid_package' | 'change_order';

/** The document open beside the chat, as the server's `client_context.document` takes it. */
export interface DocumentRef {
  kind: DocumentKind;
  id: string;
  /** Document version; a chat belongs to one version. */
  version?: string | null;
  /** Current page (1-based) for paged documents. */
  page?: number | null;
  /** Ids of the selected shapes, elements or rows. */
  selection?: string[];
  /** Scale state of a drawing: {scale, unit, source, calibrated}. */
  calibration?: Record<string, string | number | boolean> | null;
  /** Shown in the panel header. */
  title?: string;
}

export type CitationKind = 'page' | 'element' | 'cell' | 'layer' | 'shape';

/** Where an answer comes from. Exactly one of page, element_id or cell locates it. */
export interface Citation {
  kind: CitationKind;
  ref: string;
  page?: number;
  element_id?: string;
  cell?: string;
  quote: string;
  title?: string;
  deep_link?: string;
}

export interface DocChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  toolCalls: ToolCallInfo[];
  citations: Citation[];
  actions: ChatAction[];
  error?: string;
  /** Label of the selected area the question was sent with. */
  regionLabel?: string;
  ts: number;
}

export interface ChatUsage {
  tokens_24h: number;
  token_budget: number;
  within_budget: boolean;
  provider: string | null;
  model: string | null;
}

/** A shape proposed for the open page; drawn by the host viewer until accepted. */
export interface PreviewShape {
  id: string;
  type: string;
  page: number;
  points: { x: number; y: number }[];
  value?: number | null;
  unit?: string;
  confidence?: number | null;
  excluded?: boolean;
  label?: string;
  actionId: string;
  /** Coordinate space of `points`: PDF points of a page, or DWG world units. */
  space?: 'pdf_pt' | 'dwg_world';
  /** The document or drawing the shape belongs to, when the proposal names it. */
  documentId?: string;
}

/**
 * A part of the screen or document the chat is about; sent as `client_context.region`
 * with every message while it is selected. The server reads it anew each turn and keeps
 * no snapshot, so a screen region carries its image every time, captured only once.
 */
export interface ChatRegion {
  kind: 'pdf' | 'dwg' | 'bim' | 'screen';
  /** Takeoff PDF document id, DWG drawing id or BIM model id. */
  doc_id?: string;
  /** PDF page, 1-based. */
  page?: number;
  space: 'pdf_pt' | 'dwg_world' | 'css_px';
  /** x0, y0, x1, y1 in `space`. */
  bbox: [number, number, number, number];
  /** Lasso outline, at most 200 points. */
  polygon?: { x: number; y: number }[];
  /** Base64 image without the data: prefix; screen regions only. */
  snapshot_png?: string;
  snapshot_mime?: 'image/png' | 'image/jpeg';
  /** DOM text under a screen region. */
  text?: string;
  /** BIM elements inside the region (at most 5000); `bbox` is then the drawn box in CSS px. */
  element_ids?: string[];
}
