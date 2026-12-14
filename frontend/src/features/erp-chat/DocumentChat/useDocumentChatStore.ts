// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko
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
}

export const useDocumentChatStore = create<DocumentChatStoreState>((set) => ({
  viewer: {},
  setViewer: (viewer) => set({ viewer }),
  highlight: null,
  previewShapes: [],
  setHighlight: (highlight) => set({ highlight }),
  setPreviewShapes: (previewShapes) => set({ previewShapes }),
}));

/** The citation to highlight in the viewer, or null. Hosts call this once. */
export function useDocumentHighlight(): Citation | null {
  return useDocumentChatStore((s) => s.highlight);
}

/** The proposed shapes of the page being viewed; empty when none are waiting. */
export function useDocumentPreviewShapes(page?: number | null): PreviewShape[] {
  return useDocumentChatStore((s) =>
    page == null ? s.previewShapes : s.previewShapes.filter((shape) => shape.page === page),
  );
}
