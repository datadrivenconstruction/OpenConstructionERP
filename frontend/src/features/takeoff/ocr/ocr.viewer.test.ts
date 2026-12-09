// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { findMatchesInPage } from '../lib/takeoff-textsearch';
import type { OcrLine, OcrPage } from '../lib/ocr/types';
import { findPagesWithoutText, SCAN_PROBE_MAX_PAGES } from './scanDetect';
import { ocrDocKeyFor, ocrPageStore, searchItemsForPage } from './pageStore';

function line(text: string, x0: number, y0: number, x1: number, y1: number): OcrLine {
  const spans = [...text].map((_, i) => [i / text.length, (i + 1) / text.length] as [number, number]);
  return { text, conf: 0.95, box: { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, w: x1 - x0, h: y1 - y0, angle: 0 }, bbox: [x0, y0, x1, y1], script: 'latin', spans };
}
const ocrPage = (lines: OcrLine[], pxPerUnit = 2): OcrPage => ({ width: 2000, height: 1400, pxPerUnit, lines, engine: 'device', scripts: ['latin'], ms: 1, skewDeg: null, limits: [] });

function fakePdf(pages: Array<Array<{ str: string }> | 'throw'>) {
  return {
    numPages: pages.length,
    getPage: vi.fn(async (n: number) => ({
      getTextContent: async () => {
        const p = pages[n - 1]!;
        if (p === 'throw') throw new Error('bad page');
        return { items: p };
      },
      cleanup: () => undefined,
    })),
  };
}

describe('pages without a text layer (client side)', () => {
  it('lists empty and whitespace-only pages, keeps real text pages out', async () => {
    const pdf = fakePdf([[{ str: 'Floor plan' }], [], [{ str: '  ' }, { str: '' }], [{ str: '1:50' }]]);
    expect(await findPagesWithoutText(pdf as never)).toEqual([2, 3]);
  });

  it('counts a page that fails to parse as scanned instead of throwing', async () => {
    expect(await findPagesWithoutText(fakePdf([[{ str: 'a' }], 'throw']) as never)).toEqual([2]);
  });

  it('stops when aborted and caps the probe on huge sets', async () => {
    const ac = new AbortController();
    ac.abort();
    expect(await findPagesWithoutText(fakePdf([[], []]) as never, ac.signal)).toEqual([]);
    const big = fakePdf(Array.from({ length: SCAN_PROBE_MAX_PAGES + 50 }, () => []));
    expect((await findPagesWithoutText(big as never)).length).toBe(SCAN_PROBE_MAX_PAGES);
  });
});

describe('search through on-device text', () => {
  beforeEach(() => ocrPageStore.clear());

  it('a scanned page is searchable once it has been read, with boxes in PDF units', () => {
    expect(findMatchesInPage(searchItemsForPage([], 'doc', 3), 'kitchen', 3)).toEqual([]);
    ocrPageStore.set('doc', 3, ocrPage([line('Kitchen 12.5 m2', 200, 100, 600, 160)]));
    const hits = findMatchesInPage(searchItemsForPage([], 'doc', 3), 'kitchen', 3);
    expect(hits).toHaveLength(1);
    expect(hits[0]!.page).toBe(3);
    // raster px / (2 px per unit)
    expect(hits[0]!.box.minX).toBeLessThan(110);
    expect(hits[0]!.box.maxY).toBeCloseTo(80, 0);
  });

  it('a real text layer always wins over a stored reading', () => {
    ocrPageStore.set('doc', 1, ocrPage([line('stale words', 0, 0, 100, 20)]));
    const layer = [{ str: 'Layer text', box: { minX: 0, minY: 0, maxX: 50, maxY: 10 } }];
    expect(searchItemsForPage(layer, 'doc', 1)).toBe(layer);
  });

  it('readings are per document', () => {
    ocrPageStore.set('a', 1, ocrPage([line('only in a', 0, 0, 100, 20)]));
    expect(searchItemsForPage([], 'b', 1)).toEqual([]);
  });
});

describe('ocrDocKeyFor', () => {
  it('keeps two unsaved local files apart and uses the id once stored', () => {
    const a = ocrDocKeyFor(null, { fingerprints: ['aaa'], numPages: 3 });
    const b = ocrDocKeyFor(null, { fingerprints: ['bbb'], numPages: 3 });
    expect(a).not.toBe(b);
    expect(ocrDocKeyFor('doc-1', { fingerprints: ['aaa'] })).toBe('doc-1');
  });
});
