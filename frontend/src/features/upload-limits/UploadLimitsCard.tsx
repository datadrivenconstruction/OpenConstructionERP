// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Administrator settings: how large an upload of each kind may be. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Button } from '@/shared/ui';
import { apiGet, apiPut } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';

const MB = 1024 * 1024;

export interface UploadLimit {
  key: string;
  limit_bytes: number;
  default_bytes: number;
  min_bytes: number;
  max_bytes: number;
}

function UploadLimitRow({ limit, label }: { limit: UploadLimit; label: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [draft, setDraft] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (megabytes: number) =>
      apiPut<UploadLimit[]>(`/v1/upload-limits/${limit.key}/`, { limit_bytes: megabytes * MB }),
    onSuccess: (saved) => {
      queryClient.setQueryData(['upload-limits'], saved);
      setDraft(null);
      addToast({ type: 'success', title: t('upload_limits.saved', { defaultValue: 'Upload limit saved' }) });
    },
    onError: (error: Error) => addToast({ type: 'error', title: error.message }),
  });

  const min = Math.ceil(limit.min_bytes / MB);
  const max = Math.floor(limit.max_bytes / MB);
  const value = draft ?? String(Math.floor(limit.limit_bytes / MB));
  const megabytes = Number(value);
  const valid = Number.isInteger(megabytes) && megabytes >= min && megabytes <= max;
  const id = `upload-limit-${limit.key}`;

  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-2">
      <div className="min-w-0">
        <label htmlFor={id} className="text-sm text-content-primary">
          {label}
        </label>
        <p id={`${id}-range`} className="text-xs text-content-tertiary">
          {t('upload_limits.range', {
            defaultValue: 'From {{min}} to {{max}} MB, default {{standard}} MB',
            min,
            max,
            standard: Math.floor(limit.default_bytes / MB),
          })}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <input
          id={id}
          type="number"
          min={min}
          max={max}
          step={1}
          value={value}
          aria-invalid={!valid}
          aria-describedby={`${id}-range`}
          onChange={(e) => setDraft(e.target.value)}
          className="w-28 rounded-md border border-border-light bg-surface-primary px-2 py-1 text-sm text-content-primary aria-[invalid=true]:border-semantic-error"
        />
        <Button
          size="sm"
          aria-label={`${t('common.save', { defaultValue: 'Save' })}: ${label}`}
          disabled={!valid || draft === null || save.isPending}
          onClick={() => save.mutate(megabytes)}
        >
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      </div>
    </li>
  );
}

export function UploadLimitsCard() {
  const { t } = useTranslation();
  const { data } = useQuery({
    queryKey: ['upload-limits'],
    queryFn: () => apiGet<UploadLimit[]>('/v1/upload-limits/'),
  });
  if (!data) return null;

  const labels: Record<string, string> = {
    list: t('upload_limits.list', { defaultValue: 'Lists and messages' }),
    estimate: t('upload_limits.estimate', { defaultValue: 'Estimates and requirements' }),
    schedule: t('upload_limits.schedule', { defaultValue: 'Schedules' }),
    model: t('upload_limits.model', { defaultValue: 'Drawings and models' }),
    document: t('upload_limits.document', { defaultValue: 'Documents and attachments' }),
    map_image: t('upload_limits.map_image', { defaultValue: 'Map images' }),
    photo: t('upload_limits.photo', { defaultValue: 'Photos' }),
    direct: t('upload_limits.direct', { defaultValue: 'Direct storage uploads' }),
  };

  return (
    <div className="mt-3 rounded-lg border border-border-light bg-surface-elevated px-4 py-3">
      <p className="text-sm font-medium text-content-primary">
        {t('upload_limits.title', { defaultValue: 'Upload limits (MB)' })}
      </p>
      <p className="text-xs text-content-tertiary">
        {t('upload_limits.hint', {
          defaultValue:
            'Largest file of each kind, checked one file at a time. For direct storage uploads the limit applies to each request, so a file sent in parts is checked part by part. The project document library and some other uploads keep fixed limits of their own. Raise a limit only if the server has the memory for it.',
        })}
      </p>
      <ul className="mt-2 divide-y divide-border-light">
        {data.map((limit) => (
          <UploadLimitRow key={limit.key} limit={limit} label={labels[limit.key] ?? limit.key} />
        ))}
      </ul>
    </div>
  );
}
