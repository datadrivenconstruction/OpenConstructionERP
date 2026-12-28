// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';
import type { Offer, OfferEmailDraft } from './api';
import { EmailAction, EmailDeliveries } from './OfferEmail';

const apiGet = vi.hoisted(() => vi.fn());
const apiPost = vi.hoisted(() => vi.fn());
vi.mock('@/shared/lib/api', async (original) => ({ ...(await original<typeof import('@/shared/lib/api')>()), apiGet, apiPost }));

const DRAFT: OfferEmailDraft = {
  configured: true, refusal: '', to: 'bau@muster.test', subject: 'Angebot 7 A', message: 'Guten Tag', reply_to: 'me@firm.test',
  filename: '7-A.pdf', rtl: false, deliveries: [],
};
const offer = (over: Partial<Offer> = {}) => ({ id: 'o1', number: '7', revision: 'A', status: 'draft', ...over }) as unknown as Offer;
const show = (ui: ReactElement) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const open = async (o: Offer) => {
  show(<EmailAction offer={o} canSend includeImages={false} />);
  fireEvent.click(screen.getByRole('button'));
};
/** The form is on screen before its effects have run; a click in between loses the answer. */
const formReady = async () => {
  const to = await screen.findByDisplayValue('bau@muster.test');
  await act(async () => {});
  return to;
};
const answer = (status: string, reason = '') =>
  apiPost.mockImplementation((path: string) =>
    Promise.resolve(path.endsWith('/preview') ? { html: '<p>Guten Tag</p>' } : { offer: offer({ status: 'sent' }), delivery: { id: 'd1', recipient: 'x@y.test', status, reason } }),
  );
const sends = () => apiPost.mock.calls.filter(([path]) => path === '/v1/offers/o1/email');

beforeEach(() => {
  apiGet.mockReset().mockResolvedValue(DRAFT);
  apiPost.mockReset();
  answer('sent');
});

describe('e-mailing an offer', () => {
  it('says so when no mail server is set up and offers no way to send', async () => {
    apiGet.mockResolvedValue({ ...DRAFT, configured: false });
    await open(offer());
    expect(await screen.findByTestId('offer-email-off')).toBeTruthy();
    expect(screen.queryByDisplayValue('bau@muster.test')).toBeNull();
  });

  it('sends only on a click, to the edited recipient, and warns that a draft is issued', async () => {
    await open(offer());
    const to = await formReady();
    expect(screen.getByTestId('offer-email-issues')).toBeTruthy();
    fireEvent.change(to, { target: { value: 'chef@muster.test' } });
    expect(sends()).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: /^send$/i }));
    await waitFor(() => expect(sends()).toHaveLength(1));
    expect(sends()[0]?.[1]).toEqual({
      to: 'chef@muster.test', subject: 'Angebot 7 A', message: 'Guten Tag', issue: true, include_images: false,
    });
    await waitFor(() => expect(screen.queryByDisplayValue('chef@muster.test')).toBeNull());
  });

  it('keeps the dialog open and shows the reason when the mail was refused', async () => {
    answer('failed', 'mailbox unknown');
    await open(offer({ status: 'sent' }));
    await formReady();
    expect(screen.queryByTestId('offer-email-issues')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^send$/i }));
    expect((await screen.findByRole('alert')).textContent).toContain('mailbox unknown');
  });

  it('asks to check with the recipient when the mail may have arrived', async () => {
    answer('unconfirmed');
    await open(offer({ status: 'sent' }));
    await formReady();
    fireEvent.click(screen.getByRole('button', { name: /^send$/i }));
    const said = (await screen.findByRole('alert')).textContent;
    expect(said).toMatch(/not confirmed/i);
    expect(said).not.toMatch(/was not sent/i);
  });

  it('is switched off with the reason for a user who may not send', async () => {
    apiGet.mockResolvedValue({ ...DRAFT, refusal: 'Demo accounts cannot send e-mail.' });
    show(<EmailAction offer={offer()} canSend includeImages />);
    expect(await screen.findByText('Demo accounts cannot send e-mail.')).toBeTruthy();
    expect((screen.getByRole('button') as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the letter in a frame that may run nothing', async () => {
    await open(offer());
    await formReady();
    const frame = document.querySelector('iframe') as HTMLIFrameElement;
    expect(frame.getAttribute('sandbox')).toBe('');
    await waitFor(() => expect(frame.getAttribute('srcdoc')).toContain('Guten Tag'), { timeout: 2000 });
  });

  it('is not offered for a declined or superseded offer', () => {
    for (const status of ['declined', 'superseded', 'expired'] as const) {
      const { unmount } = show(<EmailAction offer={offer({ status })} canSend includeImages />);
      expect(screen.queryByRole('button')).toBeNull();
      unmount();
    }
  });
});

it('lists every attempt with its outcome', async () => {
  const row = { subject: 's', requested_at: '2026-12-27T10:00:00Z', finished_at: null, reason: '' };
  apiGet.mockResolvedValue({
    ...DRAFT,
    deliveries: [
      { ...row, id: '1', recipient: 'a@x.test', status: 'sent' },
      { ...row, id: '2', recipient: 'b@x.test', status: 'failed', reason: 'mailbox unknown' },
      { ...row, id: '3', recipient: 'c@x.test', status: 'unconfirmed' },
    ],
  });
  show(<EmailDeliveries offerId="o1" />);
  const text = (await screen.findByTestId('offer-deliveries')).textContent;
  for (const part of ['a@x.test', 'b@x.test', 'mailbox unknown', 'c@x.test']) expect(text).toContain(part);
});
