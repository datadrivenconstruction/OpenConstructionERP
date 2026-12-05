/** Up axis of a BIM hub model's GLB. Editor design revisions are Y-up; every other model keeps the hub's Z-up default. */
interface AxisModel {
  model_format?: string | null;
  format?: string | null;
  metadata?: Record<string, unknown> | null;
}

export function bimGlbUpAxis(model: AxisModel | null | undefined): 'y' | 'z' {
  if (!model) return 'z';
  const meta = model.metadata ?? {};
  // A wrapped converter model also carries design_revision_id but keeps its Z-up geometry.
  if (meta['design_imported']) return 'z';
  const fmt = (model.model_format || model.format || '').toLowerCase();
  return fmt === 'ddc' || meta['design_revision_id'] != null ? 'y' : 'z';
}
