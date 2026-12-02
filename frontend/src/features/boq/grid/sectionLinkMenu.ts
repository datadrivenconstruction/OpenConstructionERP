/** The section menu's model entry: the first link or more elements. */
export function sectionModelLinkItem(opts: {
  elementCount: number;
  canLink: boolean;
}): { key: string; defaultValue: string } | null {
  if (!opts.canLink) return null;
  return opts.elementCount > 0
    ? { key: 'boq.section_add_from_model', defaultValue: 'Add elements from the 3D model' }
    : { key: 'boq.section_link_from_model', defaultValue: 'Link to elements in the 3D model' };
}
