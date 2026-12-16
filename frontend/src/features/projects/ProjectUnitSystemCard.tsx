// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Metric or imperial for one project. Display-only: it is saved as
// metadata.unit_system and never converts or rewrites stored quantities.

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Ruler } from 'lucide-react';
import { Card, CardHeader, ConfirmDialog } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { usePreferencesStore, type MeasurementSystem } from '@/stores/usePreferencesStore';
import { getErrorMessage } from '@/shared/lib/api';
import { projectsApi, type Project } from './api';

export function projectUnitSystem(project: Project | undefined): MeasurementSystem | null {
  const v = project?.metadata?.unit_system;
  return v === 'metric' || v === 'imperial' ? v : null;
}

/**
 * Applies the project's own unit system to the display preference while it is
 * open, unless the user chose a system for themselves in Regional settings.
 */
export function useProjectUnitSystem(project: Project | undefined): void {
  const system = projectUnitSystem(project);
  const userChose = usePreferencesStore((s) => s.measurementSystemChosen);
  useEffect(() => {
    if (!system || userChose) return undefined;
    const store = usePreferencesStore;
    const before = store.getState().measurementSystem;
    if (before !== system) store.getState().setPreference('measurementSystem', system);
    // A late account-preference sync must not undo the project's system.
    const unsub = store.subscribe((state) => {
      if (!state.measurementSystemChosen && state.measurementSystem !== system) {
        state.setPreference('measurementSystem', system);
      }
    });
    return () => {
      unsub();
      // Leaving the project: its system must not leak into the next one.
      const st = store.getState();
      if (!st.measurementSystemChosen && st.measurementSystem === system) {
        st.setPreference('measurementSystem', before);
      }
    };
  }, [system, userChose]);
}

export function ProjectUnitSystemCard({ project }: { project: Project }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const preference = usePreferencesStore((s) => s.measurementSystem);
  const current = projectUnitSystem(project) ?? preference;
  const [pending, setPending] = useState<MeasurementSystem | null>(null);

  const saveMut = useMutation({
    mutationFn: (system: MeasurementSystem) =>
      projectsApi.update(project.id, { metadata: { unit_system: system } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['project', project.id] });
      queryClient.invalidateQueries({ queryKey: ['projects'] });
      setPending(null);
      addToast({
        type: 'success',
        title: t('project.settings.saved', { defaultValue: 'Project settings saved' }),
      });
    },
    onError: (err) => {
      setPending(null);
      addToast({
        type: 'error',
        title: t('project.settings.save_failed', { defaultValue: 'Failed to save settings' }),
        message: getErrorMessage(err),
      });
    },
  });

  const options: { value: MeasurementSystem; label: string }[] = [
    { value: 'metric', label: t('settings.metric', { defaultValue: 'Metric (m, kg)' }) },
    { value: 'imperial', label: t('settings.imperial', { defaultValue: 'Imperial (ft, lb)' }) },
  ];

  return (
    <Card padding="lg" id="unit-system">
      <CardHeader
        title={t('settings.measurement_system', { defaultValue: 'Measurement System' })}
        subtitle={t('project.settings.unit_system.subtitle', {
          defaultValue:
            'Choose whether this project shows lengths, areas and volumes in metric or imperial units.',
        })}
      />
      <div className="mt-4 flex items-center gap-2" role="radiogroup">
        <Ruler size={14} className="text-content-tertiary" aria-hidden />
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={current === o.value}
            disabled={saveMut.isPending}
            onClick={() => {
              if (o.value !== current) setPending(o.value);
            }}
            className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${
              current === o.value
                ? 'border-oe-blue bg-oe-blue/10 text-oe-blue font-medium'
                : 'border-border-light text-content-secondary hover:bg-surface-secondary'
            }`}
          >
            {o.label}
          </button>
        ))}
      </div>
      <ConfirmDialog
        open={pending !== null}
        variant="warning"
        loading={saveMut.isPending}
        title={t('project.settings.unit_system.confirm_title', {
          defaultValue: "Change the project's units?",
        })}
        message={t('project.settings.unit_system.confirm_message', {
          defaultValue:
            'The project will show quantities in {{system}} units. Stored quantities and prices are not changed or converted; only how they are displayed and the default unit for new positions.',
          system: options.find((o) => o.value === pending)?.label ?? '',
        })}
        confirmLabel={t('project.settings.unit_system.confirm_action', { defaultValue: 'Change units' })}
        onCancel={() => {
          if (!saveMut.isPending) setPending(null);
        }}
        onConfirm={() => pending && saveMut.mutate(pending)}
      />
    </Card>
  );
}
