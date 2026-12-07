// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const m = vi.hoisted(() => ({
  listLinks: vi.fn(),
  deleteLink: vi.fn(),
  getQuantityLinks: vi.fn(),
  deleteQuantityLink: vi.fn(),
  updatePosition: vi.fn(),
  getPosition: vi.fn(),
}));

vi.mock('@/features/bim/api', () => ({ listLinks: m.listLinks, deleteLink: m.deleteLink }));
vi.mock('../../api', () => ({
  boqApi: {
    getQuantityLinks: m.getQuantityLinks,
    deleteQuantityLink: m.deleteQuantityLink,
    updatePosition: m.updatePosition,
    getPosition: m.getPosition,
  },
}));

import { useToastStore } from '@/stores/useToastStore';
import { PositionBimUnlinkButton } from '../PositionBimUnlinkButton';

afterEach(() => {
  cleanup();
  Object.values(m).forEach((f) => f.mockReset());
  useToastStore.setState({ toasts: [] });
});

function mount(onDone = vi.fn()) {
  m.listLinks.mockResolvedValue({ items: [{ id: 'l1' }] });
  m.deleteLink.mockResolvedValue(undefined);
  m.getQuantityLinks.mockResolvedValue([{ id: 'q1', element_source: 'own' }]);
  m.deleteQuantityLink.mockResolvedValue(undefined);
  m.updatePosition.mockResolvedValue({});
  m.getPosition.mockResolvedValue({ cad_element_ids: ['stray'] });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PositionBimUnlinkButton positionId="p1" boqId="b1" elementCount={3} onDone={onDone} />
    </QueryClientProvider>,
  );
  return onDone;
}

describe('PositionBimUnlinkButton', () => {
  it('asks with the element count and changes nothing on cancel', async () => {
    mount();
    fireEvent.click(screen.getByTestId('bim-unlink-button'));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('Unlink the 3 element(s) of this line?');
    expect(dialog.textContent).toContain('the current quantity stays');
    const cancel = Array.from(dialog.querySelectorAll('button')).find(
      (b) => b.getAttribute('data-testid') !== 'confirm-dialog-confirm',
    )!;
    fireEvent.click(cancel);
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(m.listLinks).not.toHaveBeenCalled();
  });

  it('unlinks after confirmation and closes the popover', async () => {
    const onDone = mount();
    fireEvent.click(screen.getByTestId('bim-unlink-button'));
    fireEvent.click(await screen.findByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(m.deleteLink).toHaveBeenCalledWith('l1');
    expect(m.updatePosition).toHaveBeenCalledWith('p1', { cad_element_ids: [] });
    expect(m.deleteQuantityLink).toHaveBeenCalledWith('p1', 'q1');
  });

  it('says so when the role cannot delete links, and leaves model links alone', async () => {
    const onDone = mount();
    m.deleteLink.mockRejectedValue({ status: 403 });
    fireEvent.click(screen.getByTestId('bim-unlink-button'));
    fireEvent.click(await screen.findByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(useToastStore.getState().toasts).toHaveLength(1));
    expect(useToastStore.getState().toasts[0]!.title).toBe('Your role cannot remove BIM links. Ask a project manager.');
    expect(m.deleteQuantityLink).not.toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });
});
