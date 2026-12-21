// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { useId, type ReactNode } from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { withLabelTarget } from './labelTarget';

function Field({ label, children }: { label: string; children: ReactNode }) {
  const target = withLabelTarget(children, useId());
  return (
    <div>
      <label htmlFor={target.htmlFor}>{label}</label>
      {target.children}
    </div>
  );
}

describe('withLabelTarget', () => {
  it('names a native control by the label above it', () => {
    render(
      <Field label="Invoice number">
        <input />
      </Field>,
    );
    expect(screen.getByRole('textbox', { name: 'Invoice number' })).toBeInTheDocument();
  });

  it('keeps an id the control already has', () => {
    render(
      <Field label="Due date">
        <input id="due" />
      </Field>,
    );
    expect(screen.getByRole('textbox', { name: 'Due date' })).toHaveAttribute('id', 'due');
  });

  it('skips a leading empty slot the same way the clone does', () => {
    const show = false;
    render(
      <Field label="Account">
        {show && <span />}
        <select>
          <option>4000</option>
        </select>
      </Field>,
    );
    // The first slot is empty, so nothing is named and no label points at nothing.
    expect(screen.queryByRole('combobox', { name: 'Account' })).toBeNull();
    expect(document.querySelector('label')).not.toHaveAttribute('for');
  });

  it('leaves a custom component alone', () => {
    function Picker() {
      return <div>picker</div>;
    }
    render(
      <Field label="Supplier">
        <Picker />
      </Field>,
    );
    expect(document.querySelector('label')).not.toHaveAttribute('for');
  });
});
