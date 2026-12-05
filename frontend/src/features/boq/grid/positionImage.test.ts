import { describe, it, expect } from 'vitest';
import { getColumnDefs, type BOQColumnContext } from './columnDefs';
import { applyColumnPrefs, BOQ_HIDDEN_BY_DEFAULT, BOQ_PICKER_COLUMNS, isMovableColumn } from './columnPrefs';
import {
  exceedsImageSide,
  imageUrl,
  POSITION_IMAGE_MAX_BYTES,
  validatePositionImage,
} from '../positionImageApi';
import { exportImagePref, imageExportParams } from '../ExportImageOptions';

const ctx = {
  currencySymbol: '€',
  currencyCode: 'EUR',
  locale: 'en',
  fmt: new Intl.NumberFormat('en'),
  t: (_k: string, o?: Record<string, string>) => o?.defaultValue ?? _k,
} as BOQColumnContext;

describe('thumbnail column', () => {
  const col = () => getColumnDefs(ctx).find((c) => c.colId === 'thumbnail');

  it('exists, is hidden by default and not editable', () => {
    expect(col()).toBeDefined();
    expect(col()!.hide).toBe(true);
    expect(col()!.editable).toBe(false);
  });

  it('is offered by the column picker and hidden until chosen', () => {
    expect(BOQ_PICKER_COLUMNS.some((c) => c.id === 'thumbnail')).toBe(true);
    expect(BOQ_HIDDEN_BY_DEFAULT.has('thumbnail')).toBe(true);
    expect(isMovableColumn('thumbnail')).toBe(true);
  });

  it('shows when the person turns it on', () => {
    const out = applyColumnPrefs(getColumnDefs(ctx), { visible: { thumbnail: true }, order: [] });
    expect(out.find((c) => c.colId === 'thumbnail')!.hide).toBe(false);
  });
});

describe('image validation', () => {
  it('accepts JPEG, PNG and WebP within 5 MB', () => {
    for (const type of ['image/jpeg', 'image/png', 'image/webp']) {
      expect(validatePositionImage({ type, size: 1000 })).toBeNull();
    }
    expect(validatePositionImage({ type: 'image/png', size: POSITION_IMAGE_MAX_BYTES })).toBeNull();
  });

  it('refuses other types and oversize files', () => {
    expect(validatePositionImage({ type: 'image/gif', size: 10 })).toBe('type');
    expect(validatePositionImage({ type: 'application/pdf', size: 10 })).toBe('type');
    expect(validatePositionImage({ type: 'image/png', size: POSITION_IMAGE_MAX_BYTES + 1 })).toBe('size');
  });

  it('limits each side to 8000 px', () => {
    expect(exceedsImageSide(8000, 8000)).toBe(false);
    expect(exceedsImageSide(8001, 100)).toBe(true);
    expect(exceedsImageSide(100, 8001)).toBe(true);
  });

  it('keys image urls by document id', () => {
    expect(imageUrl('abc', 'thumbnail')).toBe('/api/v1/boq/images/abc/?size=thumbnail');
    expect(imageUrl('abc', 'original')).toBe('/api/v1/boq/images/abc/?size=original');
  });
});

describe('export image params', () => {
  const on = { includeImages: true, includeImageReference: false, useGroupImage: true };
  it('sends include_images for PDF, Excel and GAEB, the group option for PDF and Excel', () => {
    for (const f of ['pdf', 'excel']) expect(imageExportParams(f, on)).toEqual({ include_images: 'true', use_group_image: 'true' });
    for (const f of ['gaeb', 'gaeb_x84']) expect(imageExportParams(f, on)).toEqual({ include_images: 'true' });
    expect(imageExportParams('pdf', { ...on, includeImages: false, useGroupImage: false })).toEqual({
      include_images: 'false',
      use_group_image: 'false',
    });
    expect(imageExportParams('bc3', on)).toEqual({});
  });

  it('sends the CSV reference only when asked', () => {
    expect(imageExportParams('csv', on)).toEqual({});
    expect(imageExportParams('csv', { ...on, includeImageReference: true })).toEqual({
      include_image_reference: 'true',
      use_group_image: 'true',
    });
  });

  it('defaults to images on, reference off, group image on', () => {
    expect(exportImagePref.read()).toEqual(on);
  });
});
