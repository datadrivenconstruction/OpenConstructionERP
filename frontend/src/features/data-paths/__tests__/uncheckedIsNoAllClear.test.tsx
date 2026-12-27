import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { HealthPanel } from '../DataPathsPage';

const show = (unchecked: { path_id: string; upstream: string; downstream: string }[]) =>
  render(
    <MemoryRouter>
      <HealthPanel health={[]} unchecked={unchecked} hasProject />
    </MemoryRouter>,
  );

describe('project health panel', () => {
  it('says all clear only when every critical path was checked', () => {
    show([]);
    expect(screen.queryByText('No important data is missing')).not.toBeNull();
  });

  it('names the paths that could not be checked instead of saying all clear', () => {
    show([{ path_id: 'p', upstream: 'oe_tendering', downstream: 'oe_contracts' }]);
    expect(screen.queryByText('No important data is missing')).toBeNull();
    expect(screen.getByTestId('dp-unchecked').textContent).toContain('Could not be checked');
    expect(screen.queryByTestId('dp-health-item')).toBeNull();
  });
});
