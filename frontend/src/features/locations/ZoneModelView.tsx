// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * 3D view of progress by zone: model elements coloured by status (via their zone and BOQ links), a
 * date scrubber resolved client-side from one timeline fetch, element selection to record progress,
 * writing the status onto our element records, and the element CSV export that carries it.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';

import { Button, EmptyState, Skeleton } from '@/shared/ui';
import { BIMViewer, type BIMElementData } from '@/shared/ui/BIMViewer';
import { TimelineScrubber } from '@/shared/ui/BIMViewer/TimelineScrubber';
import { useToastStore } from '@/stores/useToastStore';
import { exportElementsData, fetchBIMElements, fetchBIMModels, getGeometryUrl } from '@/features/bim/api';
import { useModelChat } from '@/features/bim/bimChatRegion';
import { getZoneTimeline, writebackZoneStatus } from './api';
import { MarkZoneDialog } from './MarkZoneDialog';
import { StatusLegend } from './legends';
import { elementColoursAt, timelineRange } from './zoneMath';

type Speed = 1 | 4 | 16;
const NO_ELEMENTS: BIMElementData[] = [];
const DAY = 86_400_000;

export function ZoneModelView({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const models = useQuery({
    queryKey: ['bim', 'models', projectId],
    queryFn: () => fetchBIMModels(projectId),
    enabled: !!projectId,
  });
  const [modelId, setModelId] = useState('');
  const activeModel = modelId || models.data?.items[0]?.id || '';

  const elements = useQuery({
    queryKey: ['bim', 'elements', activeModel, 'skeleton'],
    queryFn: () => fetchBIMElements(activeModel, { skeleton: true }),
    enabled: !!activeModel,
  });
  const timeline = useQuery({
    queryKey: ['progress', 'zones', projectId, 'timeline', activeModel],
    queryFn: () => getZoneTimeline(projectId, activeModel),
    enabled: !!activeModel,
  });

  const range = useMemo(() => (timeline.data ? timelineRange(timeline.data) : null), [timeline.data]);
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<Speed>(1);
  const [selection, setSelection] = useState<string[]>([]);
  const [markOpen, setMarkOpen] = useState(false);
  const modelChat = useModelChat(
    activeModel || null,
    models.data?.items.find((m) => m.id === activeModel)?.name,
    elements.data?.items ?? NO_ELEMENTS,
    selection.length,
  );
  const [busy, setBusy] = useState(false);
  const now = Date.now();
  const at = cursor ?? now;

  useEffect(() => {
    if (!playing || !range) return;
    const id = window.setInterval(() => {
      setCursor((c) => {
        const next = (c ?? range[0]) + speed * DAY;
        if (next >= Math.max(range[1], now)) {
          setPlaying(false);
          return null;
        }
        return next;
      });
    }, 200);
    return () => window.clearInterval(id);
  }, [playing, range, speed, now]);

  const colours = useMemo(
    () => (timeline.data ? elementColoursAt(timeline.data, at) : {}),
    [timeline.data, at],
  );

  const writeback = async () => {
    setBusy(true);
    try {
      const res = await writebackZoneStatus(projectId, activeModel);
      addToast({
        type: 'success',
        title: t('locations.writeback_done', {
          defaultValue: 'Status written to {{count}} elements',
          count: res.written,
        }),
      });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.writeback_failed', { defaultValue: 'Could not write the status' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setBusy(false);
    }
  };

  if (models.isLoading) return <Skeleton className="h-[420px] w-full" />;
  if (!models.data?.items.length) {
    return (
      <EmptyState
        title={t('locations.model_empty', { defaultValue: 'No model in this project' })}
        description={t('locations.model_empty_hint', {
          defaultValue: 'Upload a model in BIM to colour its elements by zone progress.',
        })}
      />
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="oe-select"
          aria-label={t('locations.model', { defaultValue: 'Model' })}
          value={activeModel}
          onChange={(e) => {
            setModelId(e.target.value);
            setSelection([]);
          }}
        >
          {models.data.items.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {selection.length > 0 && (
            <Button size="sm" onClick={() => setMarkOpen(true)}>
              {t('locations.mark_elements', {
                defaultValue: 'Record progress for {{count}} elements',
                count: selection.length,
              })}
            </Button>
          )}
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => void writeback()}>
            {t('locations.writeback', { defaultValue: 'Write status to model' })}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() =>
              void exportElementsData(activeModel, 'csv').catch((err: unknown) =>
                addToast({
                  type: 'error',
                  title: t('locations.export_failed', { defaultValue: 'Export failed' }),
                  message: err instanceof Error ? err.message : '',
                }),
              )
            }
          >
            {t('locations.export_csv', { defaultValue: 'Export elements (CSV)' })}
          </Button>
        </div>
      </div>
      <p className="text-2xs text-content-tertiary">
        {t('locations.writeback_hint', {
          defaultValue:
            'Writing the status stores it on our element records only, never in the source file. The element export then carries OE_Progress columns.',
        })}
      </p>

      <div className="relative h-[520px] overflow-hidden rounded-lg border border-border-light">
        {elements.data ? (
          <BIMViewer
            modelId={activeModel}
            projectId={projectId}
            elements={elements.data.items}
            geometryUrl={getGeometryUrl(activeModel)}
            className="h-full"
            colorByMode="zone_status"
            statusColorByElementId={colours}
            onSelectionChange={(ids) => setSelection(ids)}
            {...modelChat}
          />
        ) : (
          <Skeleton className="h-full w-full" />
        )}
        <div className="pointer-events-none absolute bottom-3 right-3">
          <StatusLegend />
        </div>
      </div>

      {range && (
        <TimelineScrubber
          startMs={range[0]}
          endMs={Math.max(range[1], now)}
          currentMs={at}
          onChange={(ms) => setCursor(ms)}
          playing={playing}
          onPlayToggle={() => setPlaying((p) => !p)}
          speed={speed}
          onSpeedChange={(s) => setSpeed(s as Speed)}
          activeActivity={null}
        />
      )}

      <MarkZoneDialog
        open={markOpen}
        onClose={() => setMarkOpen(false)}
        projectId={projectId}
        elementIds={selection}
      />
    </div>
  );
}
