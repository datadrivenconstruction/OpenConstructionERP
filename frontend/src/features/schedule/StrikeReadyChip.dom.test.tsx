// @ts-nocheck
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual('@/shared/lib/api');
  return { ...actual, apiPost: vi.fn() };
});

import { apiPost } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { StrikeReadyChip } from './StrikeReadyChip';

describe('StrikeReadyChip', () => {
  it('tells the user when accepting the strike fails instead of doing nothing', async () => {
    apiPost.mockRejectedValue(new Error('Suggestion is no longer pending'));
    const addToast = vi.fn();
    useToastStore.setState({ addToast });
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <StrikeReadyChip activityId="a1" metadata={{ strike_suggestion: { status: 'pending', confidence: 0.9 } }} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByLabelText('Start strike today'));
    await waitFor(() => expect(addToast).toHaveBeenCalled());
    expect(addToast.mock.calls[0][0].type).toBe('error');
    expect(addToast.mock.calls[0][0].message).toContain('no longer pending');
  });
});
