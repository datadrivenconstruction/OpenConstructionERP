import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    listEquipment: vi.fn(),
    createEquipment: vi.fn(),
    listCertificationTypes: vi.fn().mockResolvedValue([]),
  };
});

import { listEquipment, createEquipment } from './api';
import { EquipmentPage } from './EquipmentPage';

const page = (items: unknown[]) => ({ items, total: items.length, offset: 0, limit: 200 });

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <EquipmentPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listEquipment).mockResolvedValue(
    page([
      {
        id: 'e-1', code: 'EXC-001', name: 'CAT 320 Excavator', type_code: 'excavator', ownership: 'owned',
        status: 'active', hour_meter: 120, odometer_km: 0, depreciation_method: 'straight_line', currency: 'EUR',
        metadata: {}, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
      },
    ]) as never,
  );
  vi.mocked(createEquipment).mockResolvedValue({ id: 'e-2' } as never);
});

describe('EquipmentPage', () => {
  it('renders the asset register', async () => {
    renderPage();
    expect(await screen.findByText('CAT 320 Excavator')).toBeInTheDocument();
    expect(screen.getByText('EXC-001')).toBeInTheDocument();
  });

  it('shows the empty state when the fleet is empty', async () => {
    vi.mocked(listEquipment).mockResolvedValue(page([]) as never);
    renderPage();
    expect(await screen.findByText(/No equipment yet/i)).toBeInTheDocument();
  });

  it('shows an error with Retry when the register fails, and retry reloads it', async () => {
    vi.mocked(listEquipment).mockRejectedValueOnce(new Error('boom'));
    renderPage();
    expect(await screen.findByText(/Could not load equipment/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));
    expect(await screen.findByText('CAT 320 Excavator')).toBeInTheDocument();
  });

  it('registers a new asset with the typed code and name', async () => {
    renderPage();
    await screen.findByText('CAT 320 Excavator');
    fireEvent.click(screen.getAllByRole('button', { name: /New Asset/i })[0]!);
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByPlaceholderText('EXC-001'), { target: { value: 'CRN-002' } });
    fireEvent.change(within(dialog).getByPlaceholderText(/CAT 320 Excavator/), { target: { value: 'Tower crane' } });
    const buttons = within(dialog).getAllByRole('button');
    fireEvent.click(buttons[buttons.length - 1]!);
    await waitFor(() =>
      expect(createEquipment).toHaveBeenCalledWith(expect.objectContaining({ code: 'CRN-002', name: 'Tower crane' })),
    );
  });
});
