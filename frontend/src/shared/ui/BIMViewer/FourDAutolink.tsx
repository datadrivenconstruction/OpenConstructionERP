// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Container for the 4D empty state: runs preview and apply against the
 * auto-link API, then refreshes the timeline activities so the scene recolours
 * in place (no reload).
 */

import { useCallback, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { applyAutolink, previewAutolink, type AutolinkPlan } from './autolink4d';
import { FourDAutolinkOverlay, type AutolinkPhase } from './FourDAutolinkOverlay';

export interface FourDAutolinkProps {
  projectId: string;
  modelId: string;
}

export function FourDAutolink({ projectId, modelId }: FourDAutolinkProps) {
  const queryClient = useQueryClient();
  const [phase, setPhase] = useState<AutolinkPhase>('idle');
  const [plan, setPlan] = useState<AutolinkPlan | null>(null);

  const start = useCallback(async () => {
    setPhase('previewing');
    try {
      const next = await previewAutolink(projectId, modelId);
      setPlan(next);
      setPhase(next.rows.length > 0 ? 'ready' : 'nothing');
    } catch {
      setPhase('error');
    }
  }, [projectId, modelId]);

  const confirm = useCallback(async () => {
    if (!plan) return;
    setPhase('applying');
    try {
      await applyAutolink(modelId, plan);
      await queryClient.invalidateQueries({ queryKey: ['4d-timeline-activities', projectId] });
    } catch {
      setPhase('error');
    }
  }, [plan, modelId, projectId, queryClient]);

  const cancel = useCallback(() => {
    setPlan(null);
    setPhase('idle');
  }, []);

  return <FourDAutolinkOverlay phase={phase} plan={plan} onStart={start} onConfirm={confirm} onCancel={cancel} />;
}
