import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { PlanActualControl, PlanActualLegend } from './PlanActualControl';
import type { PlanActualActivity } from './colors';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k }),
}));

describe('PlanActualControl', () => {
  it('switches the mode and the critical flag', () => {
    const onMode = vi.fn();
    const onCritical = vi.fn();
    render(<PlanActualControl mode="off" onModeChange={onMode} critical={false} onCriticalChange={onCritical} hasCpm />);
    fireEvent.click(screen.getByTestId('plan-actual-mode-variance'));
    expect(onMode).toHaveBeenCalledWith('variance');
    expect(screen.getByTestId('plan-actual-mode-off').getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByTestId('plan-actual-critical'));
    expect(onCritical).toHaveBeenCalledWith(true);
  });

  it('disables the critical toggle until a critical path exists', () => {
    const onCritical = vi.fn();
    render(<PlanActualControl mode="plan" onModeChange={vi.fn()} critical={false} onCriticalChange={onCritical} hasCpm={false} />);
    const btn = screen.getByTestId('plan-actual-critical') as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    fireEvent.click(btn);
    expect(onCritical).not.toHaveBeenCalled();
  });
});

describe('PlanActualLegend', () => {
  const a = (state: PlanActualActivity['state'], critical = false): PlanActualActivity => ({
    id: state + critical,
    name: 'x',
    wbs_code: '1',
    planned_pct: 0,
    actual_pct: 10,
    variance_pct: 0,
    state,
    critical,
    total_float: null,
    element_ids: [],
  });

  it('counts variance states and open critical activities', () => {
    render(<PlanActualLegend mode="variance" critical activities={[a('late', true), a('late'), a('ahead')]} />);
    const rows = screen.getByTestId('plan-actual-legend').querySelectorAll('li');
    expect(rows[0]?.textContent).toContain('Behind plan2');
    expect(rows[1]?.textContent).toContain('Ahead of plan1');
    expect(rows[3]?.textContent).toContain('Critical path1');
  });

  it('renders nothing when nothing is painted', () => {
    const { container } = render(<PlanActualLegend mode="off" critical={false} activities={[]} />);
    expect(container.firstChild).toBeNull();
  });
});
