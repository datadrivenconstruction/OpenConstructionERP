// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { MeasurementConflictDialog } from './MeasurementConflictDialog';
import type { Measurement } from '../lib/takeoff-types';

const base: Measurement = {
  id: 'm1',
  type: 'area',
  points: [],
  value: 10,
  unit: 'm2',
  label: '10 m2',
  annotation: 'Lawn',
  page: 1,
  group: 'g',
};

function setup() {
  const onResolve = vi.fn();
  render(
    <MeasurementConflictDialog
      mine={{ ...base, value: 12.5, annotation: 'My lawn' }}
      stored={{ ...base, value: 30, annotation: 'Their lawn' }}
      onResolve={onResolve}
    />,
  );
  return onResolve;
}

describe('MeasurementConflictDialog', () => {
  it('shows the stored and the own version side by side', () => {
    setup();
    expect(within(screen.getByTestId('conflict-stored')).getByText(/30/)).toBeTruthy();
    expect(within(screen.getByTestId('conflict-stored')).getByText('Their lawn')).toBeTruthy();
    expect(within(screen.getByTestId('conflict-mine')).getByText(/12/)).toBeTruthy();
    expect(within(screen.getByTestId('conflict-mine')).getByText('My lawn')).toBeTruthy();
  });

  it('keep mine resolves with "mine"', () => {
    const onResolve = setup();
    fireEvent.click(screen.getByTestId('conflict-keep-mine'));
    expect(onResolve).toHaveBeenCalledExactlyOnceWith('mine');
  });

  it('keep stored resolves with "stored"', () => {
    const onResolve = setup();
    fireEvent.click(screen.getByTestId('conflict-keep-stored'));
    expect(onResolve).toHaveBeenCalledExactlyOnceWith('stored');
  });

  it('dismissing with Escape never overwrites the stored row', () => {
    const onResolve = setup();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onResolve).toHaveBeenCalledWith('stored');
    expect(onResolve).not.toHaveBeenCalledWith('mine');
  });
});
