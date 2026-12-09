// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// After a schedule import: preview of linking the new activities to the
// project's newest BIM model (count and sample matches) with Apply / Dismiss.

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link2 } from 'lucide-react';

import { Button } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { relinkApi, type AutolinkOffer } from './relinkApi';

const SAMPLE_LIMIT = 5;

interface AutolinkOfferCardProps {
  scheduleId: string;
  offer: AutolinkOffer | null | undefined;
}

export function AutolinkOfferCard({ scheduleId, offer }: AutolinkOfferCardProps) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const [gone, setGone] = useState(false);

  const show = Boolean(offer && offer.will_link > 0) && !gone;
  const preview = useQuery({
    queryKey: ['autolink-offer', scheduleId, offer?.model_version_id],
    queryFn: () => relinkApi.previewAutolink(scheduleId, offer!.model_version_id),
    enabled: show,
    retry: false,
  });
  const apply = useMutation({
    mutationFn: () => relinkApi.applyAutolink(scheduleId, offer!.model_version_id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });
      queryClient.invalidateQueries({ queryKey: ['schedule', scheduleId] });
      addToast({
        type: 'success',
        title: t('schedule.autolink_offer.applied', { defaultValue: 'Activities linked to the model' }),
      });
      setGone(true);
    },
    onError: (err) =>
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(err) }),
  });

  if (!offer || !show) return null;
  const samples = (preview.data?.activities ?? []).filter((a) => a.status === 'matched').slice(0, SAMPLE_LIMIT);

  return (
    <div data-testid="autolink-offer" className="space-y-2 rounded-xl border border-border-light bg-surface-secondary/40 p-3">
      <div className="flex items-center gap-2 text-sm font-medium text-content-primary">
        <Link2 size={14} className="text-oe-blue" />
        {t('schedule.autolink_offer.title', {
          defaultValue: '{{matched}} of {{total}} activities can be linked to {{elements}} model elements',
          matched: offer.will_link,
          total: offer.activities,
          elements: offer.elements,
        })}
      </div>
      {samples.length > 0 && (
        <ul className="space-y-0.5 text-xs text-content-secondary" data-testid="autolink-offer-samples">
          {samples.map((a) => (
            <li key={a.activity_id}>
              {a.activity_name}
              {' - '}
              {t('schedule.autolink_offer.sample_elements', {
                defaultValue: '{{n}} elements',
                n: a.matched_count,
              })}
            </li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <Button variant="primary" size="sm" loading={apply.isPending} onClick={() => apply.mutate()}>
          {t('schedule.autolink_offer.apply', { defaultValue: 'Apply' })}
        </Button>
        <Button variant="secondary" size="sm" disabled={apply.isPending} onClick={() => setGone(true)}>
          {t('common.dismiss', { defaultValue: 'Dismiss' })}
        </Button>
      </div>
    </div>
  );
}
