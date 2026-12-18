// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useChatPageContextStore } from '@/features/erp-chat/chatPageContext';
import { imageSlice } from '@/features/erp-chat/DocumentChat/ScreenRegion';
import { storeRegionHost, useChatRegionStore } from '@/features/erp-chat/DocumentChat/useChatRegionStore';
import { dwgChatState } from '@/features/dwg-takeoff/lib/dwgChatDock';
import { pdfChatState } from '@/modules/pdf-takeoff/pdfChatState';
import type { BIMElementData } from '@/shared/ui/BIMViewer';
import { bimChatRegion, bimRegionQuantities, MAX_REGION_ELEMENTS, useBimChatRegion, useModelChat } from './bimChatRegion';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o: { defaultValue: string; count?: number }) => o.defaultValue.replace('{{count}}', String(o.count)),
  }),
}));

const el = (id: string, quantities: Record<string, number>): BIMElementData =>
  ({ id, name: id, element_type: 'Wall', quantities }) as unknown as BIMElementData;

const ELEMENTS = [el('w1', { volume: 2, area: 10 }), el('w2', { volume: 3, area: 15 }), el('p1', { length: 4 })];
const BOX = [
  { x: 10.4, y: 20 },
  { x: 110, y: 20 },
  { x: 110, y: 80 },
  { x: 10.4, y: 80 },
];

beforeEach(() => useChatRegionStore.getState().clear());

describe('model region', () => {
  it('carries the model, the drawn box and at most the capped element ids', () => {
    const ids = Array.from({ length: MAX_REGION_ELEMENTS + 5 }, (_, i) => `e${i}`);
    const region = bimChatRegion('m1', ids, BOX);
    expect(region).toMatchObject({ kind: 'bim', doc_id: 'm1', space: 'css_px', bbox: [10, 20, 110, 80] });
    expect(region.element_ids).toHaveLength(MAX_REGION_ELEMENTS);
  });

  it('sums only the picked elements and leaves out quantities none of them carries', () => {
    const parts = bimRegionQuantities(ELEMENTS, new Set(['w1', 'w2']), 'metric');
    expect(parts).toHaveLength(2);
    expect(parts[0]).toContain('5');
    expect(parts[1]).toContain('25');
    expect(bimRegionQuantities(ELEMENTS, new Set(['p1']), 'metric')).toHaveLength(1);
    expect(bimRegionQuantities([el('x', {})], new Set(['x']), 'metric')).toEqual([]);
  });

  it('arms through the shared host, then shows the count and quantities in the chip', () => {
    const { result } = renderHook(() => useBimChatRegion('m1', ELEMENTS));
    expect(result.current.regionSelect).toBeNull();
    act(() => storeRegionHost.arm('lasso'));
    expect(result.current.regionSelect?.mode).toBe('lasso');
    act(() => result.current.regionSelect?.onDone(['w1', 'w2'], BOX));
    expect(result.current.regionIds).toEqual(['w1', 'w2']);
    expect(result.current.regionSelect).toBeNull();
    expect(useChatRegionStore.getState().chip).toMatch(/^Elements: 2 · /);
  });

  it('sets nothing for an empty area and drops the region with its model', () => {
    const { result, rerender } = renderHook(({ id }) => useBimChatRegion(id, ELEMENTS), { initialProps: { id: 'm1' } });
    act(() => storeRegionHost.arm('rect'));
    act(() => result.current.regionSelect?.onDone([], BOX));
    expect(useChatRegionStore.getState()).toMatchObject({ region: null, armed: null });
    act(() => storeRegionHost.arm('rect'));
    act(() => result.current.regionSelect?.onDone(['w1'], BOX));
    rerender({ id: 'm2' });
    expect(useChatRegionStore.getState().region).toBeNull();
  });
});

describe('scale and units in the page state', () => {
  it('says the PDF scale is unknown until the page is calibrated', () => {
    const base = { page: 1, pageCount: 2, measurements: [], unit: 'm', displayUnits: 'imperial' as const };
    expect(pdfChatState({ ...base, isCalibrated: false, scaleLabel: null })).toMatchObject({
      scale: 'unknown',
      display_units: 'imperial',
    });
    expect(pdfChatState({ ...base, isCalibrated: true, scaleLabel: '1:100' }).scale).toBe('1:100');
  });

  it('passes the DWG scale factor and units', () => {
    const state = dwgChatState({
      units: 'mm',
      metresPerUnit: 0.001,
      displayUnits: 'metric',
      layers: [],
      visibleLayers: new Set(),
      selected: [],
      annotations: [],
    });
    expect(state).toMatchObject({ units: 'mm', metres_per_unit: 0.001, display_units: 'metric' });
  });
});

describe('image snapshot', () => {
  it('maps the area to image pixels through object-fit contain', () => {
    // A 400 x 200 picture in a 200 x 200 box is drawn 200 x 100, 50 px down.
    const box = { left: 0, top: 0, width: 200, height: 200 };
    const slice = imageSlice(box, { w: 400, h: 200 }, true, { x0: 0, y0: 0, x1: 100, y1: 100 });
    expect(slice).toEqual({ sx: 0, sy: 0, sw: 200, sh: 100, x0: 0, y0: 50, x1: 100, y1: 100 });
    expect(imageSlice(box, { w: 400, h: 200 }, true, { x0: 0, y0: 0, x1: 100, y1: 40 })).toBeNull();
  });
});

describe('a focused page with a model (zones, design revisions)', () => {
  it('binds the chat to the model, arms through the shared host and highlights the picked elements', () => {
    const { result, unmount } = renderHook(() => useModelChat('m1', '#3', ELEMENTS, 2));
    const context = useChatPageContextStore.getState().context!;
    expect(context).toMatchObject({ module: 'bim', document: { kind: 'bim', id: 'm1' } });
    expect(context.getState?.()).toMatchObject({ elements_loaded: 3, selected_count: 2 });
    act(() => context.regionHost?.arm('rect'));
    act(() => result.current.regionSelect?.onDone(['w1'], BOX));
    expect(result.current.highlightedIds).toEqual(['w1']);
    expect(useChatRegionStore.getState().region).toMatchObject({ kind: 'bim', doc_id: 'm1', element_ids: ['w1'] });
    unmount();
    expect(useChatPageContextStore.getState().context).toBeNull();
  });

  it('registers nothing without a model', () => {
    renderHook(() => useModelChat(null, undefined, []));
    expect(useChatPageContextStore.getState().context).toBeNull();
  });
});
