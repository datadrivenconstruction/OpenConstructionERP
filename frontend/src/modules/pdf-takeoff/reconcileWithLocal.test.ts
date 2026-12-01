// A reload merges the server's measurements with this browser's local copy.
// The local copy used to win for every synced row, so a stale copy overwrote a
// colleague's newer edit. It now wins only for a real unsynced local edit made
// on top of the server version it was based on.
import { describe, it, expect } from 'vitest';
import { reconcileWithLocal, syncSignature } from './useMeasurementPersistence';

type Row = Parameters<typeof syncSignature>[0];

const row = (label: string): Row =>
  ({
    id: 'm1', serverId: 'srv-1', type: 'distance',
    points: [{ x: 0, y: 0 }, { x: 10, y: 0 }], value: 10, unit: 'm',
    label, annotation: '', page: 1, group: label,
  }) as Row;

describe('reconcileWithLocal', () => {
  const synced = row('as synced');
  const sigs = { 'srv-1': syncSignature(synced) };

  it('takes the server row when the local copy is only stale', () => {
    const colleague = row('changed by a colleague');
    const merged = reconcileWithLocal([colleague], [synced], sigs)[0]!;
    expect(merged.group).toBe('changed by a colleague');
  });

  it('keeps a local edit the server has not seen yet', () => {
    const merged = reconcileWithLocal([synced], [row('edited here')], sigs)[0]!;
    expect(merged.group).toBe('edited here');
    expect(merged.serverId).toBe('srv-1');
  });

  it('takes the server row when both sides changed', () => {
    const merged = reconcileWithLocal([row('changed by a colleague')], [row('edited here')], sigs)[0]!;
    expect(merged.group).toBe('changed by a colleague');
  });

  it('takes the server row when the copy has no baseline for it', () => {
    const merged = reconcileWithLocal([row('server')], [row('local')], {})[0]!;
    expect(merged.group).toBe('server');
  });

  it('keeps the old rule for a copy written before baselines existed', () => {
    const merged = reconcileWithLocal([row('server')], [row('local')], undefined)[0]!;
    expect(merged.group).toBe('local');
  });
});
