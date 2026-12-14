import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ForgotPasswordPage } from '../ForgotPasswordPage';

function mockFetch(body: unknown) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })));
}

async function submit() {
  render(
    <MemoryRouter>
      <ForgotPasswordPage />
    </MemoryRouter>,
  );
  fireEvent.change(document.querySelector('input[type="email"]') as HTMLInputElement, {
    target: { value: 'a@b.co' },
  });
  fireEvent.submit(document.querySelector('form') as HTMLFormElement);
}

afterEach(() => vi.unstubAllGlobals());

describe('ForgotPasswordPage when the server has no mail', () => {
  it('says mail is not configured and does not claim a message was sent', async () => {
    mockFetch({ message: 'x', email_configured: false });
    await submit();
    await waitFor(() => expect(screen.getByTestId('reset-mail-not-configured')).toBeTruthy());
    expect(screen.queryByText(/sent password reset/i)).toBeNull();
  });

  it('keeps the generic "check your email" state when mail works', async () => {
    mockFetch({ message: 'x', email_configured: true });
    await submit();
    await waitFor(() => expect(screen.getByRole('status')).toBeTruthy());
    expect(screen.queryByTestId('reset-mail-not-configured')).toBeNull();
  });
});
