// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MENU_CUSTOMIZE_PLACE_KEY, MenuCustomizeButton, useMenuCustomizePlace } from './MenuCustomizeButton';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (_key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? _key }),
}));

const onOpen = vi.fn();

function Harness({ iconified = false }: { iconified?: boolean }) {
  const [place, move] = useMenuCustomizePlace();
  return <MenuCustomizeButton place={place} iconified={iconified} onOpen={onOpen} onMove={move} />;
}

const place = () => screen.getByTestId('sidebar-customize-row').getAttribute('data-place');

beforeEach(() => {
  localStorage.clear();
  onOpen.mockClear();
});
afterEach(() => cleanup());

describe('customize menu button', () => {
  it('starts at the top, moves to the bottom and stays there after a reload', () => {
    const view = render(<Harness />);
    expect(place()).toBe('top');
    fireEvent.click(screen.getByRole('button', { name: 'Move this button to the bottom of the menu' }));
    expect(place()).toBe('bottom');
    expect(onOpen).not.toHaveBeenCalled();
    view.unmount();
    render(<Harness />);
    expect(place()).toBe('bottom');
  });

  it('comes back to the top', () => {
    localStorage.setItem(MENU_CUSTOMIZE_PLACE_KEY, 'bottom');
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Move this button to the top of the menu' }));
    expect(place()).toBe('top');
    expect(localStorage.getItem(MENU_CUSTOMIZE_PLACE_KEY)).toBe('top');
  });

  it('opens the menu settings, also in the narrow menu where the arrow is dropped', () => {
    render(<Harness iconified />);
    fireEvent.click(screen.getByRole('button', { name: 'Customize menu' }));
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('sidebar-customize-move')).toBeNull();
  });
});
