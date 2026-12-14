// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { scheduleApi } from '../api';
import { fetchPlanActual } from './api';
import { colorsFor, isoDay, type PlanActualActivity, type PlanActualMode } from './colors';

/** Scrubbing at 16x moves the date every frame; wait for it to settle before asking the server. */
const SETTLE_MS = 250;

export function usePlanActual(opts: {
  projectId: string | undefined;
  modelId?: string;
  /** The 4D timeline is showing; the data is fetched then, so the critical toggle knows if a CPM exists. */
  active: boolean;
  mode: PlanActualMode;
  critical: boolean;
  /** Scrubber position; null until the 4D timeline has reported one. */
  timeMs: number | null;
}) {
  const { projectId, modelId, active, mode, critical, timeMs } = opts;
  const enabled = !!projectId && timeMs != null && active;
  const day = timeMs != null ? isoDay(timeMs) : '';
  const [settled, setSettled] = useState(day);
  useEffect(() => {
    const h = window.setTimeout(() => setSettled(day), SETTLE_MS);
    return () => window.clearTimeout(h);
  }, [day]);

  const query = useQuery({
    queryKey: ['plan-actual', projectId, modelId ?? null, settled],
    enabled,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
    queryFn: async () => {
      const schedules = await scheduleApi.listSchedules(projectId as string, { limit: 50 });
      return Promise.all(schedules.items.map((s) => fetchPlanActual(s.id, settled, modelId)));
    },
  });

  const activities = useMemo<PlanActualActivity[]>(() => (query.data ?? []).flatMap((d) => d.activities), [query.data]);
  const colors = useMemo(() => colorsFor(activities, mode, critical), [activities, mode, critical]);
  return {
    activities,
    colors: enabled && (mode !== 'off' || critical) ? colors : null,
    // False until some schedule has had its critical path calculated.
    hasCpm: (query.data ?? []).some((d) => d.has_cpm),
    isLoading: enabled && query.isLoading,
    isError: enabled && query.isError,
  };
}
