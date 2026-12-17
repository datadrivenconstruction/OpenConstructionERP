// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup, screen, fireEvent } from '@testing-library/react';

import { QuantityFactorDialog } from './QuantityFactorDialog';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? key,
  }),
}));

afterEach(cleanup);

function setup(value: string | null = null, scope: 'boq' | 'section' = 'boq') {
  const onApply = vi.fn();
  const onClose = vi.fn();
  render(<QuantityFactorDialog scope={scope} label="Walls" value={value} onApply={onApply} onClose={onClose} />);
  return { onApply, onClose, input: screen.getByRole('textbox') as HTMLInputElement };
}

describe('QuantityFactorDialog', () => {
  it('prefills the current factor and applies a valid edit', () => {
    const { onApply, input } = setup('1.05');
    expect(input.value).toBe('1.05');
    fireEvent.change(input, { target: { value: '1.2' } });
    fireEvent.click(screen.getByText('Apply'));
    expect(onApply).toHaveBeenCalledWith('1.2');
  });

  it('clears the default when the field is emptied', () => {
    const { onApply, input } = setup('1.05');
    fireEvent.change(input, { target: { value: '' } });
    fireEvent.click(screen.getByText('Apply'));
    expect(onApply).toHaveBeenCalledWith(null);
  });

  it.each(['0', '-1', '11', 'abc'])('rejects %s and disables Apply', (bad) => {
    const { onApply, input } = setup();
    fireEvent.change(input, { target: { value: bad } });
    expect(screen.getByText('Enter a factor above 0 and at most 10.')).toBeTruthy();
    const apply = screen.getByText('Apply') as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onApply).not.toHaveBeenCalled();
  });

  it('shows the section heading and name, and closes on cancel and Escape', () => {
    const { onClose, input } = setup(null, 'section');
    expect(screen.getByText('Default quantity factor for the section')).toBeTruthy();
    expect(screen.getByText('Walls')).toBeTruthy();
    fireEvent.click(screen.getByText('Cancel'));
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
