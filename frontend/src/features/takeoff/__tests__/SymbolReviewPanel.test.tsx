// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// @ts-nocheck
import { useState } from 'react';
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { SymbolReviewPanel } from '../components/SymbolReviewPanel';
import { startReview, type SymbolHit } from '../lib/symbol-review';

const hit = (x, y, group, confidence): SymbolHit => ({
  x, y, bbox_x0: x - 5, bbox_y0: y - 5, bbox_x1: x + 5, bbox_y1: y + 5, quad: [],
  rotation_deg: 0, mirrored: false, scale: 1, confidence, is_seed: false, group,
});

function Harness({ onApply = vi.fn(), onCancel = vi.fn() }) {
  const [r, setR] = useState(() =>
    startReview({
      page: 1,
      hits: [hit(10, 10, 'exact', 0.97), hit(30, 10, 'exact', 0.95), hit(20, 40, 'review', 0.6)],
      groups: [], seed_found: true, seed_bbox: null, note: null,
    }),
  );
  return <SymbolReviewPanel review={r} onChange={setR} onApply={onApply} onCancel={onCancel} />;
}

describe('SymbolReviewPanel', () => {
  it('shows the kept count as a badge and starts weak matches dropped', () => {
    render(<Harness />);
    expect(screen.getByTestId('symbol-review-count').textContent).toBe('2');
  });

  it('keeping a whole tier updates the count', () => {
    render(<Harness />);
    fireEvent.click(screen.getAllByRole('button', { name: /Keep all/ })[0]);
    expect(screen.getByTestId('symbol-review-count').textContent).toBe('3');
  });

  it('space toggles the focused hit and enter applies', () => {
    const onApply = vi.fn();
    render(<Harness onApply={onApply} />);
    const dlg = screen.getByTestId('symbol-review');
    fireEvent.keyDown(dlg, { key: ' ' });
    expect(screen.getByTestId('symbol-review-count').textContent).toBe('1');
    fireEvent.keyDown(dlg, { key: 'Enter' });
    expect(onApply).toHaveBeenCalledTimes(1);
  });

  it('cannot apply an empty selection and escape cancels', () => {
    const onApply = vi.fn();
    const onCancel = vi.fn();
    render(<Harness onApply={onApply} onCancel={onCancel} />);
    const dlg = screen.getByTestId('symbol-review');
    fireEvent.keyDown(dlg, { key: ' ' });
    fireEvent.keyDown(dlg, { key: 'ArrowDown' });
    fireEvent.keyDown(dlg, { key: ' ' });
    fireEvent.keyDown(dlg, { key: 'Enter' });
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.keyDown(dlg, { key: 'Escape' });
    expect(onCancel).toHaveBeenCalled();
  });
});
