// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pages read in this session, shared by everything that wants the text of a scanned sheet (search, scale
 * detection, schedules). Small by design: a page is a few kilobytes of lines.
 */

import { useSyncExternalStore } from 'react';
import { ocrPageToTextItems } from '../lib/ocr/text-api';
import type { OcrPage } from '../lib/ocr/types';
import type { TextItem } from '../lib/takeoff-textsearch';

const pages = new Map<string, OcrPage>();
const listeners = new Set<() => void>();
let version = 0;

const key = (doc: string, page: number) => `${doc}#${page}`;

export const ocrPageStore = {
  get: (doc: string, page: number): OcrPage | undefined => pages.get(key(doc, page)),
  set(doc: string, page: number, value: OcrPage) {
    pages.set(key(doc, page), value);
    version++;
    listeners.forEach((l) => l());
  },
  has: (doc: string, page: number) => pages.has(key(doc, page)),
  /** Pages of `doc` held, ascending. */
  pagesOf: (doc: string): number[] =>
    [...pages.keys()].filter((k) => k.startsWith(`${doc}#`)).map((k) => Number(k.slice(doc.length + 1))).sort((a, b) => a - b),
  clear() {
    pages.clear();
    version++;
    listeners.forEach((l) => l());
  },
  subscribe(l: () => void) {
    listeners.add(l);
    return () => listeners.delete(l);
  },
  version: () => version,
};

/** Re-render trigger: changes whenever any page is stored. */
export function useOcrStoreVersion(): number {
  return useSyncExternalStore(ocrPageStore.subscribe, ocrPageStore.version);
}

/** Text items (PDF units, top-left) of a read page, or `null` when it has not been read. */
export function getOcrTextItems(doc: string, page: number): TextItem[] | null {
  const p = ocrPageStore.get(doc, page);
  return p ? ocrPageToTextItems(p) : null;
}

/** What search reads on a page: its text layer, or the on-device reading when the layer is empty. */
export function searchItemsForPage(layerItems: TextItem[], doc: string, page: number): TextItem[] {
  return layerItems.length > 0 ? layerItems : (getOcrTextItems(doc, page) ?? layerItems);
}

/** Store key of a document: its server id, or for a file not stored yet the PDF's own fingerprint (two dropped files must not share pages). */
export function ocrDocKeyFor(documentId: string | null, pdfDoc: { fingerprints?: readonly (string | null)[]; numPages?: number } | null): string {
  return documentId ?? `local:${pdfDoc?.fingerprints?.[0] ?? pdfDoc?.numPages ?? '0'}`;
}
