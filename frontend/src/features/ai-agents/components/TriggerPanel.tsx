// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Trigger panel for the custom-agent builder (Item 29).
//
// Lets a user subscribe an agent to platform events so it runs automatically
// when one fires (e.g. when an RFI is created). An event-fired run is a normal
// run and never auto-applies its output. Only triggers wired to a live platform
// event are listed; anything else is left out rather than shown disabled.
import { useTranslation } from 'react-i18next';
import { Zap } from 'lucide-react';

import type { EventTriggerDescriptor } from '../api';

/** Hourly cap on event-fired runs per agent (mirrors the backend dispatcher). */
const MAX_TRIGGERED_RUNS_PER_HOUR = 12;

interface TriggerPanelProps {
  /** The full event-trigger catalogue (with availability) from the API. */
  triggers: EventTriggerDescriptor[];
  /** Currently-subscribed trigger slugs. */
  selected: string[];
  loading?: boolean;
  onChange: (next: string[]) => void;
}

export function TriggerPanel({
  triggers,
  selected,
  loading = false,
  onChange,
}: TriggerPanelProps): JSX.Element {
  const { t } = useTranslation();
  const live = triggers.filter((trig) => trig.available);

  if (loading) {
    return (
      <p className="text-xs text-content-tertiary">
        {t('agents.triggers.loading', { defaultValue: 'Loading events…' })}
      </p>
    );
  }

  if (live.length === 0) {
    return (
      <p className="text-xs text-content-tertiary">
        {t('agents.triggers.none', { defaultValue: 'No event triggers are available yet.' })}
      </p>
    );
  }

  const toggle = (name: string) => {
    if (selected.includes(name)) onChange(selected.filter((s) => s !== name));
    else onChange([...selected, name]);
  };

  return (
    <div className="space-y-2">
      <p className="text-xs text-content-secondary">
        {t('agents.triggers.intro', {
          defaultValue: 'Run this agent automatically when something happens in the platform.',
        })}
      </p>
      <ul className="space-y-1.5">
        {live.map((trig) => {
          const checked = selected.includes(trig.name);
          return (
            <li key={trig.name}>
              <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-border-light bg-surface-secondary/40 p-3 transition-colors hover:border-oe-blue/40">
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggle(trig.name)}
                  className="mt-0.5 h-4 w-4 rounded border-border text-oe-blue focus:ring-oe-blue/30"
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 text-sm font-medium text-content-primary">
                    <Zap className="h-3.5 w-3.5 text-oe-blue" aria-hidden="true" />
                    {t(`agents.triggers.${trig.name}.label`, { defaultValue: trig.label })}
                  </span>
                  <span className="mt-0.5 block text-xs text-content-tertiary">
                    {t(`agents.triggers.${trig.name}.description`, { defaultValue: trig.description })}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      <div className="rounded-md bg-semantic-info-bg/60 px-2.5 py-1.5 text-2xs text-content-secondary">
        {t('agents.triggers.review_note', {
          defaultValue:
            'Event-triggered runs are saved like any run for you to review - nothing is applied automatically.',
        })}{' '}
        {t('agents.triggers.limits_note', {
          defaultValue:
            'Events that arrive close together are grouped into one run, and each agent runs at most {{max}} times an hour from events.',
          max: MAX_TRIGGERED_RUNS_PER_HOUR,
        })}
      </div>
    </div>
  );
}

export default TriggerPanel;
