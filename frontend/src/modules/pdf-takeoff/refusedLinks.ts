// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The server refuses a measurement whose bill link is no longer possible: the
 * position is gone (404) or cannot hold the quantity (422). The shape itself is
 * still work to keep, so autosave stores it without the link.
 */
import { ApiError } from '@/shared/lib/api';
import { takeoffApi, type MeasurementCreate, type MeasurementResponse } from '@/features/takeoff/api';

export const withoutLink = {
  linkedPositionId: undefined,
  linkedPositionOrdinal: undefined,
  linkedBoqId: undefined,
  linkedPositionLabel: undefined,
} as const;

export function isLinkRefusal(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 404 || err.status === 422);
}

export function refusalReason(err: unknown): string {
  return err instanceof Error ? err.message : '';
}

export interface CreatedRows {
  created: MeasurementResponse[];
  /** Frontend ids of the rows stored without their link. */
  dropped: Set<string>;
  /** Why the links were refused, in the server's words; empty when none was. */
  reason: string;
  /** False when some rows are still not on the server. */
  complete: boolean;
}

/** Bulk create; when a link is refused, only the refused links are left out. */
export async function createKeepingShapes(rows: MeasurementCreate[]): Promise<CreatedRows> {
  const dropped = new Set<string>();
  try {
    return { created: await takeoffApi.bulkCreate(rows), dropped, reason: '', complete: true };
  } catch (err) {
    if (!isLinkRefusal(err) || !rows.some((r) => r.linked_boq_position_id)) throw err;
  }
  // The refused batch stored nothing. Whatever succeeds from here on is
  // returned even if a later row fails, so the next pass cannot store it twice.
  const created: MeasurementResponse[] = [];
  let complete = true;
  let reason = '';
  const plain = rows.filter((r) => !r.linked_boq_position_id);
  try {
    if (plain.length > 0) created.push(...(await takeoffApi.bulkCreate(plain)));
  } catch {
    complete = false;
  }
  for (const row of rows) {
    if (!row.linked_boq_position_id) continue;
    try {
      created.push(...(await takeoffApi.bulkCreate([row])));
    } catch (err) {
      if (!isLinkRefusal(err)) {
        complete = false;
        continue;
      }
      try {
        created.push(...(await takeoffApi.bulkCreate([{ ...row, linked_boq_position_id: null }])));
        dropped.add(String(row.metadata?.frontend_id ?? ''));
        reason = reason || refusalReason(err);
      } catch {
        complete = false;
      }
    }
  }
  return { created, dropped, reason, complete };
}
