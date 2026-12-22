import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    fetchSubmission: vi.fn(),
    updateSubmission: vi.fn(),
    completeSubmission: vi.fn(),
  };
});

import { fetchSubmission, updateSubmission, completeSubmission } from '../api';
import { FormFiller } from '../FormFiller';

const submission = (over: Record<string, unknown> = {}) => ({
  id: 's-1',
  project_id: 'p-1',
  template_id: 't-1',
  submission_number: 'FRM-001',
  template_name: 'Site safety induction',
  template_category: 'safety',
  template_version: 2,
  template_snapshot: [
    { key: 'name', type: 'short_text', label: 'Worker name', required: true },
    { key: 'note', type: 'short_text', label: 'Remarks', required: false },
  ],
  title: null,
  location: null,
  answers: {},
  status: 'draft',
  result: null,
  completed_at: null,
  completed_by: null,
  linked_inspection_id: null,
  linked_ncr_id: null,
  metadata: {},
  created_by: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  ...over,
});

function renderFiller() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <FormFiller open onClose={() => {}} submissionId="s-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchSubmission).mockResolvedValue(submission() as never);
  vi.mocked(updateSubmission).mockResolvedValue(submission() as never);
  vi.mocked(completeSubmission).mockResolvedValue(submission({ status: 'completed', result: null }) as never);
});

describe('FormFiller', () => {
  it('does not call the server to complete while a required field is empty', async () => {
    renderFiller();
    await screen.findByText('Worker name');
    fireEvent.click(screen.getByRole('button', { name: /^Complete$/i }));
    expect(completeSubmission).not.toHaveBeenCalled();
    expect(await screen.findByText(/required field/i)).toBeInTheDocument();
  });

  it('saves the answers, then completes with them once every required field is filled', async () => {
    renderFiller();
    await screen.findByText('Worker name');
    const inputs = screen.getAllByRole('textbox');
    const nameInput = inputs.find((i) => (i as HTMLInputElement).value === '' && i.closest('label, div')?.textContent?.includes('Worker name'));
    fireEvent.change(nameInput ?? inputs[2]!, { target: { value: 'Anna' } });
    fireEvent.click(screen.getByRole('button', { name: /^Complete$/i }));
    await waitFor(() => expect(completeSubmission).toHaveBeenCalledWith('s-1', expect.objectContaining({ name: 'Anna' })));
    expect(updateSubmission).toHaveBeenCalledWith('s-1', expect.objectContaining({ answers: expect.objectContaining({ name: 'Anna' }) }));
  });

  it('shows a completed form read-only with no Complete button', async () => {
    vi.mocked(fetchSubmission).mockResolvedValue(
      submission({ status: 'completed', answers: { name: 'Anna' } }) as never,
    );
    renderFiller();
    await screen.findByText('Worker name');
    expect(screen.queryByRole('button', { name: /^Complete$/i })).not.toBeInTheDocument();
  });

  it('shows a recovery card, not an endless spinner, when the submission cannot be loaded', async () => {
    vi.mocked(fetchSubmission).mockRejectedValue(new Error('boom'));
    renderFiller();
    expect(await screen.findByText(/Couldn.t load this/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument();
  });
});
