// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import type { Definition } from '../api';
import { CATALOG } from './fixtures';
import { checkDefinition, describeCondition, describeCron, renderTemplate, retargetDefinition, runHeadline } from '../lib';

const RULE: Definition = {
  trigger: { type: 'schedule', cron: '0 8 * * *' },
  source: 'rfis',
  match: 'all',
  conditions: [{ field: 'is_open', op: 'is_true' }, { field: 'days_overdue', op: 'gt', value: 0 }],
  actions: [{ tool: 'propose_create_task', args: { title: 'Chase {{rfi_number}}' } }],
};

describe('agent rule helpers', () => {
  it('describes schedules and conditions in words', () => {
    expect(describeCron('0 8 * * *')).toBe('Every day at 08:00');
    expect(describeCron('30 7 * * 1-5')).toBe('Weekdays at 07:30');
    expect(describeCron('0 7 * * 1')).toBe('Every Monday at 07:00');
    expect(describeCron('*/5 * * * *')).toBe('*/5 * * * *');
    expect(describeCondition(RULE.conditions[1]!, CATALOG.sources[0])).toBe('Days overdue is more than 0');
    expect(describeCondition(RULE.conditions[0]!, CATALOG.sources[0])).toBe('Is open is yes');
  });

  it('accepts a valid rule and points at each problem of a broken one', () => {
    expect(checkDefinition(RULE, CATALOG)).toEqual([]);
    const broken: Definition = {
      ...RULE,
      trigger: { type: 'event', event: 'boq.position.updated' },
      conditions: [{ field: 'days_overdue', op: 'gt', value: 'soon' }, { field: 'nope', op: 'gt', value: 1 }],
      actions: [
        { tool: 'propose_create_task', args: { title: '', description: 'rate {{unit_rate}}' } },
        { tool: 'propose_update_boq_position', args: { position_id: '{{id}}' } },
      ],
    };
    expect(checkDefinition(broken, CATALOG).map((p) => p.path)).toEqual([
      'trigger.event',
      'conditions.0.value',
      'conditions.1.field',
      'actions.0.args.title',
      'actions.0.args.description',
      'actions.1.tool',
    ]);
  });

  it('retargeting drops what the new source cannot use', () => {
    const moved = retargetDefinition({ ...RULE, trigger: { type: 'event', event: 'rfi.updated' } }, CATALOG, 'boq_lines');
    expect(moved.source).toBe('boq_lines');
    expect(moved.trigger).toEqual({ type: 'manual' });
    expect(moved.conditions).toEqual([]);
    expect(moved.actions).toHaveLength(1);
  });

  it('renders previews and headlines', () => {
    expect(renderTemplate('Chase {{rfi_number}} ({{days_overdue}} d)', { rfi_number: 'RFI-7', days_overdue: 3 })).toBe('Chase RFI-7 (3 d)');
    expect(renderTemplate('x {{missing}}', {})).toBe('x {{missing}}');
    expect(runHeadline({ mode: 'dry_run', status: 'ok', matched: 4, proposed: 3, skipped: 1 })).toBe('4 matched, 3 would propose, 1 already proposed');
    expect(runHeadline({ mode: 'live', status: 'refused', matched: 0, proposed: 0, skipped: 0 })).toBe('Refused');
  });
});
