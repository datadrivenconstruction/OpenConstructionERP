// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// One compact bar naming the next recommended setup step, with a way to leave
// it. Dismissing hides that step only; the strip returns for the one after it.
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, X } from 'lucide-react';
import {
  dismissNextStep,
  isNextStepDismissed,
  nextSetupStep,
  type NextStepOptions,
  type SetupProgress,
} from './nextStep';

export interface NextStepStripProps extends NextStepOptions {
  progress: SetupProgress;
}

export function NextStepStrip({ progress, boqId, scope }: NextStepStripProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [dismissed, setDismissed] = useState<string | null>(null);
  const step = nextSetupStep(progress, { boqId, scope });
  if (!step || dismissed === step.id || isNextStepDismissed(step.id)) return null;

  return (
    <div
      role="status"
      data-testid="next-step-strip"
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-border-light bg-oe-blue-subtle px-3 py-2"
    >
      <span className="shrink-0 text-xs font-medium uppercase tracking-wide text-oe-blue">
        {t('onboarding.next_step_label', { defaultValue: 'Next step' })}
      </span>
      <span className="min-w-0 flex-1 basis-40 truncate text-sm font-medium text-content-primary">
        {t(step.titleKey, { defaultValue: step.titleDefault })}
      </span>
      <button
        type="button"
        onClick={() => navigate(step.to)}
        className="inline-flex shrink-0 items-center gap-1 rounded-md bg-oe-blue px-2.5 py-1 text-xs font-medium text-white hover:opacity-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue"
      >
        {t(step.buttonKey, { defaultValue: step.buttonDefault })}
        <ArrowRight size={12} aria-hidden className="rtl:rotate-180" />
      </button>
      <button
        type="button"
        aria-label={t('onboarding.next_step_dismiss', { defaultValue: 'Dismiss' })}
        title={t('onboarding.next_step_dismiss', { defaultValue: 'Dismiss' })}
        onClick={() => {
          dismissNextStep(step.id);
          setDismissed(step.id);
        }}
        className="shrink-0 rounded p-1 text-content-tertiary hover:bg-surface-secondary hover:text-content-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue"
      >
        <X size={14} aria-hidden />
      </button>
    </div>
  );
}
