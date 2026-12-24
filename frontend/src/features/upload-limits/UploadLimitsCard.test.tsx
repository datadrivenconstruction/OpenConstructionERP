// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { UploadLimitsCard } from './UploadLimitsCard';

const apiGet = vi.fn();
const apiPut = vi.fn();
vi.mock('@/shared/lib/api', () => ({
  apiGet: (...args: unknown[]) => apiGet(...args),
  apiPut: (...args: unknown[]) => apiPut(...args),
}));

const MB = 1024 * 1024;
const row = (key: string, limit: number, min = 1) => ({
  key, limit_bytes: limit * MB, default_bytes: limit * MB, min_bytes: min * MB, max_bytes: 4096 * MB,
});

describe('UploadLimitsCard', () => {
  it('saves one limit in bytes and blocks a value outside its range', async () => {
    apiGet.mockResolvedValue([row('photo', 50), row('direct', 2048, 64)]);
    apiPut.mockResolvedValue([row('photo', 50), row('direct', 128, 64)]);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <UploadLimitsCard />
      </QueryClientProvider>,
    );
    await screen.findByText(/The project document library and some other uploads keep fixed limits/);
    const input = (await screen.findByLabelText('Direct storage uploads')) as HTMLInputElement;
    const save = screen.getByRole('button', { name: 'Save: Direct storage uploads' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    for (const bad of ['63', '4097', '', '100.5']) {
      fireEvent.change(input, { target: { value: bad } });
      expect(save.disabled).toBe(true);
    }
    fireEvent.change(input, { target: { value: '128' } });
    fireEvent.click(save);
    await waitFor(() => expect(apiPut).toHaveBeenCalledWith('/v1/upload-limits/direct/', { limit_bytes: 128 * MB }));
    await waitFor(() => expect(input.value).toBe('128'));
    expect((screen.getByLabelText('Photos') as HTMLInputElement).value).toBe('50');
  });
});
