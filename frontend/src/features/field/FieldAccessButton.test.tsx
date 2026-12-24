import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useAuthStore } from '@/stores/useAuthStore';
import { FieldAccessButton, isValidPhone, normalisePhone } from './FieldAccessButton';

const { getMock, postMock, deleteMock } = vi.hoisted(() => ({ getMock: vi.fn(), postMock: vi.fn(), deleteMock: vi.fn() }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: getMock, apiPost: postMock, apiDelete: deleteMock };
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <FieldAccessButton projectId="p1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  getMock.mockReset().mockResolvedValue({ items: [], total: 0, offset: 0, limit: 200 });
  postMock.mockReset();
  deleteMock.mockReset().mockResolvedValue(undefined);
  useAuthStore.setState({ userRole: 'manager', isAuthenticated: true });
});

describe('phone numbers', () => {
  it('accepts international numbers from any country, with or without separators', () => {
    for (const ok of ['+49 170 1234567', '+1 415-555-0134', '+81 90 1234 5678']) expect(isValidPhone(ok)).toBe(true);
    for (const bad of ['0170 1234567', '+0 123456', '12345', '']) expect(isValidPhone(bad)).toBe(false);
    expect(normalisePhone(' +49 170-123 ')).toBe('+49170123');
  });
});

describe('FieldAccessButton', () => {
  it('is not offered below manager', () => {
    useAuthStore.setState({ userRole: 'editor', isAuthenticated: true });
    wrap();
    expect(screen.queryByTestId('field-access-open')).toBeNull();
  });

  it('says so when nobody has access yet and keeps Create link off for a bad number', async () => {
    wrap();
    fireEvent.click(screen.getByTestId('field-access-open'));
    expect(await screen.findByTestId('field-access-none')).toBeInTheDocument();
    fireEvent.change(screen.getByTestId('field-access-phone'), { target: { value: '0170' } });
    expect(screen.getByRole('button', { name: 'Create link' })).toBeDisabled();
  });

  it('creates the link and shows nothing but the link', async () => {
    postMock.mockResolvedValue({
      user_id: 'u1', grant_id: 'g1', phone: '+491701234567', link_url: 'https://erp.test/field/abc?setup=1',
      expires_at: '2026-12-22T10:00:00Z',
    });
    wrap();
    fireEvent.click(screen.getByTestId('field-access-open'));
    fireEvent.change(await screen.findByTestId('field-access-phone'), { target: { value: '+49 170 1234567' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create link' }));
    expect(await screen.findByTestId('field-access-result')).toHaveTextContent('https://erp.test/field/abc');
    expect(screen.getByTestId('field-access-result')).not.toHaveTextContent('PIN');
    expect(postMock).toHaveBeenCalledWith('/v1/field-diary/invitations/', { phone: '+491701234567', project_id: 'p1' });
  });

  it('makes a new link for somebody who already has access', async () => {
    getMock.mockResolvedValue({
      items: [{ id: 'g1', phone: '+14155550134', module_key: 'field_diary', expires_at: null }],
      total: 1, offset: 0, limit: 200,
    });
    postMock.mockResolvedValue({
      user_id: 'u1', grant_id: 'g1', phone: '+14155550134', link_url: 'https://erp.test/field/new?setup=1',
      expires_at: '2026-12-22T10:00:00Z',
    });
    wrap();
    fireEvent.click(screen.getByTestId('field-access-open'));
    fireEvent.click(await screen.findByRole('button', { name: 'New link' }));
    expect(await screen.findByTestId('field-access-result')).toHaveTextContent('https://erp.test/field/new?setup=1');
    expect(postMock).toHaveBeenCalledWith('/v1/field-diary/invitations/', { phone: '+14155550134', project_id: 'p1' });
  });

  it('lists who has access and revokes', async () => {
    getMock.mockResolvedValue({
      items: [{ id: 'g1', phone: '+14155550134', module_key: 'field_diary', expires_at: null }],
      total: 1,
      offset: 0,
      limit: 200,
    });
    wrap();
    fireEvent.click(screen.getByTestId('field-access-open'));
    expect(await screen.findByTestId('field-access-list')).toHaveTextContent('+14155550134');
    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    await waitFor(() => expect(deleteMock).toHaveBeenCalledWith('/v1/field-diary/grants/g1/'));
  });
});
