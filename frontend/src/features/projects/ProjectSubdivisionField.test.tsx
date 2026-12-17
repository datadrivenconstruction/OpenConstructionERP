import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ProjectSubdivisionField } from './ProjectSubdivisionField';
import { projectsApi } from './api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k }),
}));

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe('ProjectSubdivisionField', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('lets the user pick California for a US project', async () => {
    vi.spyOn(projectsApi, 'subdivisions').mockResolvedValue({
      country_code: 'US',
      subdivisions: [
        { code: 'US-CA', name: 'California' },
        { code: 'US-NY', name: 'New York' },
      ],
    });
    const onChange = vi.fn();
    wrap(<ProjectSubdivisionField region="" countryCode="US" value="" onChange={onChange} />);
    const select = await screen.findByRole('combobox');
    fireEvent.change(select, { target: { value: 'US-CA' } });
    expect(onChange).toHaveBeenCalledWith('US-CA');
    expect(screen.getByText('California')).toBeTruthy();
  });

  it('renders nothing when the country has no subdivisions', async () => {
    const spy = vi.spyOn(projectsApi, 'subdivisions').mockResolvedValue({ country_code: 'DE', subdivisions: [] });
    const { container } = wrap(<ProjectSubdivisionField region="Germany" countryCode={null} value="" onChange={vi.fn()} />);
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(container.querySelector('select')).toBeNull();
  });

  it('drops a pick that belongs to another country', async () => {
    vi.spyOn(projectsApi, 'subdivisions').mockResolvedValue({
      country_code: 'CA',
      subdivisions: [{ code: 'CA-ON', name: 'Ontario' }],
    });
    const onChange = vi.fn();
    wrap(<ProjectSubdivisionField region="" countryCode="CA" value="US-CA" onChange={onChange} />);
    await waitFor(() => expect(onChange).toHaveBeenCalledWith(''));
  });
});
