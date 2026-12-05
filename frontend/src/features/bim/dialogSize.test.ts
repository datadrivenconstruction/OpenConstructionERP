import { describe, it, expect, beforeEach } from 'vitest';
import {
  DIALOG_MARGIN,
  DIALOG_MIN_WIDTH,
  DIALOG_SIZE_STORAGE_KEY,
  clampDialogSize,
  isMaximized,
  maximizedDialogSize,
  readDialogSize,
  resizeByDrag,
  resizeByKey,
  writeDialogSize,
} from './dialogSize';

const vp = { width: 1200, height: 800 };

describe('dialogSize', () => {
  beforeEach(() => localStorage.clear());

  it('clamps to the minimum and to the screen', () => {
    expect(clampDialogSize({ width: 10, height: 10 }, vp)).toEqual({ width: DIALOG_MIN_WIDTH, height: 420 });
    expect(clampDialogSize({ width: 5000, height: 5000 }, vp)).toEqual({
      width: 1200 - DIALOG_MARGIN,
      height: 800 - DIALOG_MARGIN,
    });
    expect(clampDialogSize({ width: Number.NaN, height: 600 }, vp).width).toBe(DIALOG_MIN_WIDTH);
  });

  it('the screen wins on a tiny viewport', () => {
    expect(clampDialogSize({ width: 700, height: 700 }, { width: 400, height: 300 })).toEqual({
      width: 400 - DIALOG_MARGIN,
      height: 300 - DIALOG_MARGIN,
    });
  });

  it('maximize fills the screen and is detected', () => {
    const max = maximizedDialogSize(vp);
    expect(isMaximized(max, vp)).toBe(true);
    expect(isMaximized({ width: 700, height: 600 }, vp)).toBe(false);
    expect(isMaximized(null, vp)).toBe(false);
  });

  it('a drag grows the centred dialog on both sides, mirrored in RTL', () => {
    const start = { width: 700, height: 600 };
    expect(resizeByDrag(start, 50, 10, false, vp)).toEqual({ width: 800, height: 620 });
    expect(resizeByDrag(start, -50, 10, true, vp)).toEqual({ width: 800, height: 620 });
    expect(resizeByDrag(start, 50, 0, true, vp).width).toBe(600);
  });

  it('arrow keys resize; other keys do nothing; RTL flips left and right', () => {
    const start = { width: 700, height: 600 };
    expect(resizeByKey('ArrowRight', start, false, vp)?.width).toBe(732);
    expect(resizeByKey('ArrowLeft', start, false, vp)?.width).toBe(668);
    expect(resizeByKey('ArrowLeft', start, true, vp)?.width).toBe(732);
    expect(resizeByKey('ArrowDown', start, false, vp)?.height).toBe(632);
    expect(resizeByKey('a', start, false, vp)).toBeNull();
  });

  it('stores and restores the size, ignoring junk', () => {
    expect(readDialogSize()).toBeNull();
    writeDialogSize({ width: 900, height: 700 });
    expect(readDialogSize()).toEqual({ width: 900, height: 700 });
    localStorage.setItem(DIALOG_SIZE_STORAGE_KEY, '{"width":"x"}');
    expect(readDialogSize()).toBeNull();
    localStorage.setItem(DIALOG_SIZE_STORAGE_KEY, 'not json');
    expect(readDialogSize()).toBeNull();
    writeDialogSize(null);
    expect(localStorage.getItem(DIALOG_SIZE_STORAGE_KEY)).toBeNull();
  });
});
