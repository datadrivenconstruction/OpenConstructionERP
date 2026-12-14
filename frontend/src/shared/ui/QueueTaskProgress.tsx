// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Renders a tracked upload from the global queue with the shared progress card. */

import { useTranslation } from 'react-i18next';
import type { QueueTask } from '@/stores/useUploadQueueStore';
import { UploadProgress, type UploadStage } from './UploadProgress';

export function QueueTaskProgress({
  task,
  variant = 'compact',
  onDismiss,
}: {
  task: QueueTask;
  variant?: 'full' | 'compact';
  onDismiss?: () => void;
}) {
  const { t } = useTranslation();
  const stages: UploadStage[] = [
    task.stage === 'parse'
      ? { id: 'parse', label: t('upload_progress.stage_parse', { defaultValue: 'Reading pages and text' }) }
      : task.stage === 'convert'
        ? { id: 'convert', label: t('upload_progress.stage_convert', { defaultValue: 'Converting the file' }) }
        : { id: 'process', label: t('upload_progress.processing', { defaultValue: 'Processing on the server' }) },
  ];
  const note = task.retrying
    ? task.retrying.reason === 'network'
      ? t('upload_progress.retry_network', {
          defaultValue: 'Connection lost, trying again ({{attempt}} of {{max}})',
          attempt: task.retrying.attempt,
          max: task.retrying.max,
        })
      : t('upload_progress.retry_busy', {
          defaultValue: 'The server is busy, trying again ({{attempt}} of {{max}})',
          attempt: task.retrying.attempt,
          max: task.retrying.max,
        })
    : null;
  const phase =
    task.status === 'error' ? 'error' : task.status === 'completed' ? 'done' : (task.phase ?? 'processing');
  return (
    <UploadProgress
      filename={task.filename}
      phase={phase}
      loaded={task.bytesLoaded}
      total={task.bytesTotal}
      speedBps={task.speedBps}
      etaS={task.etaS}
      stages={stages}
      currentStage={task.stage ?? 'process'}
      startedAt={task.processingStartedAt ?? null}
      error={task.error}
      note={note}
      onCancel={task.cancel}
      onRetry={task.retry}
      onDismiss={onDismiss}
      variant={variant}
    />
  );
}
