// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { NextStepStrip } from '../NextStepStrip';
import { nextSetupStep, type SetupProgress } from '../nextStep';

const navigate = vi.fn();
vi.mock('react-router-dom', async (orig) => ({
  ...(await orig<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
}));

const none: SetupProgress = {
  hasDatabase: false,
  hasVectors: false,
  aiConfigured: false,
  hasProjects: false,
  hasBoqs: false,
  hasQuantities: false,
};

const renderStrip = (progress: SetupProgress, extra = {}) =>
  render(
    <MemoryRouter>
      <NextStepStrip progress={progress} {...extra} />
    </MemoryRouter>,
  );

beforeEach(() => {
  localStorage.clear();
  navigate.mockClear();
});
afterEach(cleanup);

describe('nextSetupStep', () => {
  it('starts with the cost database and skips steps whose prerequisite is missing', () => {
    expect(nextSetupStep(none)?.id).toBe('database');
    expect(nextSetupStep({ ...none, hasDatabase: true, hasVectors: true, aiConfigured: true })?.id).toBe('project');
  });

  it('points at the first BOQ for quantities and is null when all is done', () => {
    const p = { ...none, hasDatabase: true, hasVectors: true, aiConfigured: true, hasProjects: true, hasBoqs: true };
    expect(nextSetupStep(p, { boqId: 'b1' })?.to).toBe('/boq/b1');
    expect(nextSetupStep({ ...p, hasQuantities: true })).toBeNull();
  });

  it('project scope only offers the BOQ steps', () => {
    expect(nextSetupStep(none, { scope: 'project' })).toBeNull();
    expect(nextSetupStep({ ...none, hasProjects: true }, { scope: 'project' })?.id).toBe('boq');
  });
});

describe('NextStepStrip', () => {
  it('shows one step and navigates on the action', () => {
    renderStrip(none);
    expect(screen.getByTestId('next-step-strip')).toHaveTextContent('Load Cost Database');
    fireEvent.click(screen.getByRole('button', { name: 'Import Database' }));
    expect(navigate).toHaveBeenCalledWith('/costs/import');
  });

  it('dismisses that step and stays hidden after a remount', () => {
    renderStrip(none);
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByTestId('next-step-strip')).toBeNull();
    cleanup();
    renderStrip(none);
    expect(screen.queryByTestId('next-step-strip')).toBeNull();
  });

  it('returns for a different step after a dismissal', () => {
    renderStrip(none);
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    cleanup();
    renderStrip({ ...none, hasDatabase: true, hasVectors: true });
    expect(screen.getByTestId('next-step-strip')).toHaveTextContent('Connect AI');
  });

  it('renders nothing when setup is complete', () => {
    renderStrip({ hasDatabase: true, hasVectors: true, aiConfigured: true, hasProjects: true, hasBoqs: true, hasQuantities: true });
    expect(screen.queryByTestId('next-step-strip')).toBeNull();
  });
});
