// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { CostItemFactStrip, LaborHoursSplit, ScopeOfWork, laborHoursSplit, scopeSteps } from './CostItemFacts';

const t = ((key: string, opts?: { defaultValue?: string; hours?: string }) =>
  (opts?.defaultValue ?? key).replace('{{hours}}', opts?.hours ?? '')) as never;

describe('cost item facts', () => {
  // Worked example M: excavation position, hours 8.23 workers / 4.89 operators, crew 9, mass 762 ton.
  it('splits labour hours and skips trades the base leaves empty', () => {
    expect(laborHoursSplit({ labor_hours_workers: 8.23, labor_hours_operators: 4.89, labor_hours_engineers: 0 })).toEqual([
      { key: 'workers', hours: 8.23 },
      { key: 'operators', hours: 4.89 },
    ]);
    expect(laborHoursSplit({})).toBeNull();
  });

  it('keeps only non-empty scope steps', () => {
    expect(scopeSteps({ scope_of_work: ['Dig', ' ', 'Load', 3] as never })).toEqual(['Dig', 'Load']);
    expect(scopeSteps({})).toEqual([]);
  });

  it('renders the strip only when the base gives a fact', () => {
    const { container } = render(<CostItemFactStrip meta={{}} classification={{}} t={t} />);
    expect(container.firstChild).toBeNull();
    render(
      <CostItemFactStrip
        meta={{ people_per_day: 9, mass_value: 762, mass_unit: 'ton' }}
        classification={{ masterformat: '31 00 00', masterformat_title: 'Earthwork' }}
        t={t}
      />,
    );
    expect(screen.getByText('31 00 00')).toBeTruthy();
    expect(screen.getByText('Earthwork')).toBeTruthy();
    expect(screen.getByText('ton')).toBeTruthy();
  });

  it('lists labour split and scope steps', () => {
    render(<LaborHoursSplit meta={{ labor_hours_workers: 8.23 }} t={t} />);
    expect(screen.getByTestId('labor-hours-split').textContent).toContain('Workers');
    render(<ScopeOfWork steps={['Dig', 'Load']} t={t} />);
    expect(screen.getByTestId('cost-scope-of-work').querySelectorAll('li')).toHaveLength(2);
  });
});
