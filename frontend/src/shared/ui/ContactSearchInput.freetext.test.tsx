// A company that is not in Contacts can still be typed: the typed text is reported to the caller.
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn().mockResolvedValue({ items: [], total: 0 }) };
});

import { ContactSearchInput } from './ContactSearchInput';

describe('ContactSearchInput free text', () => {
  it('reports typed text through onTextChange', () => {
    const onTextChange = vi.fn();
    render(<ContactSearchInput value="" onChange={vi.fn()} onTextChange={onTextChange} companiesOnly showBrowse={false} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Meridian Homes' } });
    expect(onTextChange).toHaveBeenCalledWith('Meridian Homes');
  });
});
