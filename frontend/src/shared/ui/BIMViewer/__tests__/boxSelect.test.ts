import { describe, it, expect } from 'vitest';
import {
  BOX_OUTLINE_LIMIT,
  boxDragIsAdditive,
  boxDragStarts,
  dragRect,
  isBoxDrag,
  pickInBox,
  rectContains,
  rectsIntersect,
  screenRectOf,
  shouldOutlineSelection,
  type BoxCandidate,
  type Rect,
} from '../boxSelect';

const R = (minX: number, minY: number, maxX: number, maxY: number): Rect => ({ minX, minY, maxX, maxY });
const vp = R(0, 0, 800, 600);

describe('dragRect', () => {
  it('left to right is a window, right to left is a crossing', () => {
    expect(dragRect({ x: 10, y: 10 }, { x: 100, y: 80 })).toEqual({ rect: R(10, 10, 100, 80), mode: 'window' });
    expect(dragRect({ x: 100, y: 80 }, { x: 10, y: 10 })).toEqual({ rect: R(10, 10, 100, 80), mode: 'crossing' });
  });
  it('a short drag is a click', () => {
    expect(isBoxDrag({ x: 0, y: 0 }, { x: 3, y: 3 })).toBe(false);
    expect(isBoxDrag({ x: 0, y: 0 }, { x: 0, y: 9 })).toBe(true);
  });
});

describe('boxDragStarts', () => {
  const base = { button: 0, shiftKey: false, ctrlKey: false, metaKey: false, boxSelectActive: false };
  it('plain drag orbits unless the toggle is on', () => {
    expect(boxDragStarts(base)).toBe(false);
    expect(boxDragStarts({ ...base, boxSelectActive: true })).toBe(true);
  });
  it('shift or ctrl always box-selects and adds', () => {
    expect(boxDragStarts({ ...base, shiftKey: true })).toBe(true);
    expect(boxDragStarts({ ...base, ctrlKey: true })).toBe(true);
    expect(boxDragIsAdditive({ shiftKey: true, ctrlKey: false, metaKey: false })).toBe(true);
    expect(boxDragIsAdditive({ shiftKey: false, ctrlKey: false, metaKey: false })).toBe(false);
  });
  it('only the left button', () => {
    expect(boxDragStarts({ ...base, button: 2, shiftKey: true })).toBe(false);
  });
});

describe('rect tests', () => {
  it('contains and intersects', () => {
    expect(rectContains(R(0, 0, 100, 100), R(10, 10, 90, 90))).toBe(true);
    expect(rectContains(R(0, 0, 100, 100), R(10, 10, 110, 90))).toBe(false);
    expect(rectsIntersect(R(0, 0, 100, 100), R(90, 90, 200, 200))).toBe(true);
    expect(rectsIntersect(R(0, 0, 100, 100), R(101, 0, 200, 50))).toBe(false);
  });
});

describe('screenRectOf', () => {
  const c = (x: number, y: number, inFront = true) => ({ x, y, inFront });
  it('bounds the corners', () => {
    expect(screenRectOf([c(10, 20), c(50, 5), c(30, 40)], vp)).toEqual({ rect: R(10, 5, 50, 40), partial: false });
  });
  it('is null when everything is behind the camera, partial when some is', () => {
    expect(screenRectOf([c(1, 1, false), c(2, 2, false)], vp)).toBeNull();
    expect(screenRectOf([c(1, 1), c(2, 2, false)], vp)).toEqual({ rect: vp, partial: true });
  });
});

describe('pickInBox', () => {
  const cands: BoxCandidate[] = [
    { id: 'inside', screen: { rect: R(20, 20, 40, 40), partial: false } },
    { id: 'straddle', screen: { rect: R(80, 20, 140, 40), partial: false } },
    { id: 'outside', screen: { rect: R(300, 300, 320, 320), partial: false } },
    { id: 'partial', screen: { rect: vp, partial: true } },
    { id: 'none', screen: null },
  ];
  const box = R(0, 0, 100, 100);
  it('window takes only fully enclosed elements', () => {
    expect(pickInBox(cands, box, 'window')).toEqual(['inside']);
  });
  it('crossing takes everything touched', () => {
    expect(pickInBox(cands, box, 'crossing')).toEqual(['inside', 'straddle', 'partial']);
  });
  it('skips the per-element outline for big selections', () => {
    expect(shouldOutlineSelection(BOX_OUTLINE_LIMIT)).toBe(true);
    expect(shouldOutlineSelection(BOX_OUTLINE_LIMIT + 1)).toBe(false);
  });
});
