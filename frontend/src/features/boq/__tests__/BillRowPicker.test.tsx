import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { BillRowPicker } from '../BillRowPicker';
import { anchorOptions, rememberSection, rememberedSection, sectionOptions } from '../sectionChoice';

const bill = [
  { id: 's2', ordinal: '02', description: 'Roof', unit: 'section', quantity: 0, unit_rate: 0, sort_order: 9 },
  { id: 's1', ordinal: '01', description: 'Walls', unit: '', quantity: '0', unit_rate: '0', sort_order: 0 },
  { id: 'p2', ordinal: '01.20', description: 'Plaster', unit: 'm2', quantity: 1, unit_rate: 1, parent_id: 's1', sort_order: 4 },
  { id: 'p1', ordinal: '01.10', description: 'Concrete', unit: 'm3', quantity: 2, unit_rate: 5, parent_id: 's1', sort_order: 2 },
  { id: 's12', ordinal: '01.30', description: 'Inner walls', unit: 'section', parent_id: 's1', sort_order: 5 },
  { id: 'p3', ordinal: '30', description: 'No unit yet', unit: '', quantity: 3, unit_rate: 2, sort_order: 10 },
];

describe('sectionChoice', () => {
  beforeEach(() => localStorage.clear());

  it('lists sections in tree order with their depth', () => {
    expect(sectionOptions(bill)).toEqual([
      { id: 's1', label: '01 Walls', depth: 0 },
      { id: 's12', label: '01.30 Inner walls', depth: 1 },
      { id: 's2', label: '02 Roof', depth: 0 },
    ]);
  });

  it('offers only the lines directly inside the section as anchors', () => {
    expect(anchorOptions(bill, 's1').map((a) => a.id)).toEqual(['p1', 'p2']);
    expect(anchorOptions(bill, '').map((a) => a.id)).toEqual(['p3']);
  });

  it('remembers the last section per bill, while it exists', () => {
    expect(rememberedSection('b1', bill)).toBe('');
    rememberSection('b1', 's12');
    expect(rememberedSection('b1', bill)).toBe('s12');
    expect(rememberedSection('b2', bill)).toBe('');
    expect(rememberedSection('b1', bill.filter((p) => p.id !== 's12'))).toBe('');
    rememberSection('b1', '');
    expect(rememberedSection('b1', bill)).toBe('');
  });
});

describe('BillRowPicker', () => {
  const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
  function Harness() {
    const [value, setValue] = useState('s2');
    return (
      <form onSubmit={onSubmit}>
        <BillRowPicker
          options={sectionOptions(bill)}
          value={value}
          onChange={setValue}
          noneLabel="No section"
          ariaLabel="Section"
          testId="pick"
        />
        <output data-testid="value">{value}</output>
      </form>
    );
  }

  it('shows the choice, narrows by name or number and takes the first match on Enter', () => {
    render(<Harness />);
    const input = screen.getByRole('combobox', { name: 'Section' }) as HTMLInputElement;
    expect(input.value).toBe('02 Roof');
    fireEvent.focus(input);
    expect(screen.getAllByRole('option')).toHaveLength(4);
    fireEvent.change(input, { target: { value: 'inner' } });
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['01.30 Inner walls']);
    expect(screen.getByRole('option').style.paddingInlineStart).toBe('1.25rem');
    expect(fireEvent.keyDown(input, { key: 'Enter' })).toBe(false); // the form is not submitted
    expect(screen.getByTestId('value').textContent).toBe('s12');
    expect(input.value).toBe('01.30 Inner walls');
  });

  it('goes back to the choice when a search is abandoned, and can clear it', () => {
    render(<Harness />);
    const input = screen.getByRole('combobox') as HTMLInputElement;
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'zzz' } });
    fireEvent.blur(input);
    expect(input.value).toBe('02 Roof');
    fireEvent.focus(input);
    fireEvent.mouseDown(screen.getByText('No section'));
    expect(screen.getByTestId('value').textContent).toBe('');
  });
});
