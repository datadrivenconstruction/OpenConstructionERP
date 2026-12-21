// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Dragging a position out of a section onto a root row sets parent_id to null (#870). */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import { createElement } from 'react';

import BOQGrid from './BOQGrid';
import type { Position } from './api';

const { seenProps } = vi.hoisted(() => ({ seenProps: [] as Array<Record<string, unknown>> }));

vi.mock('ag-grid-react', async () => {
  const React = await import('react');
  return {
    AgGridReact: React.forwardRef(function AgGridReactStub(props: Record<string, unknown>, _ref: unknown) {
      seenProps.push(props);
      return null;
    }),
  };
});

vi.mock('@/features/collab_locks', () => ({
  acquireLock: vi.fn(async () => ({ ok: true, lock: { id: 'lock-test' } })),
  releaseLock: vi.fn(async () => undefined),
}));

afterEach(() => {
  cleanup();
  seenProps.length = 0;
});

type Row = Record<string, unknown>;
const SECTION: Row = { id: 'sec-1', _isSection: true, parent_id: null };
const IN_SECTION: Row = { id: 'pos-1', parent_id: 'sec-1' };
const ROOT: Row = { id: 'pos-2', parent_id: null };

function drag(moved: Row, over: Row, rows: Row[]) {
  const onUpdatePosition = vi.fn();
  const onReorderPositions = vi.fn();
  render(
    createElement(BOQGrid, {
      positions: [] as Position[],
      onUpdatePosition,
      onReorderPositions,
      onDeletePosition: () => undefined,
      onAddPosition: () => undefined,
      onSelectSuggestion: () => undefined,
      onSaveToDatabase: () => undefined,
      onFormulaApplied: () => undefined,
      collapsedSections: new Set<string>(),
      onToggleSection: () => undefined,
      currencySymbol: '€',
      currencyCode: 'EUR',
      locale: 'en-US',
      footerRows: [],
    } as never),
  );
  const props = seenProps[seenProps.length - 1]!;
  const nodes = rows.map((data, rowIndex) => ({ data, rowIndex }));
  const api = {
    forEachNode: (fn: (n: unknown) => void) => nodes.forEach(fn),
    applyColumnState: () => undefined,
    sizeColumnsToFit: () => undefined,
  };
  (props.onGridReady as (e: unknown) => void)({ api });
  (props.onRowDragEnd as (e: unknown) => void)({
    node: { data: moved },
    overNode: nodes.find((n) => n.data === over),
  });
  return { onUpdatePosition };
}

describe('BOQGrid drag between root and sections', () => {
  it('moves a position from a section to root (parent_id null)', () => {
    const { onUpdatePosition } = drag(IN_SECTION, ROOT, [SECTION, IN_SECTION, ROOT]);
    expect(onUpdatePosition).toHaveBeenCalledWith('pos-1', { parent_id: null }, { parent_id: 'sec-1' });
  });

  it('moves a root position into a section', () => {
    const { onUpdatePosition } = drag(ROOT, IN_SECTION, [ROOT, SECTION, IN_SECTION]);
    expect(onUpdatePosition).toHaveBeenCalledWith('pos-2', { parent_id: 'sec-1' }, { parent_id: null });
  });

  it('does not update parent when the level is unchanged', () => {
    const sibling: Row = { id: 'pos-3', parent_id: 'sec-1' };
    const { onUpdatePosition } = drag(IN_SECTION, sibling, [SECTION, IN_SECTION, sibling]);
    expect(onUpdatePosition).not.toHaveBeenCalled();
  });
});
