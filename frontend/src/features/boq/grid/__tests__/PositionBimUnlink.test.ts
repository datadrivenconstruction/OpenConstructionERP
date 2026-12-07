// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it, vi } from 'vitest';
import type { QuantityLink } from '../../api';
import { splitQuantityLinks, unlinkPositionFromModel, type UnlinkDeps } from '../positionBimUnlink';

const qlink = (id: string, element_source?: 'own' | 'inherit') => ({ id, element_source }) as unknown as QuantityLink;

function deps(over: Partial<UnlinkDeps> = {}): UnlinkDeps {
  return {
    listLinks: vi.fn().mockResolvedValue({ items: [{ id: 'l1' }, { id: 'l2' }] }),
    deleteLink: vi.fn().mockResolvedValue(undefined),
    getQuantityLinks: vi.fn().mockResolvedValue([qlink('q1', 'own'), qlink('q2'), qlink('q3', 'inherit')]),
    deleteQuantityLink: vi.fn().mockResolvedValue(undefined),
    getCadElementIds: vi.fn().mockResolvedValue(['stray']),
    clearCadElementIds: vi.fn().mockResolvedValue(undefined),
    ...over,
  };
}

describe('unlinkPositionFromModel', () => {
  it('removes element links, stray ids and own quantity links, and keeps inherited ones', async () => {
    const d = deps();
    const res = await unlinkPositionFromModel('p1', d);
    expect(res).toEqual({ status: 'ok', removedLinks: 2, removedQuantityLinks: 2, keptInherited: 1 });
    expect(d.deleteLink).toHaveBeenCalledTimes(2);
    expect(d.clearCadElementIds).toHaveBeenCalledWith('p1');
    expect(d.deleteQuantityLink).toHaveBeenCalledWith('p1', 'q1');
    expect(d.deleteQuantityLink).toHaveBeenCalledWith('p1', 'q2');
    expect(d.deleteQuantityLink).not.toHaveBeenCalledWith('p1', 'q3');
  });

  it('clears ids kept only on the line even with no link row', async () => {
    const d = deps({ listLinks: vi.fn().mockResolvedValue({ items: [] }) });
    const res = await unlinkPositionFromModel('p1', d);
    expect(res.status).toBe('ok');
    expect(d.deleteLink).not.toHaveBeenCalled();
    expect(d.clearCadElementIds).toHaveBeenCalledTimes(1);
  });

  it('does not write the line when no stray ids are left', async () => {
    const d = deps({ getCadElementIds: vi.fn().mockResolvedValue([]) });
    await unlinkPositionFromModel('p1', d);
    expect(d.clearCadElementIds).not.toHaveBeenCalled();
  });

  it('stops before touching the model links when the server refuses the deletion', async () => {
    const d = deps({ deleteLink: vi.fn().mockRejectedValue({ status: 403 }) });
    expect(await unlinkPositionFromModel('p1', d)).toEqual({ status: 'forbidden' });
    expect(d.clearCadElementIds).not.toHaveBeenCalled();
    expect(d.getQuantityLinks).not.toHaveBeenCalled();
    expect(d.deleteQuantityLink).not.toHaveBeenCalled();
  });

  it('rethrows other errors', async () => {
    const d = deps({ deleteLink: vi.fn().mockRejectedValue({ status: 500 }) });
    await expect(unlinkPositionFromModel('p1', d)).rejects.toEqual({ status: 500 });
    expect(d.deleteQuantityLink).not.toHaveBeenCalled();
  });

  it('splits own from inherited', () => {
    const { own, inherited } = splitQuantityLinks([qlink('a'), qlink('b', 'inherit')]);
    expect(own.map((l) => l.id)).toEqual(['a']);
    expect(inherited.map((l) => l.id)).toEqual(['b']);
  });
});
