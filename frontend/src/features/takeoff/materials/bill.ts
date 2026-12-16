// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Send a computed order into a bill as an assembly position that keeps its formulas. */

import { assembliesApi, type ResourceType } from '@/features/assemblies/api';
import type { AssemblyPayload } from './materialsApi';

export interface BillResult {
  assemblyId: string;
  positionId: string;
}

/**
 * Creates the assembly (parameters first, then one component per material, each
 * carrying the formula the order was computed with) and applies it to the bill.
 * The position is a single set; the component quantities stay recomputable from
 * the assembly's parameters, and prices come from linking each component later.
 */
export async function addOrderToBill(payload: AssemblyPayload, boqId: string, projectId: string | undefined, measured?: number): Promise<BillResult> {
  const created = await assembliesApi.create({
    code: payload.code,
    name: payload.name,
    unit: 'set',
    category: payload.category,
    project_id: projectId,
    metadata: payload.metadata,
    parameters: payload.parameters.map((p) => ({ ...p, value: Number(p.value) })) as never,
  });
  for (const c of payload.components) {
    await assembliesApi.addComponent(created.id, {
      description: c.description,
      unit: c.unit,
      quantity: c.quantity,
      factor: c.factor,
      unit_cost: Number(c.unit_cost),
      resource_type: c.resource_type as ResourceType,
      quantity_formula: c.quantity_formula,
      metadata: c.metadata as never,
    });
  }
  const values: Record<string, number> | undefined = measured != null ? { base: measured } : undefined;
  const res = (await assembliesApi.applyToBoq(created.id, boqId, 1, values)) as { position_id: string };
  return { assemblyId: created.id, positionId: res.position_id };
}
