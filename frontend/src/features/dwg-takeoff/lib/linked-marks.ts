// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { estimateToolsApi } from '@/features/boq/estimateToolsApi';
import type { Position } from '@/features/boq/api';
import { linkedTotal, type LinkedTotal } from '@/features/takeoff/lib/takeoff-linked-drift';

/** The text pin that backs the link of a drawing entity, if there is one. */
export function pinOfEntity<A extends { type: string; metadata?: unknown }>(
  annotations: readonly A[],
  entityId: string,
): A | undefined {
  return annotations.find(
    (a) => a.type === 'text_pin' && (a.metadata as Record<string, unknown> | undefined)?.['dwg_entity_id'] === entityId,
  );
}

/** What PDF measurements and drawing marks other than `pinId` already give the position, in its unit. */
export async function linkedElsewhere(position: Position, pinId?: string): Promise<LinkedTotal> {
  const links = await estimateToolsApi.measurementLinks(position.boq_id);
  return linkedTotal(position, [], links.filter((l) => l.measurement_id !== pinId));
}
