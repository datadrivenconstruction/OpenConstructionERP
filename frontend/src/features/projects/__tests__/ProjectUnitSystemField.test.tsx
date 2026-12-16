// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

vi.mock('../api', () => ({ projectsApi: { unitSystemDefault: vi.fn(), update: vi.fn() } }));

import { projectsApi } from '../api';
import { ProjectUnitSystemField } from '../ProjectUnitSystemField';
import { useProjectUnitSystem } from '../ProjectUnitSystemCard';

function wrap(ui) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  usePreferencesStore.setState({ measurementSystem: 'metric', measurementSystemChosen: false });
});

describe('ProjectUnitSystemField', () => {
  it('pre-selects imperial when the market says so', async () => {
    projectsApi.unitSystemDefault.mockResolvedValue({ unit_system: 'imperial' });
    wrap(<ProjectUnitSystemField region="US" countryCode="US" value="" onChange={() => {}} />);
    await waitFor(() => expect(screen.getByLabelText('Units').value).toBe('imperial'));
    expect(projectsApi.unitSystemDefault).toHaveBeenCalledWith({ country_code: 'US', region: 'US' });
  });

  it('pre-selects metric elsewhere and lets the creator override it', async () => {
    projectsApi.unitSystemDefault.mockResolvedValue({ unit_system: 'metric' });
    const onChange = vi.fn();
    wrap(<ProjectUnitSystemField region="Germany" countryCode={null} value="" onChange={onChange} />);
    await waitFor(() => expect(projectsApi.unitSystemDefault).toHaveBeenCalled());
    expect(screen.getByLabelText('Units').value).toBe('metric');
    fireEvent.change(screen.getByLabelText('Units'), { target: { value: 'imperial' } });
    expect(onChange).toHaveBeenCalledWith('imperial');
  });
});

describe('per-user display override', () => {
  function Probe() {
    useProjectUnitSystem({ id: 'p', metadata: { unit_system: 'imperial' } });
    return null;
  }

  it('the project unit system applies while the user has not chosen one', () => {
    render(<Probe />);
    expect(usePreferencesStore.getState().measurementSystem).toBe('imperial');
  });

  it('the user own choice is kept when a project opens', () => {
    usePreferencesStore.setState({ measurementSystem: 'metric', measurementSystemChosen: true });
    render(<Probe />);
    expect(usePreferencesStore.getState().measurementSystem).toBe('metric');
  });

  it('a late account-preference sync does not undo the project system', () => {
    render(<Probe />);
    usePreferencesStore.setState({ measurementSystem: 'metric' });
    expect(usePreferencesStore.getState().measurementSystem).toBe('imperial');
  });

  it('closing the project restores the previous display system', () => {
    const { unmount } = render(<Probe />);
    expect(usePreferencesStore.getState().measurementSystem).toBe('imperial');
    unmount();
    expect(usePreferencesStore.getState().measurementSystem).toBe('metric');
  });
});
