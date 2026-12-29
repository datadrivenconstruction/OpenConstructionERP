// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { IncompleteTotalNotice, flagsFromMissingRates, mergeTotalFlags } from './IncompleteTotalNotice';

const usd = { currency: 'USD', amount: '1500.00', position_count: 2 };

describe('IncompleteTotalNotice', () => {
  it('renders nothing for a complete total, for no flags and for older data without them', () => {
    const { container, rerender } = render(<IncompleteTotalNotice flags={{ is_total_complete: true, fx_missing: [] }} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<IncompleteTotalNotice flags={undefined} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<IncompleteTotalNotice flags={{ is_total_complete: null }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('names the missing money and links to the exchange rates without opening the row around it', () => {
    const openRow = vi.fn();
    render(
      <MemoryRouter>
        <div onClick={openRow}>
          <IncompleteTotalNotice flags={{ is_total_complete: false, fx_missing: [usd] }} projectId="p1" />
        </div>
      </MemoryRouter>,
    );
    expect(screen.getByRole('status')).toHaveTextContent(/Not in the total, no exchange rate: 1.?500.00 USD/);
    const link = screen.getByRole('link', { name: 'Set exchange rate' });
    expect(link).toHaveAttribute('href', '/projects/p1/settings#fx-rates');
    fireEvent.click(link);
    expect(openRow).not.toHaveBeenCalled();
  });

  it('names blended currencies, unreadable markups and unreadable lines, with no link to rates', () => {
    render(
      <IncompleteTotalNotice
        projectId="p1"
        flags={{
          is_total_complete: false,
          blended_currencies: ['EUR', 'USD'],
          unresolved_markups: [{ name: 'Risk', reason: 'percentage', detail: 'abc' }],
          unreadable_lines: ['1.1', '1.2', '1.3', '1.4', '1.5', '1.6'],
        }}
      />,
    );
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent('the project has no currency: EUR');
    expect(notice).toHaveTextContent('Not in the total, unreadable markup: Risk');
    expect(notice).toHaveTextContent('1.5 …');
    expect(notice).not.toHaveTextContent('1.6');
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('still says so when the server gives no reason', () => {
    render(<IncompleteTotalNotice flags={{ is_total_complete: false }} />);
    expect(screen.getByRole('status')).toHaveTextContent('This total is incomplete');
  });

  it('adds up several totals per currency and ignores the complete ones', () => {
    const merged = mergeTotalFlags([
      { is_total_complete: false, fx_missing: [usd] },
      { is_total_complete: true },
      { is_total_complete: false, fx_missing: [{ currency: 'USD', amount: '500' }, { currency: 'GBP', amount: '7' }] },
    ]);
    expect(merged.is_total_complete).toBe(false);
    expect(merged.fx_missing).toEqual([
      { currency: 'USD', amount: 2000 },
      { currency: 'GBP', amount: 7 },
    ]);
    expect(mergeTotalFlags([{ is_total_complete: true }, undefined]).is_total_complete).toBe(true);
    expect(flagsFromMissingRates([]).is_total_complete).toBe(true);
    expect(flagsFromMissingRates([usd]).is_total_complete).toBe(false);
  });
});
