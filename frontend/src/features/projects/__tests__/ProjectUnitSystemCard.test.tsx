// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

vi.mock('../api', () => ({ projectsApi: { update: vi.fn() } }));

import { projectsApi } from '../api';
import { ProjectUnitSystemCard, useProjectUnitSystem } from '../ProjectUnitSystemCard';

function wrap(ui) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  usePreferencesStore.setState({ measurementSystem: 'metric' });
  projectsApi.update.mockResolvedValue({});
});

describe('ProjectUnitSystemCard', () => {
  it('asks before changing and then saves only the unit system', async () => {
    wrap(<ProjectUnitSystemCard project={{ id: 'p1', metadata: {} }} />);
    fireEvent.click(screen.getByRole('radio', { name: /Imperial/ }));
    expect(projectsApi.update).not.toHaveBeenCalled();
    expect(screen.getByText(/not changed or converted/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Change units' }));
    await waitFor(() =>
      expect(projectsApi.update).toHaveBeenCalledWith('p1', { metadata: { unit_system: 'imperial' } }),
    );
  });

  it('shows the saved system as selected and does not ask for the same one', () => {
    wrap(<ProjectUnitSystemCard project={{ id: 'p1', metadata: { unit_system: 'imperial' } }} />);
    expect(screen.getByRole('radio', { name: /Imperial/ }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: /Imperial/ }));
    expect(screen.queryByText(/not changed or converted/)).toBeNull();
  });

  it('opening a project applies its unit system to the display preference', () => {
    function Probe({ project }) {
      useProjectUnitSystem(project);
      return null;
    }
    wrap(<Probe project={{ id: 'p1', metadata: { unit_system: 'imperial' } }} />);
    expect(usePreferencesStore.getState().measurementSystem).toBe('imperial');
  });
});
