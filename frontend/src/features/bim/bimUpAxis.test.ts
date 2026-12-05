import { describe, expect, it } from 'vitest';
import { bimGlbUpAxis } from './bimUpAxis';

describe('bimGlbUpAxis', () => {
  it('editor design revision is Y-up', () => {
    expect(bimGlbUpAxis({ model_format: 'ddc', metadata: { design_revision_id: 'r1' } })).toBe('y');
    expect(bimGlbUpAxis({ metadata: { design_revision_id: 'r1' } })).toBe('y');
    expect(bimGlbUpAxis({ format: 'DDC' })).toBe('y');
  });
  it('wrapped converter model stays Z-up', () => {
    expect(
      bimGlbUpAxis({ model_format: 'rvt', metadata: { design_revision_id: 'r1', design_imported: true } }),
    ).toBe('z');
  });
  it('plain CAD/IFC models stay Z-up', () => {
    expect(bimGlbUpAxis({ model_format: 'ifc', metadata: {} })).toBe('z');
    expect(bimGlbUpAxis({ model_format: 'rvt' })).toBe('z');
    expect(bimGlbUpAxis(null)).toBe('z');
  });
});
