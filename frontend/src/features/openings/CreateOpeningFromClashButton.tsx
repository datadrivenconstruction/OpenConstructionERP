// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Clash panel action: turn one clash into an opening request. The server
 * prefills host, penetrating element, size and fire rating; a second click
 * opens the request that already exists for that clash.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { SquareDashed } from 'lucide-react';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { openingsApi } from './api';

export function CreateOpeningFromClashButton({ resultId }: { resultId: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const create = useMutation({
    mutationFn: () => openingsApi.fromClash(resultId),
    onSuccess: (o) => {
      void qc.invalidateQueries({ queryKey: ['openings'] });
      addToast({
        type: 'success',
        title: t('openings.toast.from_clash', { defaultValue: 'Opening request {{number}} is ready', number: o.number }),
      });
      navigate(`/openings/${o.id}`);
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });
  return (
    <button
      type="button"
      data-testid="clash-create-opening"
      disabled={create.isPending}
      onClick={() => create.mutate()}
      className="inline-flex items-center gap-1.5 rounded-md bg-oe-blue/10 px-3 py-1.5 text-xs font-medium text-oe-blue hover:bg-oe-blue/20 disabled:opacity-50"
    >
      <SquareDashed className="h-4 w-4" />
      {t('openings.action.from_clash', { defaultValue: 'Request opening' })}
    </button>
  );
}
