// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({ apiPost: vi.fn() }));
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, ...api };
});
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? key,
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

import { MailCheckCard } from '../MailCheckCard';

describe('MailCheckCard', () => {
  beforeEach(() => {
    api.apiPost.mockReset();
  });

  it('shows the server answer when no mail server is configured', async () => {
    api.apiPost.mockResolvedValue({ success: false, message: 'Outbound email is not configured.' });
    render(<MailCheckCard />);
    fireEvent.click(screen.getByRole('button', { name: /send test e-mail/i }));
    await waitFor(() =>
      expect(screen.getByTestId('mail-check-result').textContent).toContain('not configured'),
    );
    expect(api.apiPost).toHaveBeenCalledWith('/v1/integrations/email/send-test/', {});
  });

  it('shows success', async () => {
    api.apiPost.mockResolvedValue({ success: true, message: 'Test email sent to a@b.c' });
    render(<MailCheckCard />);
    fireEvent.click(screen.getByRole('button', { name: /send test e-mail/i }));
    await waitFor(() => expect(screen.getByTestId('mail-check-result').textContent).toContain('sent'));
  });

  it('explains a refused request (non-admin) instead of failing silently', async () => {
    api.apiPost.mockImplementation(async () => {
      throw new Error('403');
    });
    render(<MailCheckCard />);
    fireEvent.click(screen.getByRole('button', { name: /send test e-mail/i }));
    const result = await screen.findByTestId('mail-check-result');
    expect(result.textContent).toContain('administrator');
  });
});
