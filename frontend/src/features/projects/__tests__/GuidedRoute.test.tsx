// @ts-nocheck
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', () => ({ projectsApi: { update: vi.fn() } }));
vi.mock('@/shared/lib/api', () => ({ apiGet: vi.fn(), getErrorMessage: () => 'err' }));

import { projectsApi } from '../api';
import { apiGet } from '@/shared/lib/api';
import { GuidedRouteStepper } from '../GuidedRouteStepper';
import { PROJECT_WIDGET_IDS } from '../projectWidgetRegistry';
import { confirmationPatch, currentGuidedStep, deriveGuidedSteps, GUIDED_STEPS } from '../guidedRoute';

function wrap(ui) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('deriveGuidedSteps', () => {
  it('AI steps need a human confirm even when data exists', () => {
    const s = deriveGuidedSteps({ takeoff: true, boq: true }, {});
    const by = Object.fromEntries(s.map((x) => [x.step.key, x.status]));
    expect(by.drawings).toBe('done');
    expect(by.takeoff).toBe('review');
    expect(by.scale).toBe('review');
    expect(by.risks).toBe('todo');
  });

  it('a confirmation finishes the step and moves the current marker', () => {
    const s = deriveGuidedSteps({ takeoff: true }, { scale: '2026-01-01T00:00:00Z' });
    expect(s.find((x) => x.step.key === 'scale').status).toBe('done');
    expect(currentGuidedStep(s).step.key).toBe('takeoff');
  });

  it('confirmation patch keeps other steps and can clear one', () => {
    const meta = { guided_route_confirmed: { scale: 'a' } };
    const on = confirmationPatch(meta, 'takeoff', true, new Date('2026-01-02T00:00:00Z'));
    expect(on.guided_route_confirmed).toEqual({ scale: 'a', takeoff: '2026-01-02T00:00:00.000Z' });
    expect(confirmationPatch(on, 'scale', false).guided_route_confirmed).toEqual({ takeoff: '2026-01-02T00:00:00.000Z' });
  });

  it('every step points at a route', () => {
    expect(GUIDED_STEPS.every((x) => x.to.startsWith('/'))).toBe(true);
  });
});

describe('the guided route as a project page widget', () => {
  it('is offered for hiding, above the phase ribbon by default', () => {
    expect(PROJECT_WIDGET_IDS.indexOf('guided-route')).toBe(PROJECT_WIDGET_IDS.indexOf('phase-ribbon') - 1);
  });
});

describe('GuidedRouteStepper', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiGet.mockResolvedValue({ takeoff: true });
    projectsApi.update.mockResolvedValue({});
  });

  it('shows data-derived state and saves a confirmation in project metadata', async () => {
    wrap(<GuidedRouteStepper project={{ id: 'p1', metadata: {} }} />);
    await waitFor(() => expect(screen.getByTestId('guided-step-takeoff').dataset.status).toBe('review'));
    expect(screen.getByTestId('guided-step-drawings').dataset.status).toBe('done');
    fireEvent.click(screen.getByTestId('guided-step-takeoff').querySelector('button'));
    await waitFor(() => expect(projectsApi.update).toHaveBeenCalledTimes(1));
    const [id, body] = projectsApi.update.mock.calls[0];
    expect(id).toBe('p1');
    expect(Object.keys(body.metadata.guided_route_confirmed)).toEqual(['takeoff']);
  });

  it('shows a confirmed step as done with a way to reopen it', async () => {
    wrap(<GuidedRouteStepper project={{ id: 'p1', metadata: { guided_route_confirmed: { takeoff: '2026-01-01T00:00:00Z' } } }} />);
    await waitFor(() => expect(screen.getByTestId('guided-step-takeoff').dataset.status).toBe('done'));
    expect(screen.getByTestId('guided-step-takeoff').textContent).toContain('Reopen');
  });
});

describe('drawing to bid path', () => {
  it('runs drawings, scale, takeoff, bill, subcontractor prices, proposal in that order', () => {
    const keys = GUIDED_STEPS.map((x) => x.key);
    const at = (k: string) => keys.indexOf(k);
    expect(at('drawings')).toBeLessThan(at('scale'));
    expect(at('scale')).toBeLessThan(at('takeoff'));
    expect(at('takeoff')).toBeLessThan(at('boq'));
    expect(at('boq')).toBeLessThan(at('bid'));
    expect(at('bid')).toBeLessThan(at('proposal'));
  });

  it('subcontractor prices wait for a person once a bid package exists', () => {
    const s = deriveGuidedSteps({ takeoff: true, boq: true, tendering: true }, {});
    expect(s.find((x) => x.step.key === 'bid').status).toBe('review');
    expect(deriveGuidedSteps({ boq: true }, {}).find((x) => x.step.key === 'bid').status).toBe('todo');
  });

  it('the client proposal is finished only by a person signing it off', () => {
    const open = deriveGuidedSteps({ boq: true, tendering: true }, {});
    expect(open.find((x) => x.step.key === 'proposal').status).toBe('review');
    const done = deriveGuidedSteps({ boq: true, tendering: true }, { proposal: '2026-01-01T00:00:00Z' });
    expect(done.find((x) => x.step.key === 'proposal').status).toBe('done');
  });
});
