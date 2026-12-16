import { describe, it, expect } from 'vitest';
import { buildBoqPositionDraft, type FullCostItem } from './addToBoqHelpers';
import { resourceTypeOf, withResourceType } from './resourceTypes';

const LABELS = { labor: 'Labor', material: 'Material', equipment: 'Equipment' };

function item(over: Partial<FullCostItem> = {}): FullCostItem {
  return {
    id: 'i1',
    code: 'CUSTOM-1',
    description: 'Operator, 40 t crane',
    unit: 'h',
    rate: 120,
    currency: 'USD',
    region: 'CUSTOM',
    classification: {},
    components: [],
    metadata_: {},
    source: 'custom',
    ...over,
  };
}

describe('resource type of a cost item', () => {
  it('reads classification.resource_type and ignores unknown values', () => {
    expect(resourceTypeOf({ classification: { resource_type: 'labor' } })).toBe('labor');
    expect(resourceTypeOf({ resource_type: 'equipment' })).toBe('equipment');
    expect(resourceTypeOf({ classification: { resource_type: 'gizmo' } })).toBe('');
    expect(resourceTypeOf({ classification: {} })).toBe('');
  });

  it('merges and clears the type without touching other classification keys', () => {
    expect(withResourceType({ collection: 'Steel' }, 'material')).toEqual({
      collection: 'Steel',
      resource_type: 'material',
    });
    expect(withResourceType({ collection: 'Steel', resource_type: 'labor' }, '')).toEqual({ collection: 'Steel' });
  });
});

describe('adding a typed cost item to the bid schedule', () => {
  it('a single-line labor item becomes one labor resource at the item rate', () => {
    const { metadata, unitRate } = buildBoqPositionDraft(
      item({ classification: { resource_type: 'labor' } }),
      'USD',
      LABELS,
    );
    const resources = metadata.resources as Array<Record<string, unknown>>;
    expect(resources).toHaveLength(1);
    expect(resources[0]).toMatchObject({ type: 'labor', quantity: 1, unit_rate: 120, total: 120 });
    expect(unitRate).toBe(120);
    expect(metadata.cost_breakdown).toEqual({ labor: 120 });
    expect(metadata.resource_type).toBe('labor');
  });

  it('an untyped single-line item keeps today\'s behaviour: no resources', () => {
    const { metadata, unitRate } = buildBoqPositionDraft(item(), 'USD', LABELS);
    expect(metadata.resources).toBeUndefined();
    expect(unitRate).toBe(120);
  });

  it('components without their own type inherit the item type', () => {
    const { metadata } = buildBoqPositionDraft(
      item({
        classification: { resource_type: 'equipment' },
        components: [{ name: 'Crane', unit: 'h', quantity: 2, unit_rate: 60 }],
      }),
      'USD',
      LABELS,
    );
    const resources = metadata.resources as Array<Record<string, unknown>>;
    expect(resources[0]!.type).toBe('equipment');
  });
});
