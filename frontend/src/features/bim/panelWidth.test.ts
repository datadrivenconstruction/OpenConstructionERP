import { describe, it, expect, beforeEach } from 'vitest';
import {
  PANEL_DEFAULT_WIDTH,
  PANEL_STORAGE_KEY,
  clampPanelWidth,
  panelWidthAfterDrag,
  readPanelWidth,
  writePanelWidth,
} from './panelWidth';

describe('panelWidth', () => {
  beforeEach(() => localStorage.clear());

  it('defaults to 400 and clamps to 288..800', () => {
    expect(clampPanelWidth(undefined)).toBe(PANEL_DEFAULT_WIDTH);
    expect(clampPanelWidth(100)).toBe(288);
    expect(clampPanelWidth(5000)).toBe(800);
    expect(clampPanelWidth(500, 450)).toBe(450);
    expect(clampPanelWidth(500, 100)).toBe(288);
  });

  it('dragging the inner edge outwards widens the panel, mirrored in RTL', () => {
    expect(panelWidthAfterDrag(400, -100, false)).toBe(500);
    expect(panelWidthAfterDrag(400, 100, false)).toBe(300);
    expect(panelWidthAfterDrag(400, 100, true)).toBe(500);
  });

  it('persists, and falls back when storage is junk or throws', () => {
    expect(readPanelWidth()).toBe(400);
    writePanelWidth(520);
    expect(readPanelWidth()).toBe(520);
    localStorage.setItem(PANEL_STORAGE_KEY, 'abc');
    expect(readPanelWidth()).toBe(400);
    const orig = Storage.prototype.getItem;
    Storage.prototype.getItem = () => {
      throw new Error('blocked');
    };
    try {
      expect(readPanelWidth()).toBe(400);
    } finally {
      Storage.prototype.getItem = orig;
    }
  });
});
