/**
 * The variables table names its cells for a screen reader and offers the
 * variable types in the reader's language, not as the raw API values.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const { listBoqVariables } = vi.hoisted(() => ({
  listBoqVariables: vi.fn(async (_boqId: string) => [
    { name: 'GFA', type: 'number', value: '1500', description: 'Gross floor area' },
  ]),
}));

vi.mock('../api', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('../api');
  return { ...actual, boqApi: { listBoqVariables, replaceBoqVariables: vi.fn() } };
});

import { BOQVariablesDialog } from '../BOQVariablesDialog';

describe('BOQ variables dialog', () => {
  afterEach(() => cleanup());

  it('labels every cell and translates the type options', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <BOQVariablesDialog open onClose={() => {}} boqId="boq-1" />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByDisplayValue('GFA')).toBeTruthy());

    for (const el of [...screen.getAllByRole('textbox'), ...screen.getAllByRole('combobox')]) {
      expect((el.getAttribute('aria-label') ?? '').trim()).not.toBe('');
    }
    const options = screen.getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual(['Number', 'Text', 'Date']);
  });
});
