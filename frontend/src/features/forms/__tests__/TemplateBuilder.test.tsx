import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return { ...actual, createTemplate: vi.fn(), updateTemplate: vi.fn() };
});

import { createTemplate, updateTemplate } from '../api';
import { TemplateBuilder } from '../TemplateBuilder';

const initial = {
  id: 't-1',
  project_id: null,
  name: 'Rebar inspection',
  description: null,
  category: 'quality',
  status: 'published',
  version: 3,
  fields: [{ key: 'cover', type: 'number', label: 'Cover', unit: 'mm', required: true }],
  tags: [],
  is_seed: false,
  created_by: null,
  metadata: {},
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderBuilder(props: Record<string, unknown> = {}) {
  const onSaved = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TemplateBuilder open onClose={() => {}} initial={null} projectId="p-1" onSaved={onSaved} {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onSaved };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(createTemplate).mockResolvedValue({ ...initial, id: 't-2' } as never);
  vi.mocked(updateTemplate).mockResolvedValue(initial as never);
});

describe('TemplateBuilder', () => {
  it('cannot be saved without a name or any field, and says how to start', () => {
    renderBuilder();
    expect(screen.getByText(/No fields yet/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Create template/i })).toBeDisabled();
  });

  it('creates a template once it has a name and a labelled field', async () => {
    const { onSaved } = renderBuilder();
    fireEvent.change(screen.getByPlaceholderText(/Site safety induction/i), { target: { value: 'Pour check' } });
    fireEvent.click(screen.getByRole('button', { name: /Add field/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Short text/i }));
    const label = await screen.findByPlaceholderText(/Question \/ label/i);
    fireEvent.change(label, { target: { value: 'Mix ID' } });
    fireEvent.click(screen.getByRole('button', { name: /Create template/i }));
    await waitFor(() =>
      expect(createTemplate).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Pour check',
          project_id: null,
          fields: [expect.objectContaining({ type: 'short_text', label: 'Mix ID' })],
        }),
      ),
    );
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it('sends only the edited name when a template is renamed, not its field list', async () => {
    renderBuilder({ initial });
    const name = screen.getByDisplayValue('Rebar inspection');
    fireEvent.change(name, { target: { value: 'Rebar check' } });
    fireEvent.click(screen.getByRole('button', { name: /Save/i }));
    await waitFor(() => expect(updateTemplate).toHaveBeenCalledWith('t-1', { name: 'Rebar check' }));
  });
});
