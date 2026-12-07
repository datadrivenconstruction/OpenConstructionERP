// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Page linework for seam matching, taken from the shared vector layer
 * (`lib/vector`, owned by the precision lane) when it is present in the build.
 * The glob resolves to nothing where the layer is absent, so there is no hard
 * dependency: the stitcher then reports every seam as unverified rather than
 * guessing.
 */

export interface Seg {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

interface VectorLayer {
  loadVectorSheet: (page: unknown) => Promise<{ data: { coords: Float32Array; count: number } }>;
}

const layers = import.meta.glob('../lib/vector/sheet.ts');

export const vectorLayerAvailable = Object.keys(layers).length > 0;

export async function pageSegments(page: unknown): Promise<Seg[] | null> {
  const load = Object.values(layers)[0];
  if (!load) return null;
  const mod = (await load()) as VectorLayer;
  const { coords, count } = (await mod.loadVectorSheet(page)).data;
  const out: Seg[] = new Array(count);
  for (let i = 0; i < count; i++) out[i] = { x1: coords[4 * i]!, y1: coords[4 * i + 1]!, x2: coords[4 * i + 2]!, y2: coords[4 * i + 3]! };
  return out;
}
