// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko
import { useMemo } from 'react';
import { create } from 'zustand';
import type { Citation, DocumentRef, PreviewShape } from './types';

/**
 * What the chat tells the document viewer next to it: the citation the person
 * clicked (highlight it) and the shapes of a proposal still waiting for accept
 * (draw them). A host viewer subscribes with a selector and acts on it; the
 * chat never reaches into the viewer.
 */
/** What a viewer knows about the document right now; merged into every message. */
export interface ViewerState {
  page?: number | null;
  selection?: string[];
  calibration?: DocumentRef['calibration'];
}

interface DocumentChatStoreState {
  viewer: ViewerState;
  setViewer: (viewer: ViewerState) => void;
  highlight: Citation | null;
  previewShapes: PreviewShape[];
  setHighlight: (citation: Citation | null) => void;
  setPreviewShapes: (shapes: PreviewShape[]) => void;
  /** True while a viewer that can link measurements to the BOQ is mounted. */
  linkHost: boolean;
  setLinkHost: (on: boolean) => void;
  /** Measurements the person asked to link from the chat; the host opens its link flow and clears it. */
  linkRequest: { measurementId: string; nonce: number } | null;
  requestLink: (measurementId: string) => void;
  clearLinkRequest: () => void;
  /** Page scales of a document after a chat scale action was applied or undone; the viewer adopts them. */
  pageScalesUpdate: { documentId: string; pageScales: Record<string, unknown>; nonce: number } | null;
  publishPageScales: (documentId: string, pageScales: Record<string, unknown>) => void;
  clearPageScalesUpdate: () => void;
  /** The proposed shape picked on the canvas or in the chat (`actionId:shapeId`); both sides mark it. */
  focusedPreview: string | null;
  focusPreview: (key: string | null) => void;
  /** DWG objects an answer is about (highlight_entities); the drawing viewer lights them up. */
  highlightEntities: { drawingId: string; ids: string[] } | null;
  setHighlightEntities: (value: { drawingId: string; ids: string[] } | null) => void;
}

export const useDocumentChatStore = create<DocumentChatStoreState>((set) => ({
  viewer: {},
  setViewer: (viewer) => set({ viewer }),
  highlight: null,
  previewShapes: [],
  setHighlight: (highlight) => set({ highlight }),
  setPreviewShapes: (previewShapes) => set({ previewShapes }),
  linkHost: false,
  setLinkHost: (linkHost) => set({ linkHost }),
  linkRequest: null,
  requestLink: (measurementId) => set({ linkRequest: { measurementId, nonce: Date.now() } }),
  clearLinkRequest: () => set({ linkRequest: null }),
  pageScalesUpdate: null,
  publishPageScales: (documentId, pageScales) => set({ pageScalesUpdate: { documentId, pageScales, nonce: Date.now() } }),
  clearPageScalesUpdate: () => set({ pageScalesUpdate: null }),
  focusedPreview: null,
  focusPreview: (focusedPreview) => set({ focusedPreview }),
  highlightEntities: null,
  setHighlightEntities: (highlightEntities) => set({ highlightEntities }),
}));

/** The citation to highlight in the viewer, or null. Hosts call this once. */
export function useDocumentHighlight(): Citation | null {
  return useDocumentChatStore((s) => s.highlight);
}

const NO_SHAPES: PreviewShape[] = [];

/** Shapes of one page (or all, page null) in one coordinate space, from a store snapshot. */
export function previewShapesFor(
  shapes: readonly PreviewShape[],
  page: number | null | undefined,
  space: 'pdf_pt' | 'dwg_world' = 'pdf_pt',
): PreviewShape[] {
  const out = shapes.filter(
    (shape) => (shape.space ?? 'pdf_pt') === space && (page == null || shape.page === page),
  );
  return out.length ? out : NO_SHAPES;
}

/** The proposed shapes of the page being viewed; empty when none are waiting. */
export function useDocumentPreviewShapes(page?: number | null, space: 'pdf_pt' | 'dwg_world' = 'pdf_pt'): PreviewShape[] {
  const all = useDocumentChatStore((s) => s.previewShapes);
  return useMemo(() => previewShapesFor(all, page, space), [all, page, space]);
}
