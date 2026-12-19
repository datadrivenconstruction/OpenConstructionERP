// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Every cell of a measurement row is named for a screen reader: the column it
 * sits in and the row it belongs to, so "Length 2" is not just "edit text".
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { usePreferencesStore } from '@/stores/usePreferencesStore';

interface SentLine {
  formula: string;
  variables: Record<string, string>;
  factor: string;
  sign: string;
}

const { computeMeasurement, getMeasurement } = vi.hoisted(() => {
  const sheet = (total: string, lines: unknown[] = []) => ({
    item_ref: '340.10',
    description: 'WC cubicles',
    unit: 'pcs',
    lines,
    total_quantity: total,
    has_errors: false,
    reconciliation: { matches: false, difference: '1002.5' },
  });
  return {
    computeMeasurement: vi.fn(
      async (_positionId: string, _body: { lines: SentLine[]; unit?: string }) => sheet('10602.5'),
    ),
    getMeasurement: vi.fn(async (_positionId: string) => sheet('0')),
    sheet,
  };
});

vi.mock('../api', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('../api');
  return { ...actual, boqApi: { computeMeasurement, getMeasurement } };
});

import { MeasurementDrawer } from '../MeasurementDrawer';
import type { Position } from '../api';

const position = {
  id: 'pos-1',
  ordinal: '340.10',
  description: 'WC cubicles',
  unit: 'm2',
  quantity: 9600,
} as unknown as Position;

function renderDrawer() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MeasurementDrawer position={position} onClose={() => {}} onSave={() => {}} />
    </QueryClientProvider>,
  );
}

describe('measurement row labels', () => {
  afterEach(() => cleanup());

  it('names every input by its column and row', async () => {
    renderDrawer();
    await waitFor(() => expect(screen.getAllByRole('textbox').length).toBeGreaterThan(0));
    const boxes = screen.getAllByRole('textbox') as HTMLInputElement[];
    const unnamed = boxes.filter((el) => !(el.getAttribute('aria-label') ?? '').trim());
    expect(unnamed).toEqual([]);
    const numeric = boxes.filter((el) => el.getAttribute('inputmode') === 'decimal');
    expect(numeric.length).toBeGreaterThanOrEqual(4);
    const labels = numeric.map((el) => el.getAttribute('aria-label'));
    for (const label of labels) expect(label).toMatch(/ \d+$/);
    expect(new Set(labels).size).toBe(labels.length);
  });
});
