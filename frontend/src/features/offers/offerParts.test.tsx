import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AcceptDialog, CustomerAddressForm, CustomerEmpty, DiscardRevision, DraftNotice, IssueConfirm, MarkupPreviewTable, MarkupPresentationField, PlaceholderChips, SendAction } from './offerParts';
import { insertAt, type MarkupPreview, type Offer } from './api';
import { patternHasSequence } from './OfferSettingsPanel';

const created = vi.fn();
const failNext = { value: false };
const discarded = vi.hoisted(() => vi.fn());
const addressSaved = vi.hoisted(() => vi.fn().mockResolvedValue(undefined));
vi.mock('./api', async (orig) => {
  const mod = await orig<typeof import('./api')>();
  return {
    ...mod,
    discardRevision: (...a: unknown[]) => discarded(...a),
    saveBillingAddress: (...a: unknown[]) => addressSaved(...a),
    createCustomer: (...a: unknown[]) => (failNext.value ? Promise.reject(new Error('422 Unprocessable Entity')) : created(...a)),
  };
});

describe('DiscardRevision', () => {
  const offer = { id: 'b', revision: 'B', discardable: true } as Offer;

  it('is offered only for a draft revision', () => {
    const { container } = render(<DiscardRevision offer={{ ...offer, discardable: false }} onDiscarded={vi.fn()} onError={vi.fn()} />);
    expect(container.textContent).toBe('');
  });

  it('asks first, then hands over the revision that is current again', async () => {
    const current = { id: 'a', revision: 'A', status: 'sent' };
    discarded.mockResolvedValueOnce(current);
    const onDiscarded = vi.fn();
    render(<DiscardRevision offer={offer} onDiscarded={onDiscarded} onError={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Discard draft revision' }));
    expect(discarded).not.toHaveBeenCalled();
    const dialog = screen.getByRole('alertdialog');
    fireEvent.click(Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent?.includes('Discard draft revision'))!);
    await waitFor(() => expect(onDiscarded).toHaveBeenCalledWith(current));
    expect(discarded).toHaveBeenCalledWith('b');
  });

  it('reports a refusal and keeps the draft', async () => {
    discarded.mockRejectedValueOnce(new Error('409'));
    const onDiscarded = vi.fn();
    const onError = vi.fn();
    render(<DiscardRevision offer={offer} onDiscarded={onDiscarded} onError={onError} />);
    fireEvent.click(screen.getByRole('button', { name: 'Discard draft revision' }));
    const dialog = screen.getByRole('alertdialog');
    fireEvent.click(Array.from(dialog.querySelectorAll('button')).find((b) => b.textContent?.includes('Discard draft revision'))!);
    await waitFor(() => expect(onError).toHaveBeenCalled());
    expect(onDiscarded).not.toHaveBeenCalled();
  });
});

describe('SendAction', () => {
  it('is disabled and names the first error while the offer cannot be sent', () => {
    const onSend = vi.fn();
    render(<SendAction canSend={false} firstError="No customer is set." pending={false} onSend={onSend} />);
    const button = screen.getByRole('button') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByTestId('send-blocked-reason').textContent).toBe('No customer is set.');
    fireEvent.click(button);
    expect(onSend).not.toHaveBeenCalled();
  });

  it('sends when nothing blocks it and shows no reason', () => {
    const onSend = vi.fn();
    render(<SendAction canSend firstError={null} pending={false} onSend={onSend} />);
    fireEvent.click(screen.getByRole('button'));
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('send-blocked-reason')).toBeNull();
  });
});

describe('PlaceholderChips', () => {
  it('hands the clicked placeholder to the editor', () => {
    const onInsert = vi.fn();
    render(<PlaceholderChips onInsert={onInsert} />);
    fireEvent.click(screen.getByText('{valid_until}'));
    expect(onInsert).toHaveBeenCalledWith('{valid_until}');
  });

  it('inserts at the caret and replaces a selection', () => {
    expect(insertAt('Valid until .', 12, 12, '{valid_until}')).toEqual({ text: 'Valid until {valid_until}.', caret: 25 });
    expect(insertAt('abcdef', 1, 4, 'X').text).toBe('aXef');
  });
});

describe('CustomerEmpty', () => {
  beforeEach(() => created.mockReset());

  it('creates the customer in place and picks it at once', async () => {
    created.mockResolvedValue({ id: 'c-1' });
    const onCreated = vi.fn();
    render(<CustomerEmpty projectId="p-1" country="DE" onCreated={onCreated} />);
    fireEvent.click(screen.getByText('Add customer'));
    fireEvent.change(screen.getByLabelText('Customer name'), { target: { value: 'Muster GmbH' } });
    fireEvent.click(screen.getByText('Add customer'));
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('c-1'));
    expect(created).toHaveBeenCalledWith(expect.objectContaining({ name: 'Muster GmbH', projectId: 'p-1', setAsProjectClient: true }));
  });

  it('offers a picker for existing contacts and a friendly error when creation fails', async () => {
    failNext.value = true;
    render(<CustomerEmpty projectId="p-1" country="US" onCreated={vi.fn()} />);
    expect(screen.getByTestId('offer-customer-picker')).toBeTruthy();
    fireEvent.click(screen.getByText('Add customer'));
    fireEvent.change(screen.getByLabelText('Customer name'), { target: { value: 'Jane Doe' } });
    fireEvent.click(screen.getByText('Add customer'));
    await waitFor(() => expect(screen.getByText(/could not be saved/)).toBeTruthy());
    expect(screen.queryByText(/422/)).toBeNull();
    failNext.value = false;
  });

  it('does not submit without a name', () => {
    render(<CustomerEmpty projectId="p-1" country="DE" onCreated={vi.fn()} />);
    fireEvent.click(screen.getByText('Add customer'));
    expect((screen.getByRole('button', { name: 'Add customer' }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('AcceptDialog', () => {
  const offer = { totals: { not_included: [{ ordinal: '2.1', description: 'Terrace', total: '3000.00' }] } } as unknown as Offer;

  it('accepts without a contract and explains why when the permission is missing', () => {
    const onConfirm = vi.fn();
    render(<AcceptDialog offer={offer} canCreateContract={false} pending={false} onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByTestId('contract-blocked-reason')).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox', { name: /2\.1/ }));
    fireEvent.click(screen.getAllByText('Mark accepted').pop() as HTMLElement);
    expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({ optional_ordinals: ['2.1'], create_contract: false }));
  });

  it('creates the contract by default when allowed', () => {
    const onConfirm = vi.fn();
    render(<AcceptDialog offer={offer} canCreateContract pending={false} onConfirm={onConfirm} onCancel={vi.fn()} />);
    fireEvent.click(screen.getAllByText('Mark accepted').pop() as HTMLElement);
    expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({ create_contract: true }));
  });
});

describe('numbering pattern', () => {
  it('needs a sequence part', () => {
    expect(patternHasSequence('ANG-{year}-{seq:4}')).toBe(true);
    expect(patternHasSequence('ANG-{year}')).toBe(false);
  });
});

describe('MarkupPresentationField', () => {
  it('folds markups into unit prices by default and hides the line options', () => {
    const onChange = vi.fn();
    render(<MarkupPresentationField value="spread" readOnly={false} onChange={onChange} />);
    const box = screen.getByTestId('offer-spread-markups') as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(screen.queryByRole('radio')).toBeNull();
    expect(screen.getByTestId('offer-rounding-note').textContent).toMatch(/no markup lines/);
    fireEvent.click(box);
    expect(onChange).toHaveBeenCalledWith('lines');
  });

  it('offers lines or a section once spreading is off, and turns it back on', () => {
    const onChange = vi.fn();
    render(<MarkupPresentationField value="lines" readOnly={false} onChange={onChange} />);
    expect(screen.getAllByRole('radio')).toHaveLength(2);
    fireEvent.click(screen.getByTestId('offer-spread-markups'));
    expect(onChange).toHaveBeenCalledWith('spread');
  });
});

const PREVIEW: MarkupPreview = {
  currency: 'EUR',
  mode: 'spread',
  rows: [
    { ordinal: '1', description: 'Tiling', unit: 'm2', quantity: '7', role: 'base', unit_rate_before: '3.33', unit_rate_after: '3.58', total_before: '23.31', total_after: '25.06', rounding_adjustment: '' },
    { ordinal: '3', description: 'Skip hire', unit: 'pcs', quantity: '1', role: 'base', unit_rate_before: '5.00', unit_rate_after: '5.16', total_before: '5.00', total_after: '5.16', rounding_adjustment: '-0.02' },
  ],
  markups: [{ label: 'Overhead', amount: '1.37' }],
  net_folded: '30.22',
  net_itemised: '30.22',
  totals_match: true,
  residual: { ordinal: '3', amount: '-0.02' },
};

describe('MarkupPreviewTable', () => {
  it('shows the customer prices, the unchanged total and where the rounding cents went when markups are folded in', () => {
    render(<MarkupPreviewTable preview={PREVIEW} spread />);
    expect(screen.getAllByTestId('offer-markup-preview-row')).toHaveLength(2);
    expect(screen.getByText(/3\.58/)).toBeTruthy();
    expect(screen.getByTestId('offer-markup-preview-total').textContent).toContain('30.22');
    expect(screen.getByTestId('offer-markup-preview-residual').textContent).toMatch(/-.?0\.02/);
    expect(screen.queryByTestId('offer-markup-preview-lines')).toBeNull();
  });

  it('lists each markup as its own line when they are not folded in', () => {
    render(<MarkupPreviewTable preview={PREVIEW} spread={false} />);
    expect(screen.getByTestId('offer-markup-preview-lines').textContent).toContain('Overhead');
    expect(screen.queryByTestId('offer-markup-preview-residual')).toBeNull();
  });

  it('warns when the two views disagree in total', () => {
    render(<MarkupPreviewTable preview={{ ...PREVIEW, totals_match: false }} spread />);
    expect(screen.getByTestId('offer-markup-preview-total').textContent).toMatch(/differ/);
  });

  it('draws nothing for an estimate without priced lines', () => {
    const { container } = render(<MarkupPreviewTable preview={{ ...PREVIEW, rows: [] }} spread />);
    expect(container.firstChild).toBeNull();
  });
});

describe('draft watermark path', () => {
  it('explains the watermark without a second issue button', () => {
    render(<DraftNotice />);
    expect(screen.getByTestId('offer-draft-notice').textContent).toMatch(/DRAFT watermark/);
    expect(screen.queryByRole('button', { name: 'Issue offer' })).toBeNull();
  });

  it('keeps the header action as the one way to issue, blocked while the offer has errors', () => {
    const onSend = vi.fn();
    const { rerender } = render(<SendAction canSend firstError={null} pending={false} onSend={onSend} />);
    fireEvent.click(screen.getByRole('button', { name: 'Issue offer' }));
    expect(onSend).toHaveBeenCalledTimes(1);
    rerender(<SendAction canSend={false} firstError="Missing customer" pending={false} onSend={onSend} />);
    expect((screen.getByRole('button', { name: 'Issue offer' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('asks for confirmation that says what issuing does before it sends', () => {
    const onConfirm = vi.fn();
    render(<IssueConfirm open number="AN-1 A" pending={false} onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByText(/watermark disappears/)).toBeTruthy();
    expect(onConfirm).not.toHaveBeenCalled();
    const buttons = screen.getAllByRole('button', { name: 'Issue offer' });
    fireEvent.click(buttons[buttons.length - 1]!);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

describe('CustomerAddressForm', () => {
  it('saves once street and city are there, then lets the offer reread the customer', async () => {
    const onSaved = vi.fn();
    render(<CustomerAddressForm contactId="c1" address={{ country: 'US' }} onSaved={onSaved} />);
    expect((screen.getByRole('button') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/street/i), { target: { value: '1 Garden Way' } });
    fireEvent.change(screen.getByLabelText(/city/i), { target: { value: 'Napa' } });
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(addressSaved).toHaveBeenCalledWith('c1', { country: 'US', street: '1 Garden Way', city: 'Napa' });
  });
});
