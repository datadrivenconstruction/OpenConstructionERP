// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGetWholeList } from './wholeList';

/** Every bill of the project. The type argument is the caller's claim about the rows, as with `apiGet`. */
export function fetchBoqList<T extends { id: string }>(projectId: string): Promise<T[]> {
  return apiGetWholeList<T>(`/v1/boq/boqs/?project_id=${encodeURIComponent(projectId)}`);
}
