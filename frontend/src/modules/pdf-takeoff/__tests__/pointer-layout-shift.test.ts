// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * A layout shift between a press and its click (a hint, banner or toast
 * mounted by the press pushes the sheet 30 px down) must not move the placed
 * point. Each gesture below replays press -> shift -> click per point, the way
 * the viewer's mousedown and click handlers call the pointer-map helpers.
 */
import { describe, expect, it } from 'vitest';
import {
  clickPagePoint,
  pagePointFromClient,
  type ClientRectLike,
  type PagePoint,
  type PressAnchor,
} from '../data/pointer-map';
import { pixelDistance, polygonAreaPixels, presetScale, toRealArea, toRealDistance } from '../data/scale-helpers';

const SQ_FT = 0.3048 * 0.3048;
const EIGHTH = presetScale(96); // 1/8" = 1'-0"
const ZOOM = 1.5;
const FT_PX = EIGHTH.pixelsPerUnit * 0.3048; // page units per foot

/** Client position of a page point when the overlay sits at `rect`. */
function toClient(p: PagePoint, rect: ClientRectLike) {
  return { clientX: rect.left + p.x * ZOOM, clientY: rect.top + p.y * ZOOM };
}

/** Press at the target, shift the layout by `shiftY`, then click at the same spot. */
function place(target: PagePoint, rect: ClientRectLike, shiftY: number) {
  const down = toClient(target, rect);
  const press: PressAnchor = { ...down, point: pagePointFromClient(down, rect, ZOOM) };
  const moved = { left: rect.left, top: rect.top + shiftY };
  return { point: clickPagePoint(press, down, moved, ZOOM), next: moved };
}

function placeAll(targets: PagePoint[], shiftY: number): PagePoint[] {
  let rect: ClientRectLike = { left: 40, top: 120 };
  return targets.map((t) => {
    const { point, next } = place(t, rect, shiftY);
    rect = next;
    return point;
  });
}

const A = { x: 200, y: 300 };
const room = [A, { x: A.x + 25 * FT_PX, y: A.y }, { x: A.x + 25 * FT_PX, y: A.y + 15 * FT_PX }, { x: A.x, y: A.y + 15 * FT_PX }];

describe('click placement survives a layout shift during the press', () => {
  for (const shift of [0, 30, -30]) {
    it(`area polygon stays 375 sf (shift ${shift}px)`, () => {
      const pts = placeAll(room, shift);
      expect(pts).toEqual(room);
      expect(toRealArea(polygonAreaPixels(pts), EIGHTH) / SQ_FT).toBeCloseTo(375, 6);
    });

    it(`rectangle from two corners stays 375 sf (shift ${shift}px)`, () => {
      const [a, b] = placeAll([room[0]!, room[2]!], shift);
      const corners = [a!, { x: b!.x, y: a!.y }, b!, { x: a!.x, y: b!.y }];
      expect(toRealArea(polygonAreaPixels(corners), EIGHTH) / SQ_FT).toBeCloseTo(375, 6);
    });

    it(`polyline length stays 25 + 15 ft (shift ${shift}px)`, () => {
      const pts = placeAll(room.slice(0, 3), shift);
      const len = pixelDistance(pts[0]!.x, pts[0]!.y, pts[1]!.x, pts[1]!.y) + pixelDistance(pts[1]!.x, pts[1]!.y, pts[2]!.x, pts[2]!.y);
      expect(toRealDistance(len, EIGHTH) / 0.3048).toBeCloseTo(40, 6);
    });

    it(`count markers land on their targets (shift ${shift}px)`, () => {
      expect(placeAll(room, shift)).toEqual(room);
    });

    it(`calibration picks keep the 25 ft span (shift ${shift}px)`, () => {
      const [p, q] = placeAll([room[0]!, room[1]!], shift);
      const ppu = pixelDistance(p!.x, p!.y, q!.x, q!.y) / (25 * 0.3048);
      expect(ppu).toBeCloseTo(EIGHTH.pixelsPerUnit, 6);
    });
  }

  it('without the press anchor the late rect would misplace the point by the shift', () => {
    const rect = { left: 40, top: 120 };
    const down = toClient(A, rect);
    const late = clickPagePoint(null, down, { left: 40, top: 150 }, ZOOM);
    expect(late.y).toBeCloseTo(A.y - 30 / ZOOM, 6);
  });

  it('a click far from its press is a new gesture and reads the rect at click time', () => {
    const rect = { left: 40, top: 120 };
    const press: PressAnchor = { clientX: 0, clientY: 0, point: { x: 1, y: 1 } };
    expect(clickPagePoint(press, toClient(A, rect), rect, ZOOM)).toEqual(A);
  });
});
