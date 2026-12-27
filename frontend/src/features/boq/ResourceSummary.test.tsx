import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { useAuthStore } from '@/stores/useAuthStore';
import { ResourceSummary } from './ResourceSummary';

const state = vi.hoisted(() => ({ resources: [] as unknown[], options: undefined as unknown }));

vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string, options: Record<string, unknown> = {}) =>
    String(options.defaultValue ?? key).replace(/{{(\w+)}}/g, (_, name) => String(options[name] ?? '')) }),
}));
vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ getQueryData: vi.fn(), invalidateQueries: vi.fn() }),
  useQuery: ({ queryKey }: { queryKey: string[] }) => queryKey[0] === 'rfq-bidding' ? { data: state.options } : ({ data: {
    total_resources: state.resources.length, resources: state.resources, by_type: {}, grand_total: '0.00',
    unconverted: { USD: '40.25', JPY: '15', KWD: '-1.125' },
  }, isLoading: false, isError: false }),
}));
vi.mock('@/stores/useToastStore', () => ({ useToastStore: () => vi.fn() }));
vi.mock('@/features/costs/VariantPicker', () => ({ VariantPicker: () => null }));

describe('resource summary excluded money', () => {
  it('keeps a wholly unconverted summary visible and displays each native currency separately', () => {
    render(<ResourceSummary boqId="test" locale="en-US" currency="EUR" />);
    fireEvent.click(screen.getByRole('button', { name: 'Resource Summary' }));
    expect(screen.getByTestId('unconverted-USD').textContent).toBe('Excluded from total: 40.25 USD');
    expect(screen.getByTestId('unconverted-JPY').textContent).toBe('Excluded from total: 15 JPY');
    expect(screen.getByTestId('unconverted-KWD').textContent).toBe('Excluded from total: -1.125 KWD');
    expect(screen.getByRole('status').textContent).toContain('Set a positive rate');
  });
});

describe('resources already out for prices', () => {
  it('links the row to the request and leaves the same name of another type alone', () => {
    const row = (type: string) => ({
      name: 'Formwork', type, unit: 'h', total_quantity: 5, avg_unit_rate: 1, total_cost: 5, positions_used: 1,
    });
    state.resources = [row('subcontractor'), row('labor')];
    state.options = [
      {
        key: 'k', name: 'formwork', code: null, category: 'subcontractor', unit: 'h', quantity: '5', position_count: 1,
        used_in: [{ kind: 'tender_package', id: 't1', title: 'Shell', status: 'draft' }],
      },
    ];
    render(
      <MemoryRouter>
        <ResourceSummary boqId="test" projectId="p1" locale="en-US" currency="EUR" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: /Resource Summary/ }));
    const links = screen.getAllByRole('link', { name: /Shell/ });
    expect(links).toHaveLength(1);
    expect(links[0]!.getAttribute('href')).toBe('/tendering?package=t1');
  });

  it.each([['editor', true], ['viewer', false]] as const)('lets a %s request prices: %s', (role, shown) => {
    useAuthStore.setState({ userRole: role });
    render(
      <MemoryRouter>
        <ResourceSummary boqId="test" projectId="p1" locale="en-US" currency="EUR" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: /Resource Summary/ }));
    expect(screen.queryByTestId('rs-request') !== null).toBe(shown);
  });
});
