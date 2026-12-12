import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ICellRendererParams } from 'ag-grid-community';

import { DescriptionCellRenderer } from './cellRenderers';

const t = (key: string, opts?: Record<string, unknown>) =>
  String(opts?.defaultValue ?? key).replace('{{count}}', String(opts?.count ?? ''));

function renderRow(data: Record<string, unknown>) {
  const params = {
    data: { id: 'p1', description: 'Wall', ...data },
    value: 'Wall',
    context: { t },
    node: { rowPinned: undefined, group: false },
  } as unknown as ICellRendererParams;
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <DescriptionCellRenderer {...params} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Design provenance chip', () => {
  it('shows Design with the element count', () => {
    renderRow({ metadata: { provenance: { source: 'design', element_ids: ['a', 'b', 'c'] } } });
    const chip = screen.getByTestId('boq-provenance-chip');
    expect(chip.textContent).toBe('Design');
    expect(chip.getAttribute('title')).toBe('Created from the design model: 3 elements.');
  });

  it('counts zero when element_ids is missing or not a list', () => {
    renderRow({ metadata: { provenance: { source: 'design', element_ids: 'x' } } });
    expect(screen.getByTestId('boq-provenance-chip').getAttribute('title')).toContain(': 0 elements');
  });

  it('wins over a catalogue source on the same line', () => {
    renderRow({
      source: 'cost_database',
      metadata: { cost_item_code: 'C-1', provenance: { source: 'design', element_ids: [] } },
    });
    expect(screen.getByTestId('boq-provenance-chip').textContent).toBe('Design');
  });

  it('shows no Design chip for another provenance source or none', () => {
    renderRow({ metadata: { provenance: { source: 'manual' } } });
    expect(screen.queryByTestId('boq-provenance-chip')).toBeNull();
  });

  it('keeps the catalogue chip when there is no design lineage', () => {
    renderRow({ source: 'cost_database', metadata: { cost_item_code: 'C-1' } });
    expect(screen.getByTestId('boq-provenance-chip').textContent).toBe('C-1');
  });
});
