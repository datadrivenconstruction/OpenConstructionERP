// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// "Copy link" on a sidebar row copies that row's own address and says so.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { RowIconMenu } from './Sidebar';
import { useToastStore } from '@/stores/useToastStore';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('row menu Copy link', () => {
  it('copies origin + the row route inside the click and shows a toast', () => {
    let copied = '';
    const exec = vi.fn(() => {
      copied = document.body.querySelector('textarea')?.value ?? '';
      return true;
    });
    Object.defineProperty(document, 'execCommand', { value: exec, configurable: true });
    const addToast = vi.fn();
    useToastStore.setState({ addToast } as never);
    const onClose = vi.fn();
    render(
      <RowIconMenu
        x={10}
        y={10}
        route="/tendering"
        isPinned={false}
        onTogglePin={vi.fn()}
        hasOverride={false}
        onCustomise={vi.fn()}
        onReset={vi.fn()}
        onClose={onClose}
      />,
    );
    fireEvent.click(screen.getByRole('menuitem', { name: /Copy link/ }));
    expect(exec).toHaveBeenCalledWith('copy');
    expect(copied).toBe(`${window.location.origin}/tendering`);
    expect(addToast).toHaveBeenCalledWith(expect.objectContaining({ type: 'success', message: `${window.location.origin}/tendering` }));
    expect(onClose).toHaveBeenCalled();
  });
});
