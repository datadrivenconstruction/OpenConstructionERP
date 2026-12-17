import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AssemblyProposalTable } from '../AssemblyProposalTable';
import { makeAction } from './fixtures';

describe('AssemblyProposalTable', () => {
  it('shows sources, a stated region factor and never a price for an unsourced component', () => {
    const action = makeAction({
      action_type: 'assembly.create',
      preview_kind: 'assembly',
      payload: {
        unit: 'SF',
        currency: 'USD',
        rate: null,
        components: [
          {
            name: 'Class II base',
            unit: 'CY',
            quantity: '0.0247',
            derivation: '0.667 ft x 1 SF / 27 = 0.0247 CY',
            unit_price: '50',
            cost: '1.36',
            source: { kind: 'cost_db', label: 'cwicr', region: 'US', date: '2026-07-01' },
            region_factor: { factor: '1.25', source: 'regional index 2026' },
          },
          { name: 'Polymeric sand', unit: 'LB', quantity: '0.5', unit_price: null, cost: null, source: null },
        ],
      },
    });
    render(<AssemblyProposalTable action={action} />);
    expect(screen.getByText(/0.667 ft x 1 SF/)).toBeTruthy();
    expect(screen.getByText(/cwicr, US, 2026-07-01/)).toBeTruthy();
    expect(screen.getByText(/1.25 \(regional index 2026/)).toBeTruthy();
    expect(screen.getAllByTestId('needs-price')).toHaveLength(1);
    expect(screen.getByTestId('assembly-rate').textContent).toContain('\u2014');
  });
});
