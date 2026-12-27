import { act, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import { ScheduleTemplatesCard } from './ScheduleTemplatesCard';

const apiGet = vi.hoisted(() => vi.fn());
vi.mock('@/shared/lib/api', async (original) => ({ ...(await original<typeof import('@/shared/lib/api')>()), apiGet }));

const settings = (name: string, updated: string) => ({
  schedule_templates: [{ name, rows: [{ kind: 'final', name: 'Rest', percent: '100', due: { type: 'invoice' } }] }],
  default_schedule: name,
  updated_at: updated,
});

it('keeps what is typed when another card saves, and shows templates that really changed', async () => {
  apiGet.mockResolvedValue(settings('Standard', '1'));
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ScheduleTemplatesCard />
    </QueryClientProvider>,
  );
  const name = () => screen.getByLabelText('Template name') as HTMLInputElement;
  await vi.waitFor(() => expect(name().value).toBe('Standard'));
  fireEvent.change(name(), { target: { value: 'Half typed' } });

  apiGet.mockResolvedValue(settings('Standard', '2'));
  await act(() => client.invalidateQueries());
  expect(name().value).toBe('Half typed');

  apiGet.mockResolvedValue(settings('From elsewhere', '3'));
  await act(() => client.invalidateQueries());
  await vi.waitFor(() => expect(name().value).toBe('From elsewhere'));
});
