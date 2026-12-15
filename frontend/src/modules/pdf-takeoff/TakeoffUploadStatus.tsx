import { useUploadQueueStore } from '@/stores/useUploadQueueStore';
import { QueueTaskProgress } from '@/shared/ui/QueueTaskProgress';

/** The tracked upload of the PDF being opened, shown over the loading skeleton. */
export function TakeoffUploadStatus() {
  const task = useUploadQueueStore((s) =>
    s.tasks.find((x) => x.fingerprint && (x.status === 'processing' || x.status === 'error')),
  );
  if (!task) return null;
  return (
    <div
      className="absolute inset-0 z-10 flex items-center justify-center p-6"
      data-testid="takeoff-upload-status"
    >
      <div className="w-full max-w-md rounded-xl border border-border-light bg-surface-elevated p-4 shadow-lg">
        <QueueTaskProgress task={task} variant="full" />
      </div>
    </div>
  );
}
