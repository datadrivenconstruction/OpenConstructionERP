// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The permanent-delete confirmation on an archived project card is a
// destructive dialog: it must be announced by its question, keep Tab inside
// it, and back out on Escape exactly like its Cancel button.

import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', () => ({
  apiGet: vi.fn(async () => []),
  apiPatch: vi.fn(async () => ({})),
  apiPost: vi.fn(async () => ({})),
  apiDelete: vi.fn(async () => undefined),
}));

vi.mock('@/shared/ui', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/ui')>();
  return { ...actual, ProjectMap: () => null, ProjectWeather: () => null };
});

import { apiDelete } from '@/shared/lib/api';
import { ProjectCard } from '../ProjectsPage';
import type { Project } from '../api';

const ARCHIVED = {
  id: 'p-1',
  name: 'Tower',
  status: 'archived',
  description: '',
  classification_standard: 'din276',
  currency: 'EUR',
  region: '',
  metadata: {},
  created_at: '2026-09-01T00:00:00Z',
  updated_at: '2026-09-01T00:00:00Z',
} as unknown as Project;

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProjectCard project={ARCHIVED} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('permanent delete confirmation', () => {
  it('is named, keeps Tab inside, and Escape cancels without deleting', async () => {
    const user = userEvent.setup();
    renderCard();
    await user.click(screen.getByRole('button', { name: 'Project actions for Tower' }));
    await user.click(screen.getByRole('button', { name: /Delete permanently/ }));

    const dialog = screen.getByRole('dialog', { name: 'Delete this project permanently?' });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    for (let i = 0; i < 4; i += 1) {
      await user.tab();
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
    }

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(apiDelete).not.toHaveBeenCalled();
  });
});
