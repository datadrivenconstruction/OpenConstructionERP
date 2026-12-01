// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The expected sheet set as a reader meets it: one headline that says how far
// the package is and what is missing, tiles coloured by state, filters, the
// schedule badge, and the warning in the issue dialog.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

vi.mock('react-i18next', async () => (await import('./i18nMock')).i18nMockModule);
vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return { ...actual, getPackageSheets: vi.fn(), getReleaseCompleteness: vi.fn() };
});

import * as api from '../api';
import type { CompletenessSummary, PackageSheets, SheetResult } from '../api';
import {
  CompletenessBadge,
  ReleaseCompletenessBadge,
  ReleaseCompletenessNote,
  SheetSetPanel,
  completenessHeadline,
} from '../SheetSetPanel';
import { context, deliverable } from './fixtures';
import { enT } from './i18nMock';

const mocked = vi.mocked(api);
const t = enT as unknown as Parameters<typeof completenessHeadline>[0];

function wrap(node: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>);
}

function sheet(code: string, over: Partial<SheetResult> = {}): SheetResult {
  return {
    id: `s-${code}`,
    code,
    title: `Sheet ${code}`,
    required: true,
    target: 'S2',
    due_date: null,
    state: 'ok',
    late: false,
    container_id: null,
    container_code: null,
    suitability: 'S2',
    revision_id: null,
    ...over,
  };
}

function summary(over: Partial<CompletenessSummary> = {}): CompletenessSummary {
  return {
    state: 'incomplete',
    derived: false,
    expected: 12,
    present: 10,
    ok: 10,
    missing: ['011', '012'],
    wrong_status: [],
    late: [],
    extras: [],
    ...over,
  };
}

beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

describe('completenessHeadline', () => {
  it('reads "10 of 12, missing 011, 012"', () => {
    expect(completenessHeadline(t, summary())).toBe('10 of 12, missing 011, 012');
  });

  it('names wrong-status sheets when none is missing, and the plain count when complete', () => {
    expect(completenessHeadline(t, summary({ missing: [], present: 12, wrong_status: ['003'] }))).toBe(
      '12 of 12, wrong status 003',
    );
    expect(completenessHeadline(t, summary({ state: 'complete', missing: [], present: 12 }))).toBe('12 of 12');
  });

  it('says so when there is no list, and shortens a long missing list', () => {
    expect(completenessHeadline(t, undefined)).toBe('No sheet list');
    const missing = Array.from({ length: 10 }, (_, i) => String(i + 1).padStart(3, '0'));
    expect(completenessHeadline(t, summary({ present: 2, missing }))).toMatch(/missing 001, .*008 \+2$/);
  });
});

describe('CompletenessBadge', () => {
  it('shows the headline for a package with a list and nothing for one without', () => {
    const { rerender } = render(<CompletenessBadge t={t} line={deliverable({ completeness: summary(), completeness_state: 'incomplete' })} />);
    expect(screen.getByTestId('completeness-badge')).toHaveTextContent('10 of 12, missing 011, 012');
    rerender(<CompletenessBadge t={t} line={deliverable({ completeness: undefined, completeness_state: 'no_plan' })} />);
    expect(screen.queryByTestId('completeness-badge')).toBeNull();
  });
});

describe('SheetSetPanel', () => {
  const data: PackageSheets = {
    deliverable: deliverable(),
    gate: 'block',
    verdict: {
      ...summary({ expected: 4, present: 2, ok: 1, missing: ['003'], wrong_status: ['002'], late: ['003'], extras: ['099'] }),
      sheets: [
        sheet('001'),
        sheet('002', { state: 'wrong_status', suitability: 'S1' }),
        sheet('003', { state: 'missing', suitability: null, late: true, due_date: '2026-01-10' }),
      ],
    },
  };

  it('colours tiles by state, names extras and the gate, and filters', async () => {
    mocked.getPackageSheets.mockResolvedValue(data);
    wrap(<SheetSetPanel ctx={context()} line={deliverable()} onClose={() => undefined} />);

    expect(await screen.findByTestId('sheet-headline')).toHaveTextContent('2 of 4, missing 003');
    expect(screen.getByTestId('sheet-gate')).toHaveTextContent('Issuing it incomplete is blocked');
    expect(screen.getByTestId('sheet-extras')).toHaveTextContent('Not on the list: 099');
    const states = screen.getAllByTestId('sheet-tile').map((el) => el.getAttribute('data-state'));
    expect(states).toEqual(['ok', 'wrong_status', 'missing']);
    expect(screen.getByText('Late, due 2026-01-10')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('sheet-filter-missing'));
    expect(screen.getAllByTestId('sheet-tile').map((el) => el.textContent)).toEqual([expect.stringContaining('003')]);
    fireEvent.click(screen.getByTestId('sheet-filter-late'));
    expect(screen.getAllByTestId('sheet-tile')).toHaveLength(1);
    fireEvent.click(screen.getByTestId('sheet-filter-all'));
    expect(screen.getAllByTestId('sheet-tile')).toHaveLength(3);
  });
});

describe('ReleaseCompletenessNote', () => {
  it('lists the incomplete packages of a release and stays silent when the gate is off', async () => {
    const incomplete = [{ ...summary(), deliverable_id: 'd1', code: 'DL-001', title: 'Permit drawings' }];
    mocked.getReleaseCompleteness.mockResolvedValue({ mode: 'warn', packages: incomplete, incomplete });
    wrap(<ReleaseCompletenessNote projectId="p1" releaseId="r1" />);
    expect(await screen.findByTestId('release-completeness')).toHaveTextContent('Incomplete packages: DL-001');
    cleanup();

    mocked.getReleaseCompleteness.mockResolvedValue({ mode: 'off', packages: incomplete, incomplete });
    wrap(<ReleaseCompletenessNote projectId="p1" releaseId="r2" />);
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId('release-completeness')).toBeNull();
  });
});

describe('ReleaseCompletenessBadge', () => {
  it('marks a release complete or names its incomplete packages', async () => {
    const pkg = { ...summary(), deliverable_id: 'd1', code: 'DL-001', title: 'Permit drawings' };
    mocked.getReleaseCompleteness.mockResolvedValue({ mode: 'warn', packages: [pkg], incomplete: [pkg] });
    wrap(<ReleaseCompletenessBadge projectId="p1" releaseId="r1" />);
    expect(await screen.findByTestId('release-completeness-badge')).toHaveTextContent('Incomplete packages: DL-001');
    cleanup();

    const done = { ...pkg, state: 'complete' as const, missing: [] };
    mocked.getReleaseCompleteness.mockResolvedValue({ mode: 'warn', packages: [done], incomplete: [] });
    wrap(<ReleaseCompletenessBadge projectId="p1" releaseId="r2" />);
    expect(await screen.findByTestId('release-completeness-badge')).toHaveTextContent('Complete');
  });
});
