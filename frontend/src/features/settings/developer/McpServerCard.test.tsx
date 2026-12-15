// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <McpServerCard>: off when the module is not mounted, the endpoint and a
// copy-paste configuration when on, only admins see the switch, and a pending
// draft can be accepted from the card.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(), apiPost: vi.fn() };
});

import * as api from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { McpServerCard } from './McpServerCard';
import { clientConfig } from './mcpServerApi';

const apiGet = vi.mocked(api.apiGet);
const apiPost = vi.mocked(api.apiPost);

const STATUS = {
  enabled: true,
  endpoint: 'https://erp.example.com/mcp',
  transport: 'streamable-http',
  auth: ['bearer-api-key'],
  protocol_version: '2025-06-18',
  tools: [{ name: 'list_projects', title: 'List projects', read_only: true, description: 'Projects.' }],
  resources: [],
  prompts: [],
};

const DRAFT = {
  id: 'd-1',
  project_id: 'p-1',
  kind: 'boq_position',
  status: 'pending',
  title: '01.002 Formwork to walls',
  confidence: '0.70',
  rationale: 'Wall area',
  client_name: 'agent',
  created_at: null,
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <McpServerCard />
    </QueryClientProvider>,
  );
}

describe('McpServerCard', () => {
  beforeEach(() => {
    apiGet.mockReset();
    apiPost.mockReset();
    useAuthStore.setState({ userRole: 'admin' } as never);
  });

  it('shows Off and a switch for an admin when the module is not mounted', async () => {
    apiGet.mockRejectedValue(new Error('404'));
    renderCard();
    expect((await screen.findByTestId('developer-mcp-toggle')).textContent).toContain('Turn on');
    expect(screen.getByTestId('developer-mcp-state').textContent).toBe('Off');
  });

  it('hides the switch from a non-admin', async () => {
    useAuthStore.setState({ userRole: 'editor' } as never);
    apiGet.mockRejectedValue(new Error('404'));
    renderCard();
    await screen.findByText('Only an administrator can turn the MCP server on or off.');
    expect(screen.queryByTestId('developer-mcp-toggle')).toBeNull();
  });

  it('shows the endpoint and accepts a pending draft', async () => {
    apiGet.mockImplementation(async (path: string) =>
      (path.includes('/drafts') ? { items: [DRAFT], total: 1 } : STATUS) as never,
    );
    apiPost.mockResolvedValue({ ...DRAFT, status: 'accepted' } as never);
    renderCard();
    expect(await screen.findByTestId('developer-mcp-endpoint')).toHaveTextContent('https://erp.example.com/mcp');
    fireEvent.click(await screen.findByTestId('developer-mcp-accept'));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith('/v1/mcp-server/drafts/d-1/accept'));
  });

  it('builds a generic client configuration with a bearer placeholder', () => {
    const parsed = JSON.parse(clientConfig('https://erp.example.com/mcp'));
    expect(parsed.mcpServers.openconstructionerp.url).toBe('https://erp.example.com/mcp');
    expect(parsed.mcpServers.openconstructionerp.headers.Authorization).toMatch(/^Bearer oe_/);
  });
});
