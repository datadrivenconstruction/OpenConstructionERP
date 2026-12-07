// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Lines built from a design revision carry `metadata.provenance` with
 * `source: "design"`, the revision's BIM model and the element keys behind
 * the line. These helpers drive the "from Design" filter and "show in model".
 */

interface DesignProvenance {
  source?: unknown;
  element_ids?: unknown;
  bim_model_id?: unknown;
}

interface WithMeta {
  metadata?: Record<string, unknown> | null;
  cad_model_id?: string | null;
}

function provenanceOf(p: WithMeta): DesignProvenance | null {
  const prov = (p.metadata as { provenance?: unknown } | null | undefined)?.provenance;
  return prov && typeof prov === 'object' ? (prov as DesignProvenance) : null;
}

export function isFromDesign(p: WithMeta): boolean {
  return provenanceOf(p)?.source === 'design';
}

/** Model and element keys to isolate for a design line; null when it has none. */
export function designModelLink(p: WithMeta): { modelId: string; elementIds: string[] } | null {
  const prov = provenanceOf(p);
  if (!prov || prov.source !== 'design') return null;
  const modelId =
    (typeof prov.bim_model_id === 'string' && prov.bim_model_id) ||
    (typeof p.cad_model_id === 'string' && p.cad_model_id) ||
    '';
  const elementIds = Array.isArray(prov.element_ids)
    ? prov.element_ids.filter((x): x is string => typeof x === 'string' && x.length > 0)
    : [];
  if (!modelId || elementIds.length === 0) return null;
  return { modelId, elementIds };
}
