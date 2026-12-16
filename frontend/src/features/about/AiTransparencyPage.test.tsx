import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { AiTransparencyPage, AI_FEATURES } from './AiTransparencyPage';

const api = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/shared/lib/api', () => ({ apiGet: api.apiGet }));

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AiTransparencyPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AiTransparencyPage', () => {
  beforeEach(() => api.apiGet.mockReset());

  it('lists every AI feature and the confirm-before-use rule', async () => {
    api.apiGet.mockResolvedValue({ enabled: true, provider: 'anthropic', self_hosted: false });
    mount();
    expect(await screen.findByText(/Your AI requests go to: anthropic/)).toBeInTheDocument();
    expect(screen.getByTestId('ai-feature-list').querySelectorAll('li')).toHaveLength(AI_FEATURES.length);
    expect(screen.getByText(/Nothing is applied to your project until a person confirms it/)).toBeInTheDocument();
  });

  it('says AI is off when the administrator switched it off', async () => {
    api.apiGet.mockResolvedValue({ enabled: false, provider: null, self_hosted: false });
    mount();
    expect(await screen.findByText('AI features are off')).toBeInTheDocument();
    expect(screen.queryByText(/Your AI requests go to/)).toBeNull();
  });

  it('tells the admin how to switch AI off', async () => {
    api.apiGet.mockResolvedValue({ enabled: true, provider: null, self_hosted: false });
    mount();
    expect(await screen.findByText(/OE_AI_ENABLED=false/)).toBeInTheDocument();
  });
});
