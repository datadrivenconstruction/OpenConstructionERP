import { afterEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { FourDLooksPanel } from '../FourDLooksPanel';
import { getFourDAppearance, resetFourDAppearance } from '../fourDAppearanceStore';
import { DEFAULT_APPEARANCE } from '../fourDTaskTypes';

afterEach(() => {
  resetFourDAppearance();
  localStorage.clear();
});

describe('FourDLooksPanel', () => {
  it('edits a look, persists it and resets to the defaults', () => {
    render(<FourDLooksPanel />);
    fireEvent.click(screen.getByTestId('bim-4d-looks-toggle'));
    fireEvent.change(screen.getByTestId('bim-4d-color-demolish-in_progress'), { target: { value: '#00ff00' } });
    fireEvent.click(screen.getByTestId('bim-4d-visible-demolish-completed'));
    fireEvent.change(screen.getByTestId('bim-4d-opacity-construct-not_started'), { target: { value: '0.5' } });
    const a = getFourDAppearance();
    expect(a.demolish.in_progress.color).toBe('#00ff00');
    expect(a.demolish.completed.visible).toBe(true);
    expect(a.construct.not_started.opacity).toBe(0.5);
    expect(JSON.parse(localStorage.getItem('oe.4d.appearance')!).demolish.in_progress.color).toBe('#00ff00');
    fireEvent.click(screen.getByTestId('bim-4d-looks-reset'));
    expect(getFourDAppearance()).toEqual(DEFAULT_APPEARANCE);
  });

  it('lists every task type and stays closed until toggled', () => {
    render(<FourDLooksPanel />);
    expect(screen.queryByTestId('bim-4d-looks-demolish')).toBeNull();
    fireEvent.click(screen.getByTestId('bim-4d-looks-toggle'));
    for (const type of ['construct', 'demolish', 'temporary', 'install', 'maintain']) {
      expect(screen.getByTestId(`bim-4d-looks-${type}`)).toBeTruthy();
    }
  });
});
