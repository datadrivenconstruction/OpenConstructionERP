// A colleague's live change must not overwrite a measurement edited here and not yet saved.
import { describe, it, expect } from 'vitest';
import { mergeRemoteMeasurements, syncSignature } from './useMeasurementPersistence';

type Row = Parameters<typeof syncSignature>[0];

const row = (serverId: string | undefined, group: string, id = serverId ?? 'local'): Row =>
  ({
    id, serverId, type: 'distance',
    points: [{ x: 0, y: 0 }, { x: 10, y: 0 }], value: 10, unit: 'm',
    label: group, annotation: '', page: 1, group,
  }) as Row;

const none = new Set<string>();

describe('mergeRemoteMeasurements', () => {
  const base = row('a', 'as synced');
  const baseline = new Map([['a', syncSignature(base)]]);

  it('takes the colleague change for a clean row', () => {
    const out = mergeRemoteMeasurements([base], [row('a', 'by colleague')], baseline, none, none);
    expect(out[0]!.group).toBe('by colleague');
  });

  it('keeps a local unsaved edit', () => {
    const out = mergeRemoteMeasurements([row('a', 'typing')], [row('a', 'by colleague')], baseline, none, none);
    expect(out[0]!.group).toBe('typing');
  });

  it('keeps a row whose PATCH is in flight', () => {
    const out = mergeRemoteMeasurements([base], [row('a', 'by colleague')], baseline, new Set(['a']), none);
    expect(out[0]!.group).toBe('as synced');
  });

  it('adds a row only the server has and drops a clean one it deleted', () => {
    const out = mergeRemoteMeasurements([base], [row('b', 'new')], baseline, none, none);
    expect(out.map((m) => m.serverId)).toEqual(['b']);
  });

  it('keeps unsynced local creates and honours pending deletes', () => {
    const draft = row(undefined, 'draft', 'tmp');
    const out = mergeRemoteMeasurements([draft], [row('z', 'deleted here')], baseline, none, new Set(['z']));
    expect(out).toEqual([draft]);
  });

  it('keeps the local id of an adopted row so selection survives', () => {
    const out = mergeRemoteMeasurements([row('a', 'as synced', 'local-1')], [row('a', 'x', 'a')], baseline, none, none);
    expect(out[0]!.id).toBe('local-1');
  });
});
