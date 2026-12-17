// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Chat proposals are drawn over the drawing as dashed ghosts in their confidence colour,
// a click on one picks its row in the chat card, and DWG highlights reach the viewer.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('../../actions/api', () => ({
  listChatActions: vi.fn(),
  getChatAction: vi.fn(),
  patchChatAction: vi.fn(),
  applyChatAction: vi.fn(),
  rejectChatAction: vi.fn(),
  applyChatActionsBatch: vi.fn(),
  revertChatAction: vi.fn(),
}));

import { GHOST_COLORS, drawGhostShapes, ghostKey, hitGhostShape } from '../ghostShapes';
import { previewShapesFor, useDocumentChatStore } from '../useDocumentChatStore';
import { highlightOf, previewShapesOf } from '../useDocumentChat';
import { ShapesReview } from '../ShapesReview';
import { makeAction } from '../../actions/__tests__/fixtures';
import type { PreviewShape } from '../types';

const square: PreviewShape = {
  id: 's0',
  type: 'area',
  page: 2,
  points: [
    { x: 10, y: 10 },
    { x: 110, y: 10 },
    { x: 110, y: 110 },
    { x: 10, y: 110 },
  ],
  confidence: 0.9,
  actionId: 'a1',
};

function fakeCtx() {
  const calls: string[] = [];
  const ctx = {
    save: () => calls.push('save'),
    restore: () => calls.push('restore'),
    beginPath: () => calls.push('beginPath'),
    moveTo: (x: number, y: number) => calls.push(`moveTo ${x} ${y}`),
    lineTo: (x: number, y: number) => calls.push(`lineTo ${x} ${y}`),
    closePath: () => calls.push('closePath'),
    arc: (x: number, y: number) => calls.push(`arc ${x} ${y}`),
    fill: () => calls.push('fill'),
    stroke: () => calls.push('stroke'),
    setLineDash: (d: number[]) => calls.push(`dash ${d.length}`),
    strokeStyle: '',
    fillStyle: '',
    lineWidth: 0,
    globalAlpha: 1,
  };
  return { ctx: ctx as unknown as CanvasRenderingContext2D, calls, raw: ctx };
}

describe('ghost shapes', () => {
  it('draws a dashed outline through the viewer mapping in the band colour', () => {
    const { ctx, calls, raw } = fakeCtx();
    drawGhostShapes(ctx, [square], { toScreen: (p) => ({ x: p.x * 2, y: p.y * 2 }), dpr: 1 });
    expect(calls).toContain('moveTo 20 20');
    expect(calls).toContain('lineTo 220 220');
    expect(calls).toContain('dash 2');
    expect(calls).toContain('fill');
    expect(raw.strokeStyle).toBe(GHOST_COLORS.high);
  });

  it('marks low confidence red and draws counts as rings', () => {
    const { ctx, calls, raw } = fakeCtx();
    drawGhostShapes(ctx, [{ ...square, type: 'count', confidence: 0.3 }], { toScreen: (p) => p, dpr: 1 });
    expect(raw.strokeStyle).toBe(GHOST_COLORS.low);
    expect(calls.filter((c) => c.startsWith('arc'))).toHaveLength(4);
  });

  it('hits an area inside and a line near its segment, nothing far away', () => {
    expect(hitGhostShape([square], { x: 50, y: 50 }, 2)).toBe(square);
    const line = { ...square, id: 'l', type: 'distance', points: square.points.slice(0, 2) };
    expect(hitGhostShape([line], { x: 60, y: 11 }, 2)).toBe(line);
    expect(hitGhostShape([line], { x: 60, y: 40 }, 2)).toBeNull();
    expect(ghostKey(square)).toBe('a1:s0');
  });

  it('keeps PDF and DWG ghosts apart and filters by page', () => {
    const dwg = { ...square, id: 'd', space: 'dwg_world' as const };
    const all = [square, { ...square, id: 'p3', page: 3 }, dwg];
    expect(previewShapesFor(all, 2).map((s) => s.id)).toEqual(['s0']);
    expect(previewShapesFor(all, null, 'dwg_world').map((s) => s.id)).toEqual(['d']);
  });

  it('carries the space and document of a proposal shape to the viewer', () => {
    const action = makeAction({
      status: 'proposed',
      preview_kind: 'shapes',
      shapes: [{ id: 'g1', type: 'distance', page: 0, points: [], space: 'dwg_world', document_id: 'dw-1' }],
    });
    const [shape] = previewShapesOf([action]);
    expect(shape?.space).toBe('dwg_world');
    expect(shape?.documentId).toBe('dw-1');
  });

  it('reads a highlight_entities result for the drawing viewer', () => {
    expect(highlightOf({ renderer: 'dwg_highlight', data: { drawing_id: 'dw-1', entity_ids: ['e1', 2, 'e3'] } })).toEqual({
      drawingId: 'dw-1',
      ids: ['e1', 'e3'],
    });
    expect(highlightOf({ renderer: 'table', data: {} })).toBeNull();
  });
});

describe('ShapesReview focus', () => {
  beforeEach(() => useDocumentChatStore.setState({ focusedPreview: null, linkHost: false }));
  afterEach(cleanup);

  it('marks the row of the ghost picked on the drawing and shows project units', () => {
    const action = makeAction({
      status: 'proposed',
      can_edit: true,
      preview_kind: 'shapes',
      shapes: [{ id: 's0', type: 'area', page: 1, points: [], value: 577.04, unit: 'sq ft', confidence: 0.9 }],
    });
    useDocumentChatStore.setState({ focusedPreview: `${action.id}:s0` });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ShapesReview action={action} />
      </QueryClientProvider>,
    );
    const row = document.querySelector(`[data-shape-key="${action.id}:s0"]`);
    expect(row?.getAttribute('data-focused')).toBe('true');
    expect(screen.getByText(/sq ft/)).toBeTruthy();
  });
});
