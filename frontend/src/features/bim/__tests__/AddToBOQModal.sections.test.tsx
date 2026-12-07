// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The "Link to existing" list shows the bill's chapters as context-only
// headers, and the dialog can be enlarged (maximize, corner grip, keyboard).

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const mocks = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), createLinksBulk: vi.fn(), apiPost: vi.fn() }));

vi.mock('@/features/boq/api', () => ({
  boqApi: { list: (...a: unknown[]) => mocks.list(...a), get: (...a: unknown[]) => mocks.get(...a) },
}));
vi.mock('@/shared/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/shared/lib/api')>()),
  apiPost: (...a: unknown[]) => mocks.apiPost(...a),
}));
vi.mock('../api', () => ({
  createLinksBulk: (...a: unknown[]) => mocks.createLinksBulk(...a),
  fetchBIMElementsByIds: vi.fn(),
  resolveElementUUID: (_m: string, el: { id: string }) => Promise.resolve(el.id),
}));

import AddToBOQModal from '../AddToBOQModal';
import { DIALOG_SIZE_STORAGE_KEY } from '../dialogSize';
import type { BIMElementData } from '@/shared/ui/BIMViewer';

const el = (id: string) =>
  ({ id, name: `Wall ${id}`, element_type: 'Walls', quantities: { area_m2: 10 }, properties: {} }) as unknown as BIMElementData;

const P = (id: string, ordinal: string, description: string, unit: string, parent_id: string | null) => ({
  id,
  ordinal,
  description,
  unit,
  quantity: 1,
  parent_id,
});

beforeEach(() => {
  localStorage.clear();
  mocks.list.mockResolvedValue([{ id: 'b1', name: 'Shell', is_locked: false }]);
  mocks.get.mockResolvedValue({
    id: 'b1',
    positions: [
      P('c1', '01', 'Structure', '', null),
      P('a', '01.010', 'Concrete C25/30', 'm3', 'c1'),
      P('c2', '02', 'Finishes', '', null),
      P('b', '02.010', 'Concrete floor', 'm2', 'c2'),
    ],
  });
  mocks.createLinksBulk.mockResolvedValue({ created: 1, skipped: 0 });
  mocks.apiPost.mockResolvedValue([]);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  document.documentElement.dir = 'ltr';
});

function renderModal(onClose = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AddToBOQModal projectId="p" modelId="m" elements={[el('e1')]} onClose={onClose} />
    </QueryClientProvider>,
  );
  return onClose;
}

describe('AddToBOQModal chapters', () => {
  it('shows chapters as headers that are not buttons, and links only positions', async () => {
    renderModal();
    const headers = await screen.findAllByTestId('add-to-boq-header');
    expect(headers.map((h) => h.textContent)).toEqual(['01Structure', '02Finishes']);
    for (const h of headers) {
      expect(h.querySelector('button')).toBeNull();
      expect(h.getAttribute('tabindex')).toBeNull();
      fireEvent.click(h);
    }
    expect(mocks.createLinksBulk).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Concrete floor'));
    await waitFor(() => expect(mocks.createLinksBulk).toHaveBeenCalledWith('b', ['e1']));
  });

  it('keeps the chapter above a matching position while searching', async () => {
    renderModal();
    await screen.findAllByTestId('add-to-boq-header');
    fireEvent.change(screen.getByPlaceholderText(/Search positions/), { target: { value: 'floor' } });
    const headers = screen.getAllByTestId('add-to-boq-header');
    expect(headers.map((h) => h.textContent)).toEqual(['02Finishes']);
    expect(screen.queryByText('Concrete C25/30')).toBeNull();
  });
});

describe('AddToBOQModal resize', () => {
  it('maximizes, restores, and keeps the size across visits', async () => {
    renderModal();
    await screen.findAllByTestId('add-to-boq-header');
    const dialog = screen.getByTestId('add-to-boq-dialog');
    expect(dialog.style.width).toBe('');
    fireEvent.click(screen.getByTestId('add-to-boq-maximize'));
    expect(dialog.style.width).toBe(`${window.innerWidth - 32}px`);
    expect(JSON.parse(localStorage.getItem(DIALOG_SIZE_STORAGE_KEY)!).width).toBe(window.innerWidth - 32);
    fireEvent.click(screen.getByTestId('add-to-boq-maximize'));
    expect(dialog.style.width).toBe('');
    expect(localStorage.getItem(DIALOG_SIZE_STORAGE_KEY)).toBeNull();

    localStorage.setItem(DIALOG_SIZE_STORAGE_KEY, JSON.stringify({ width: 900, height: 700 }));
    cleanup();
    renderModal();
    expect((await screen.findByTestId('add-to-boq-dialog')).style.width).toBe('900px');
  });

  it('resizes with arrow keys on the grip and resets on double-click', async () => {
    renderModal();
    const grip = await screen.findByTestId('add-to-boq-resize-grip');
    const dialog = screen.getByTestId('add-to-boq-dialog');
    dialog.getBoundingClientRect = () => ({ width: 700, height: 600 }) as DOMRect;
    fireEvent.keyDown(grip, { key: 'ArrowRight' });
    expect(dialog.style.width).toBe('732px');
    fireEvent.keyDown(grip, { key: 'ArrowLeft' });
    expect(dialog.style.width).toBe('700px');
    fireEvent.doubleClick(grip);
    expect(dialog.style.width).toBe('');
  });

  it('mirrors the arrow keys in RTL', async () => {
    document.documentElement.dir = 'rtl';
    renderModal();
    const grip = await screen.findByTestId('add-to-boq-resize-grip');
    const dialog = screen.getByTestId('add-to-boq-dialog');
    dialog.getBoundingClientRect = () => ({ width: 700, height: 600 }) as DOMRect;
    fireEvent.keyDown(grip, { key: 'ArrowLeft' });
    expect(dialog.style.width).toBe('732px');
  });

  it('a drag that ends on the backdrop does not close the dialog', async () => {
    const onClose = renderModal();
    const grip = await screen.findByTestId('add-to-boq-resize-grip');
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    try {
      const backdrop = within(document.body).getByRole('dialog');
      const dialog = screen.getByTestId('add-to-boq-dialog');
      dialog.getBoundingClientRect = () => ({ width: 700, height: 600 }) as DOMRect;
      fireEvent.pointerDown(grip, { clientX: 100, clientY: 100, button: 0, pointerId: 1 });
      fireEvent.pointerMove(grip, { clientX: 140, clientY: 120, pointerId: 1 });
      fireEvent.pointerUp(grip, { clientX: 140, clientY: 120, pointerId: 1 });
      expect(dialog.style.width).toBe('780px');
      fireEvent.click(backdrop);
      expect(onClose).not.toHaveBeenCalled();
      vi.runAllTimers();
      fireEvent.click(backdrop);
      expect(onClose).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
