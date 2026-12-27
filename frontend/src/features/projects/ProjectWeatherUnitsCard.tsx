// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Celsius or Fahrenheit for one project, apart from its construction units.
// Saved as metadata.weather_units; stored readings are never converted.

import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { CloudSun } from 'lucide-react';
import { Card, CardHeader } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { projectsApi, type Project } from './api';
import { projectWeatherUnits } from './projectWeatherUnits';

type Choice = 'project' | 'metric' | 'imperial';

export function ProjectWeatherUnitsCard({ project }: { project: Project }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const current: Choice = projectWeatherUnits(project) ?? 'project';

  const saveMut = useMutation({
    mutationFn: (choice: Choice) => projectsApi.update(project.id, { metadata: { weather_units: choice } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['project', project.id] });
      queryClient.invalidateQueries({ queryKey: ['projects'] });
      addToast({
        type: 'success',
        title: t('project.settings.saved', { defaultValue: 'Project settings saved' }),
      });
    },
    onError: (err) => {
      addToast({
        type: 'error',
        title: t('project.settings.save_failed', { defaultValue: 'Failed to save settings' }),
        message: getErrorMessage(err),
      });
    },
  });

  const title = t('project.settings.weather_units.title', { defaultValue: 'Weather units' });
  const options: { value: Choice; label: string }[] = [
    { value: 'project', label: t('project.settings.weather_units.project', { defaultValue: 'Same as the project' }) },
    { value: 'metric', label: t('project.settings.weather_units.metric', { defaultValue: '°C, km/h, mm' }) },
    { value: 'imperial', label: t('project.settings.weather_units.imperial', { defaultValue: '°F, mph, in' }) },
  ];

  return (
    <Card padding="lg" id="weather-units">
      <CardHeader
        title={title}
        subtitle={t('project.settings.weather_units.subtitle', {
          defaultValue: 'Temperature, wind and rain in the forecast, site diary and field reports.',
        })}
      />
      <div className="mt-4 flex flex-wrap items-center gap-2" role="radiogroup" aria-label={title}>
        <CloudSun size={14} className="text-content-tertiary" aria-hidden />
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={current === o.value}
            disabled={saveMut.isPending}
            onClick={() => {
              if (o.value !== current) saveMut.mutate(o.value);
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
    </Card>
  );
}
