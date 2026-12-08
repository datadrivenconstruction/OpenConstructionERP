// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const navigate = vi.fn();
vi.mock('react-router-dom', async (orig) => ({
  ...(await orig<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
}));

import { LineProvenanceDrawer } from '../LineProvenanceDrawer';
import { describeSelect, isProvenanceComplete, lineProvenance } from '../lineProvenance';

afterEach(() => {
  cleanup();
  navigate.mockReset();
});

const ids = Array.from({ length: 15 }, (_, i) => `2O2Fr$t4X7Zf8NOew3F${String(i).padStart(3, '0')}`);

const meta = {
  model_pricing_flags: [],
  provenance: {
    kind: 'model_pricing',
    module: 'oe_design',
    source: 'design',
    engine: 'oe-model-pricing/1',
    input_hash: 'a1b2c3d4e5f6a7b8c9d0e1f2',
    bim_model_id: 'model-1',
    element_ids: ids,
    element_count: 15,
    quantity: { formula: 'sum(area_m2) x 1 [m2 -> m2]', contributing: 14, missing_count: 1 },
    cost_item_id: 'cost-1',
    cost_row: {
      cost_item_id: 'cost-1',
      code: 'BM-0101',
      unit: '10 m2',
      rate: '964.00',
      currency: 'EUR',
      database: 'OE benchmark fixture',
      version: '2026.1',
      price_date: '2026-01-01',
      unit_conversion: { text: '964.00 EUR / 10 m2 = 96.40 EUR / m2' },
    },
    rule: {
      code: 'ext_walls',
      version: '786cfa370a7f',
      unit: 'm2',
      quantity_key: 'NetSideArea',
      select: { ifc_class: ['IfcWall'], where: [{ field: 'Width', op: 'ge', value: 0.2 }] },
    },
  },
};

describe('lineProvenance', () => {
  it('reads a model pricing record and ignores any other provenance', () => {
    const lp = lineProvenance({ metadata: meta });
    expect(lp?.elementIds).toHaveLength(15);
    expect(lp?.costRow?.conversion).toContain('96.40');
    expect(lp?.rule.quantityKey).toBe('NetSideArea');
    expect(lineProvenance({ metadata: { provenance: { kind: 'model_rule', module: 'oe_design' } } })).toBeNull();
    expect(lineProvenance({ metadata: null })).toBeNull();
    expect(lineProvenance({})).toBeNull();
  });

  it('is complete only with elements, rule version, engine and, when priced, a cost row', () => {
    const lp = lineProvenance({ metadata: meta })!;
    expect(isProvenanceComplete(lp, true)).toBe(true);
    expect(isProvenanceComplete({ ...lp, costRow: null }, true)).toBe(false);
    expect(isProvenanceComplete({ ...lp, costRow: null }, false)).toBe(true);
    expect(isProvenanceComplete({ ...lp, elementIds: [] }, false)).toBe(false);
    expect(isProvenanceComplete({ ...lp, rule: { ...lp.rule, version: '' } }, true)).toBe(false);
  });

  it('describes a selector in one line', () => {
    expect(describeSelect(meta.provenance.rule.select)).toBe('ifc_class: IfcWall · Width ge 0.2');
    expect(describeSelect(null)).toBe('');
  });
});

describe('LineProvenanceDrawer', () => {
  function mount(metadata = meta, priced = true) {
    return render(
      <MemoryRouter>
        <LineProvenanceDrawer
          ordinal="0010"
          description="External walls"
          priced={priced}
          provenance={lineProvenance({ metadata })!}
          onClose={() => {}}
        />
      </MemoryRouter>,
    );
  }

  it('shows the elements, the rate source and the rule', () => {
    mount();
    expect(screen.getByTestId('line-provenance-status').textContent).toMatch(/traced/);
    expect(screen.getByTestId('line-provenance-ids').querySelectorAll('li')).toHaveLength(13); // 12 ids + "+3 more"
    expect(screen.getByText('BM-0101')).toBeTruthy();
    expect(screen.getByText(/OE benchmark fixture · 2026.1/)).toBeTruthy();
    expect(screen.getByText('ext_walls')).toBeTruthy();
    expect(screen.getByText('v786cfa370a7f')).toBeTruthy();
  });

  it('highlights every element of the line in the model viewer', () => {
    mount();
    fireEvent.click(screen.getByTestId('line-provenance-highlight'));
    expect(navigate).toHaveBeenCalledWith('/bim/model-1', { state: { isolate: ids } });
  });

  it('warns when a priced line has no cost row', () => {
    mount({ ...meta, provenance: { ...meta.provenance, cost_row: null as never } });
    expect(screen.getByTestId('line-provenance-status').textContent).toMatch(/missing/);
  });
});
