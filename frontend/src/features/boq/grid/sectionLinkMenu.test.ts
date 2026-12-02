import { describe, expect, it } from 'vitest';
import { sectionModelLinkItem } from './sectionLinkMenu';

describe('sectionModelLinkItem', () => {
  it('offers the first link on a section without elements', () => {
    expect(sectionModelLinkItem({ elementCount: 0, canLink: true })?.key).toBe('boq.section_link_from_model');
  });
  it('offers adding on a section that already has elements', () => {
    expect(sectionModelLinkItem({ elementCount: 3, canLink: true })?.key).toBe('boq.section_add_from_model');
  });
  it('offers nothing when linking is not possible', () => {
    expect(sectionModelLinkItem({ elementCount: 0, canLink: false })).toBeNull();
  });
});
