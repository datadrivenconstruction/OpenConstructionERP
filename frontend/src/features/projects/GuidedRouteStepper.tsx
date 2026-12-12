// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { Check, Circle, Eye, ArrowRight } from 'lucide-react';
import { Card } from '@/shared/ui';
import { apiGet, getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { projectsApi, type Project } from './api';
import {
  confirmationPatch,
  currentGuidedStep,
  deriveGuidedSteps,
  readConfirmations,
  type GuidedStatus,
} from './guidedRoute';

const STATUS_STYLE: Record<GuidedStatus, string> = {
  todo: 'border-border-light text-content-tertiary',
  review: 'border-oe-blue text-oe-blue bg-oe-blue/5',
  done: 'border-semantic-success bg-semantic-success text-white',
};

export function GuidedRouteStepper({ project }: { project: Pick<Project, 'id' | 'metadata'> }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  // Same key and URL as the sidebar probe, so both share one cached response.
  const { data: presence } = useQuery<Record<string, boolean>>({
    queryKey: ['module-presence', project.id],
    queryFn: () => apiGet<Record<string, boolean>>(`/v1/projects/${encodeURIComponent(project.id)}/module-presence`),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });

  const states = useMemo(
    () => deriveGuidedSteps(presence, readConfirmations(project.metadata)),
    [presence, project.metadata],
  );
  const current = currentGuidedStep(states);
  const doneCount = states.filter((s) => s.status === 'done').length;

  const confirmMut = useMutation({
    mutationFn: (v: { key: string; confirm: boolean }) =>
      projectsApi.update(project.id, { metadata: confirmationPatch(project.metadata, v.key, v.confirm) }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['project', project.id] });
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  return (
    <Card className="p-4" data-testid="guided-route">
      <div className="mb-3 flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-content-primary">
          {t('guided_route.heading', { defaultValue: 'Guided route' })}
        </h2>
        <span className="text-xs text-content-tertiary">
          {t('guided_route.progress', { defaultValue: '{{done}} of {{total}} done', done: doneCount, total: states.length })}
        </span>
      </div>
      <ol className="space-y-2">
        {states.map(({ step, status, confirmedAt }, i) => {
          const isCurrent = current?.step.key === step.key;
          return (
            <li
              key={step.key}
              data-testid={`guided-step-${step.key}`}
              data-status={status}
              aria-current={isCurrent ? 'step' : undefined}
              className={clsx(
                'flex flex-wrap items-center gap-3 rounded-lg border p-2.5',
                isCurrent ? 'border-oe-blue/40 bg-oe-blue/5' : 'border-border-light',
              )}
            >
              <span
                className={clsx('flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs', STATUS_STYLE[status])}
                aria-hidden
              >
                {status === 'done' ? <Check size={13} /> : status === 'review' ? <Eye size={13} /> : <Circle size={8} />}
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-sm font-medium text-content-primary">
                  {i + 1}. {t(step.titleKey, { defaultValue: step.title })}
                </div>
                <div className="text-xs text-content-tertiary">{t(step.descKey, { defaultValue: step.desc })}</div>
              </div>
              <span className="text-xs text-content-tertiary" data-testid={`guided-status-${step.key}`}>
                {status === 'done'
                  ? t('guided_route.status.done', { defaultValue: 'Done' })
                  : status === 'review'
                    ? t('guided_route.status.review', { defaultValue: 'Needs your check' })
                    : t('guided_route.status.todo', { defaultValue: 'Not started' })}
              </span>
              <div className="flex items-center gap-2">
                <Link to={step.to} className="inline-flex items-center gap-1 text-xs font-medium text-oe-blue hover:underline">
                  {t('guided_route.open', { defaultValue: 'Open' })}
                  <ArrowRight size={12} />
                </Link>
                {step.requiresConfirm && (status === 'review' || confirmedAt) && (
                  <button
                    type="button"
                    disabled={confirmMut.isPending}
                    onClick={() => confirmMut.mutate({ key: step.key, confirm: !confirmedAt })}
                    className="rounded-md border border-border-light px-2 py-1 text-xs font-medium text-content-primary hover:bg-surface-secondary disabled:opacity-50"
                  >
                    {confirmedAt
                      ? t('guided_route.reopen', { defaultValue: 'Reopen' })
                      : t('guided_route.confirm', { defaultValue: 'I checked this' })}
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}
