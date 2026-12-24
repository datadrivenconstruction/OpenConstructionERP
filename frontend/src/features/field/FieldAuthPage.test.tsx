import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import { FieldAuthPage } from './FieldAuthPage';

const fetchMock = vi.fn();

function open(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/field/:token" element={<FieldAuthPage />} />
        <Route path="/field" element={<p>shell</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockReset().mockResolvedValue(
    new Response(JSON.stringify({ session_token: 's', project_id: 'p1', user_id: 'u1', module_key: 'field_diary' })),
  );
});

describe('FieldAuthPage', () => {
  it('has an invited worker choose the PIN and type it twice', async () => {
    open('/field/abc?setup=1');
    expect(screen.getByRole('heading')).toHaveTextContent('Choose your PIN');
    type('PIN', '482913');
    type('Repeat the PIN', '482914');
    fireEvent.click(screen.getByRole('button'));
    expect(await screen.findByText('The two PINs do not match.')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    type('Repeat the PIN', '482913');
    fireEvent.click(screen.getByRole('button'));
    expect(await screen.findByText('shell')).toBeInTheDocument();
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body)).toEqual({ token: 'abc', pin: '482913' });
  });

  it('asks for the PIN once when the link came with one', async () => {
    open('/field/abc');
    expect(screen.queryByLabelText('Repeat the PIN')).toBeNull();
    type('PIN', '482913');
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  });
});
