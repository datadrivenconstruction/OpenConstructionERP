// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { LayoutPreview, viewBoxFor } from '../materials/LayoutPreview';
import type { RollPlan, SheetPlan } from '../materials/materialsApi';

const poly: [number, number][] = [[0, 0], [6, 0], [6, 4], [0, 4]];

describe('viewBoxFor', () => {
  it('pads the region by 4 percent of its longer side', () => {
    expect(viewBoxFor(poly)).toBe('-0.24 -0.24 6.48 4.48');
  });
});

describe('LayoutPreview', () => {
  it('draws one band per strip and one dashed line per seam', () => {
    const plan = {
      polygon: poly,
      strips: [0, 1].map((k) => ({ strip: k, v1: 2 * k, v2: 2 * k + 2, lo: 0, hi: 6, area: 12, parts: 1, rect: [[0, 2 * k], [6, 2 * k], [6, 2 * k + 2], [0, 2 * k + 2]] })),
      seams: [{ a: [0, 2], b: [6, 2] }],
      direction_deg: 0,
      cut_list: [],
      trace: 'two strips',
    } as unknown as RollPlan;
    render(<LayoutPreview kind="rolls" plan={plan} label="Roll layout" />);
    expect(screen.getAllByTestId('roll-strip')).toHaveLength(2);
    expect(screen.getAllByTestId('roll-seam')).toHaveLength(1);
    expect(screen.getByRole('img', { name: 'Roll layout' })).toBeTruthy();
  });

  it('draws the joint pattern once and marks reused cuts', () => {
    const plan = {
      polygon: poly,
      holes: [],
      grid: { width: 0.6, height: 0.3, gap: 0.003, pattern: 'running', stagger: 0.5, angle_deg: 0, origin_layout: [0, 0] },
      cut_pieces: [
        { width: 0.2, height: 0.3, source: 'new', polygon: [[0, 0], [0.2, 0], [0.2, 0.3], [0, 0.3]] },
        { width: 0.2, height: 0.3, source: 'offcut', polygon: [[5.8, 0], [6, 0], [6, 0.3], [5.8, 0.3]] },
      ],
      trace: 'tiles',
    } as unknown as SheetPlan;
    render(<LayoutPreview kind="sheets" plan={plan} label="Tile layout" />);
    expect(screen.getAllByTestId('sheet-grid')).toHaveLength(1);
    expect(screen.getAllByTestId('cut-piece')).toHaveLength(2);
  });

  it('renders an empty state for a degenerate region instead of crashing', () => {
    const plan = { polygon: [], strips: [], seams: [], trace: '' } as unknown as RollPlan;
    render(<LayoutPreview kind="rolls" plan={plan} label="x" />);
    expect(screen.getByTestId('layout-empty')).toBeTruthy();
  });
});
