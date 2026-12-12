import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { HistoricalRangePanel } from './HistoricalRange';

describe('HistoricalRangePanel markup', () => {
  it('never nests an interactive element inside a button', () => {
    const qc = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <HistoricalRangePanel positions={[{ id: 'p1', ordinal: '1', description: 'x' }]} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nested = container.querySelectorAll('button button, button [role="button"], button a[href], a button');
    expect(nested.length).toBe(0);
    expect(container.querySelectorAll('button').length).toBeGreaterThanOrEqual(2);
  });
});
