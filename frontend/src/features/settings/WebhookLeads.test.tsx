// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Accessibility of the webhook-leads settings card: every icon-only button
// and every select has a name a screen reader can announce, and a source can
// be selected from the keyboard instead of only by clicking its row.
//
// The i18n mock in src/test/setup.ts returns the defaultValue when a call
// passes one, so the English strings below are what the component renders.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
});
vi.mock('@/shared/lib/browser', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/browser')>('@/shared/lib/browser');
  return { ...actual, copyToClipboard: vi.fn().mockResolvedValue(true) };
});

import * as api from '@/shared/lib/api';
import { WebhookLeads } from './WebhookLeads';

const apiGet = vi.mocked(api.apiGet);
const apiPost = vi.mocked(api.apiPost);

const SOURCE = {
  id: 's1',
  name: 'Website form',
  slug: 'website',
  auth_method: 'api_key',
  project_id: null,
  ip_allowlist: [],
  is_active: true,
  rate_limit_per_min: 60,
  default_lead_source: 'web',
  created_at: '2026-12-01T10:00:00Z',
};

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <WebhookLeads />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  apiGet.mockReset();
  apiPost.mockReset();
  apiGet.mockImplementation((path: string) => {
    if (path.endsWith('/sources/')) return Promise.resolve([SOURCE]);
    if (path.includes('/mappings/')) {
      return Promise.resolve([
        {
          id: 'm1',
          source_id: 's1',
          target_field: 'contact_email',
          source_path: 'data.email',
          transform: null,
          required: true,
        },
      ]);
    }
    return Promise.resolve([]);
  });
});

describe('WebhookLeads accessibility', () => {
  it('selects a source from the keyboard and names every icon button', async () => {
    const user = userEvent.setup();
    renderCard();

    const sourceButton = await screen.findByRole('button', { name: 'Website form' });
    expect(sourceButton).toHaveAttribute('aria-pressed', 'false');
    sourceButton.focus();
    await user.keyboard('{Enter}');
    expect(sourceButton).toHaveAttribute('aria-pressed', 'true');

    expect(screen.getByRole('button', { name: 'Delete source' })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Delete mapping' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh log' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Target field' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Transform' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Authentication method' })).toBeInTheDocument();
  });

  it('names the copy buttons of a newly revealed secret', async () => {
    const user = userEvent.setup();
    apiPost.mockResolvedValue({
      ...SOURCE,
      id: 's2',
      secret: 'shh',
      ingestion_url: 'https://example.test/in/website',
    });
    renderCard();

    await user.type(await screen.findByRole('textbox', { name: 'Name' }), 'Form');
    await user.type(screen.getByRole('textbox', { name: 'Slug (a-z0-9-_)' }), 'form');
    await user.click(screen.getByRole('button', { name: 'Create source' }));

    expect(await screen.findByRole('button', { name: 'Copy secret' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy ingestion URL' })).toBeInTheDocument();
  });
});
