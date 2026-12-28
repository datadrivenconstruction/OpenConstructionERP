// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k }),
}));

import { EffortSummary } from '../EffortSummary';
import { previewEffort } from '../effort';

const base = { status: 'in_progress', planned: '100', actual: '80', remaining: '40' };

describe('assignment effort', () => {
  it('forecasts actual plus remaining against the plan', () => {
    expect(previewEffort(base)).toEqual({
      actual_h: 80,
      remaining_h: 40,
      forecast_h: 120,
      difference_h: 20,
      difference_pct: 20,
      warnings: ['effort_over_plan'],
    });
  });

  it('gives no forecast while the remaining hours are blank', () => {
    const effort = previewEffort({ ...base, remaining: '' });
    expect(effort.forecast_h).toBeNull();
    expect(effort.warnings).toEqual(['effort_remaining_missing']);
    render(<EffortSummary planned="100" effort={effort} />);
    expect(screen.getByText('not estimated')).toBeTruthy();
    expect(screen.queryByText('Forecast')).toBeNull();
  });

  it('gives a forecast but no difference without a plan', () => {
    const effort = previewEffort({ ...base, planned: '' });
    expect(effort.forecast_h).toBe(120);
    expect(effort.difference_h).toBeNull();
    expect(effort.difference_pct).toBeNull();
  });

  it('keeps an entered 0 apart from a blank', () => {
    expect(previewEffort({ ...base, remaining: 0 }).forecast_h).toBe(80);
  });
});
