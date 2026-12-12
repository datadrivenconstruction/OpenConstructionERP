// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiPost } from '@/shared/lib/api';
import type { SymbolSearchResponse } from './lib/symbol-review';

export interface SymbolSearchOptions {
  box?: [number, number, number, number];
  click?: [number, number];
  scaleMode?: 'fixed' | 'any';
  allowMirror?: boolean;
  allowRotation?: boolean;
  tolerance?: number;
}

/** One example (a click or a drawn box, PDF points) in, every occurrence out as reviewable candidates. */
export function searchSymbols(docId: string, page: number, o: SymbolSearchOptions) {
  return apiPost<SymbolSearchResponse>(`/v1/takeoff/documents/${encodeURIComponent(docId)}/symbol-search/`, {
    page,
    box: o.box,
    click: o.click,
    scale_mode: o.scaleMode ?? 'fixed',
    allow_mirror: o.allowMirror ?? true,
    allow_rotation: o.allowRotation ?? true,
    tolerance: o.tolerance ?? 1,
  });
}
