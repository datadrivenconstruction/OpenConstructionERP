import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SalesTaxesEditor } from './SalesTaxesEditor';

const GST = { code: 'GST', label: 'GST', rate: '5' };
const QST = { code: 'QST_QC', label: 'QST', rate: '9.975' };

describe('SalesTaxesEditor', () => {
  it('saves a changed rate on leaving the field and nothing when it did not change', () => {
    const onCommit = vi.fn();
    render(<SalesTaxesEditor taxes={[GST]} onCommit={onCommit} />);
    const rate = screen.getByLabelText('Rate, %');
    fireEvent.blur(rate);
    expect(onCommit).not.toHaveBeenCalled();
    fireEvent.change(rate, { target: { value: '7,5' } });
    fireEvent.blur(rate);
    expect(onCommit).toHaveBeenCalledWith([{ code: 'GST', label: 'GST', rate: '7.5' }]);
  });

  it('keeps an unfinished second tax to itself and says what is missing', () => {
    const onCommit = vi.fn();
    render(<SalesTaxesEditor taxes={[GST]} onCommit={onCommit} />);
    fireEvent.click(screen.getByRole('button', { name: /Add tax/ }));
    fireEvent.change(screen.getAllByLabelText('Rate, %')[1]!, { target: { value: '9.975' } });
    fireEvent.blur(screen.getAllByLabelText('Rate, %')[1]!);
    expect(onCommit).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toBeTruthy();
    fireEvent.change(screen.getAllByLabelText('Tax name')[1]!, { target: { value: 'QST' } });
    fireEvent.blur(screen.getAllByLabelText('Tax name')[1]!);
    expect(onCommit).toHaveBeenCalledWith([GST, { ...QST, code: '' }]);
  });

  it('takes the market taxes in one click', () => {
    const onCommit = vi.fn();
    render(<SalesTaxesEditor taxes={[{ code: '', label: '', rate: '14.975' }]} suggested={[GST, QST]} onCommit={onCommit} />);
    fireEvent.click(screen.getByRole('button', { name: /GST 5% \+ QST 9.975%/ }));
    expect(onCommit).toHaveBeenCalledWith([GST, QST]);
  });

  it('sends the same rate again after a save that failed, and not after one that worked', async () => {
    const onCommit = vi.fn().mockResolvedValueOnce(false).mockResolvedValue(true);
    render(<SalesTaxesEditor taxes={[GST]} onCommit={onCommit} />);
    const rate = screen.getByLabelText('Rate, %');
    fireEvent.change(rate, { target: { value: '7' } });
    fireEvent.blur(rate);
    await Promise.resolve();
    fireEvent.blur(rate);
    expect(onCommit).toHaveBeenCalledTimes(2);
    await Promise.resolve();
    fireEvent.blur(rate);
    expect(onCommit).toHaveBeenCalledTimes(2);
  });

  it('is read-only on an issued document', () => {
    render(<SalesTaxesEditor taxes={[GST, QST]} disabled onCommit={vi.fn()} />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});
