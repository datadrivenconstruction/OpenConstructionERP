import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/stores/useProjectContextStore', () => ({
  useProjectContextStore: (sel: (s: { activeProjectId: string }) => unknown) => sel({ activeProjectId: 'p-1' }),
}));
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    fetchTemplates: vi.fn(),
    fetchCategories: vi.fn().mockResolvedValue([]),
    fetchSubmissions: vi.fn(),
    createSubmission: vi.fn(),
  };
});

import { fetchTemplates, fetchSubmissions, createSubmission } from '../api';
import { FormsPage } from '../FormsPage';

const tpl = (over: Record<string, unknown> = {}) => ({
  id: 't-1',
  project_id: null,
  name: 'Rebar inspection',
  description: null,
  category: 'quality',
  status: 'published',
  version: 1,
  field_count: 4,
  tags: [],
  is_seed: false,
  updated_at: '2026-01-01T00:00:00Z',
  ...over,
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FormsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchTemplates).mockResolvedValue([tpl()] as never);
  vi.mocked(fetchSubmissions).mockResolvedValue([] as never);
});

describe('FormsPage', () => {
  it('lists the templates of the library', async () => {
    renderPage();
    expect(await screen.findByText('Rebar inspection')).toBeInTheDocument();
  });

  it('shows the first-run empty state with a create action', async () => {
    vi.mocked(fetchTemplates).mockResolvedValue([] as never);
    renderPage();
    expect(await screen.findByText(/No templates yet/i)).toBeInTheDocument();
  });

  it('says nothing matches, not "no templates yet", while a search is active', async () => {
    vi.mocked(fetchTemplates).mockResolvedValue([] as never);
    renderPage();
    await screen.findByText(/No templates yet/i);
    fireEvent.change(screen.getByPlaceholderText(/Search templates/i), { target: { value: 'zzz' } });
    expect(await screen.findByText(/No matching templates/i)).toBeInTheDocument();
    expect(screen.queryByText(/No templates yet/i)).not.toBeInTheDocument();
  });

  it('shows a recovery card with Retry instead of an empty library when loading fails', async () => {
    vi.mocked(fetchTemplates).mockRejectedValueOnce(new Error('boom'));
    renderPage();
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
    expect(screen.queryByText(/No templates yet/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));
    expect(await screen.findByText('Rebar inspection')).toBeInTheDocument();
  });

  it('starts a submission from "Use" in the active project', async () => {
    vi.mocked(createSubmission).mockResolvedValue({ id: 's-1' } as never);
    renderPage();
    await screen.findByText('Rebar inspection');
    fireEvent.click(screen.getByRole('button', { name: /^Use$/i }));
    await waitFor(() =>
      expect(createSubmission).toHaveBeenCalledWith(
        expect.objectContaining({ project_id: 'p-1', template_id: 't-1' }),
      ),
    );
  });

  it('shows the recovery card on the submissions tab when that list fails', async () => {
    vi.mocked(fetchSubmissions).mockRejectedValue(new Error('boom'));
    renderPage();
    await screen.findByText('Rebar inspection');
    fireEvent.click(screen.getByRole('tab', { name: /Submissions/i }));
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
  });
});
