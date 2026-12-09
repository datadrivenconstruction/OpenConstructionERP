// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet } from '@/shared/lib/api';
import type { PlanActualData } from './colors';

export const fetchPlanActual = (scheduleId: string, asOfDate: string, modelVersionId?: string) => {
  const qs = new URLSearchParams({ as_of_date: asOfDate });
  if (modelVersionId) qs.set('model_version_id', modelVersionId);
  return apiGet<PlanActualData>(`/v2/schedules/${scheduleId}/plan-actual?${qs.toString()}`);
};
