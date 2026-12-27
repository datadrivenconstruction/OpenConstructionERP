// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import type { Offer, TextBlock, TextEntry } from './api';
import { BlockEditor } from './OfferSettingsPanel';
import { OwnTexts, TextChanges, newTextId, ownTextKey } from './OfferOwnTexts';

const apiGet = vi.hoisted(() => vi.fn());
const apiPost = vi.hoisted(() => vi.fn());
vi.mock('@/shared/lib/api', async (original) => ({ ...(await original<typeof import('@/shared/lib/api')>()), apiGet, apiPost }));

const LIBRARY_ID = '0A0B0C0D-0000-4000-8000-000000000001';
const KEY = `custom:${'a'.repeat(32)}`;
const own: TextEntry = { source: 'offer', body: 'Included', block_id: null, title: 'Scaffold', position: 'conditions' };
const offer = (texts: Record<string, TextEntry> = {}) =>
  ({ id: 'o1', project_id: 'p1', locale: 'de-DE', updated_at: 'v1', texts }) as unknown as Offer;
const show = (ui: ReactElement) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

beforeEach(() => {
  apiGet.mockReset().mockResolvedValue({ items: [] });
  apiPost.mockReset().mockResolvedValue({ id: 'o1' });
});

describe('own text blocks', () => {
  it('builds keys the server accepts', () => {
    expect(ownTextKey(LIBRARY_ID)).toBe('custom:0a0b0c0d000040008000000000000001');
    expect(newTextId()).toMatch(/^[0-9a-f]{32}$/);
  });

  it('edits the title and the place, and removes with null', () => {
    const onSave = vi.fn();
    show(<OwnTexts offer={offer({ intro: { ...own }, [KEY]: own })} readOnly={false} onSave={onSave} />);
    expect(screen.getAllByTestId('own-text')).toHaveLength(1);
    fireEvent.change(screen.getByDisplayValue('Scaffold'), { target: { value: 'Crane' } });
    fireEvent.blur(screen.getByDisplayValue('Crane'));
    expect(onSave).toHaveBeenLastCalledWith({ texts: { [KEY]: { ...own, title: 'Crane' } } });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'warranty' } });
    expect(onSave).toHaveBeenLastCalledWith({ texts: { [KEY]: { ...own, title: 'Crane', position: 'warranty' } } });
    fireEvent.click(screen.getByRole('button', { name: /remove/i }));
    expect(onSave).toHaveBeenLastCalledWith({ texts: { [KEY]: null } });
  });

  it('adds a block from the library under its library id', async () => {
    apiGet.mockResolvedValue({
      items: [{ id: LIBRARY_ID, scope: 'company', kind: 'custom', name: 'Access', language: 'de', body: 'Free', position: 'intro' }],
    });
    const onSave = vi.fn();
    show(<OwnTexts offer={offer()} readOnly={false} onSave={onSave} />);
    fireEvent.click(await screen.findByRole('button', { name: /Access/ }));
    const saved = onSave.mock.calls[0]?.[0].texts;
    expect(saved[ownTextKey(LIBRARY_ID)]).toMatchObject({ source: 'company', title: 'Access', position: 'intro' });
  });

  it('is absent from an issued offer without own blocks', () => {
    show(<OwnTexts offer={offer()} readOnly onSave={vi.fn()} />);
    expect(screen.queryByRole('heading')).toBeNull();
  });
});

describe('typing while an earlier save is on its way', () => {
  const type = (from: string, to: string) => fireEvent.change(screen.getByDisplayValue(from), { target: { value: to } });

  it('keeps the text of an own block when its saved title comes back', () => {
    const ui = (entry: TextEntry) => (
      <QueryClientProvider client={client}><OwnTexts offer={offer({ [KEY]: entry })} readOnly={false} onSave={vi.fn()} /></QueryClientProvider>
    );
    const client = new QueryClient();
    const { rerender } = render(ui(own));
    type('Scaffold', 'Crane');
    fireEvent.blur(screen.getByDisplayValue('Crane'));
    type('Included', 'By others');
    rerender(ui({ ...own, title: 'Crane' }));
    expect(screen.getByDisplayValue('By others')).toBeTruthy();
    // The same field, typed in again before the answer to its first save.
    type('Crane', 'Crane 2');
    rerender(ui({ ...own, title: 'Crane', body: 'By others' }));
    expect(screen.getByDisplayValue('Crane 2')).toBeTruthy();
    // Text nobody is typing follows the server.
    rerender(ui({ ...own, title: 'Crane', body: 'New from the company' }));
    expect(screen.getByDisplayValue('New from the company')).toBeTruthy();
  });

  it('keeps the text of a library block when its saved title comes back', () => {
    const block = { id: LIBRARY_ID, scope: 'company', kind: 'custom', name: 'Access', language: 'de', body: 'Free', position: 'intro', is_default: false } as TextBlock;
    const onSave = vi.fn();
    const ui = (b: TextBlock) => <BlockEditor block={b} onSave={onSave} onDelete={vi.fn()} />;
    const { rerender } = render(ui(block));
    type('Access', 'Site access');
    fireEvent.blur(screen.getByDisplayValue('Site access'));
    type('Free', 'Kept free');
    rerender(ui({ ...block, name: 'Site access' }));
    expect(screen.getByDisplayValue('Kept free')).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(onSave).toHaveBeenLastCalledWith(expect.objectContaining({ name: 'Site access', body: 'Kept free', is_default: true }));
  });
});

describe('company texts that changed', () => {
  const change = {
    kind: 'intro', title: '', old_title: '', new_title: '', old_position: '', new_position: '',
    old_body: 'Hello', new_body: 'Good day', digest: 'abc',
  };

  it('says nothing while nothing changed', async () => {
    apiGet.mockResolvedValue({ changes: [], kept: [{ kind: 'warranty', title: '' }] });
    show(<TextChanges offer={offer()} />);
    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    expect(screen.queryByTestId('offer-text-changes')).toBeNull();
  });

  it('shows both wordings and takes over exactly the one shown', async () => {
    apiGet.mockResolvedValue({ changes: [change], kept: [{ kind: KEY, title: 'Scaffold' }] });
    show(<TextChanges offer={offer()} />);
    const box = await screen.findByTestId('offer-text-changes');
    for (const part of ['Hello', 'Good day', 'Scaffold']) expect(box.textContent).toContain(part);
    expect(apiPost).not.toHaveBeenCalled();
    fireEvent.click(within(box).getByRole('button'));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith('/v1/offers/o1/texts/changes', { texts: { intro: 'abc' } }));
  });
});
