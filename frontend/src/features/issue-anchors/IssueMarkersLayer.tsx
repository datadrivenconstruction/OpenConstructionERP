// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Issue markers over the BIM viewer, plus "raise issue from selection".
 *
 * Markers sit at the centre of the anchored elements' bounding boxes and are
 * coloured by kind and status. They are projected through the viewer's camera
 * (read from the `window.__oeBim` bridge) and re-placed on every camera move.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Eye, EyeOff, Flag, Focus, X } from 'lucide-react';
import { Vector3, type PerspectiveCamera } from 'three';
import { Button } from '@/shared/ui';
import { fetchModelMarkers, type AnchoredRecord, type ModelMarker, type Vec3 } from './api';
import { CreateAnchoredIssueModal } from './CreateAnchoredIssueModal';
import { KIND_META, MODEL_KINDS, issueColor } from './issueKinds';

interface ViewerBridge {
  getViewpoint: () => { position: Vec3; target: Vec3 } | null;
  setViewpoint: (pos: Vec3, target: Vec3) => void;
  onCameraChange: (cb: () => void) => () => void;
  sceneManager: { camera: PerspectiveCamera; renderer: { domElement: HTMLCanvasElement } } | null;
}

function bridge(): ViewerBridge | undefined {
  return (window as unknown as { __oeBim?: ViewerBridge }).__oeBim;
}

/** Canonical Z-up model point to the viewer's Y-up frame (same rule as the clash focus). */
export function toViewerFrame(p: Vec3): Vec3 {
  return { x: p.x, y: p.z, z: -p.y };
}

/** Normalised device coordinates to pixels inside a `w` x `h` box; null when behind the camera. */
export function ndcToScreen(ndc: Vec3, w: number, h: number): { x: number; y: number } | null {
  if (ndc.z > 1 || ndc.z < -1) return null;
  return { x: ((ndc.x + 1) / 2) * w, y: ((1 - ndc.y) / 2) * h };
}

export interface IssueMarkersLayerProps {
  modelId: string;
  projectId: string;
  canWrite: boolean;
  /** Stable ids of the currently selected elements (raise-issue target). */
  selectedStableIds: string[];
  /** Isolate these element ids in the viewer ("Show in model"). */
  onIsolate: (elementIds: string[]) => void;
}

export function IssueMarkersLayer({ modelId, projectId, canWrite, selectedStableIds, onIsolate }: IssueMarkersLayerProps) {
  const { t } = useTranslation();
  const [visible, setVisible] = useState(true);
  const [showClosed, setShowClosed] = useState(false);
  const [selected, setSelected] = useState<ModelMarker | null>(null);
  const [raising, setRaising] = useState<{ ids: string[]; camera: { position: Vec3; target: Vec3 } | null } | null>(
    null,
  );
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }>>({});
  const layerRef = useRef<HTMLDivElement>(null);

  const query = useQuery({
    queryKey: ['issue-anchors', 'markers', modelId, showClosed],
    queryFn: () => fetchModelMarkers(modelId, { state: showClosed ? 'all' : 'open' }),
    enabled: !!modelId,
  });
  const markers = useMemo(() => (query.data?.markers ?? []).filter((m) => m.centre), [query.data]);

  const project = useCallback(() => {
    const b = bridge();
    const layer = layerRef.current;
    if (!b?.sceneManager || !layer) return;
    const { camera, renderer } = b.sceneManager;
    const canvas = renderer.domElement.getBoundingClientRect();
    const box = layer.getBoundingClientRect();
    const next: Record<string, { x: number; y: number }> = {};
    for (const m of markers) {
      const p = toViewerFrame(m.centre!);
      const ndc = new Vector3(p.x, p.y, p.z).project(camera);
      const px = ndcToScreen(ndc, canvas.width, canvas.height);
      if (px) next[`${m.kind}:${m.id}`] = { x: px.x + canvas.left - box.left, y: px.y + canvas.top - box.top };
    }
    setPositions(next);
  }, [markers]);

  // Follow the camera; the bridge appears a frame or two after mount.
  useEffect(() => {
    if (!visible || markers.length === 0) return;
    let unsubscribe: (() => void) | null = null;
    let raf = 0;
    let pending = 0;
    const schedule = () => {
      if (pending) return;
      pending = requestAnimationFrame(() => {
        pending = 0;
        project();
      });
    };
    const attach = () => {
      const b = bridge();
      if (b?.sceneManager) {
        unsubscribe = b.onCameraChange(schedule);
        project();
        return;
      }
      raf = requestAnimationFrame(attach);
    };
    attach();
    window.addEventListener('resize', schedule);
    return () => {
      unsubscribe?.();
      cancelAnimationFrame(raf);
      cancelAnimationFrame(pending);
      window.removeEventListener('resize', schedule);
    };
  }, [visible, markers, project]);

  const showInModel = (m: ModelMarker) => {
    if (m.element_ids.length > 0) onIsolate(m.element_ids);
    if (m.camera?.position && m.camera?.target) bridge()?.setViewpoint(m.camera.position, m.camera.target);
  };

  const startRaise = () => setRaising({ ids: selectedStableIds, camera: bridge()?.getViewpoint() ?? null });

  return (
    <>
      <div ref={layerRef} className="pointer-events-none absolute inset-0 z-10 overflow-hidden">
        {visible &&
          markers.map((m) => {
            const key = `${m.kind}:${m.id}`;
            const pos = positions[key];
            if (!pos) return null;
            return (
              <button
                key={key}
                type="button"
                title={[m.number, m.title].filter(Boolean).join(' ')}
                onClick={() => setSelected(m)}
                style={{ left: pos.x, top: pos.y, backgroundColor: issueColor(m.kind, m.status_bucket) }}
                className="pointer-events-auto absolute flex h-6 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white text-2xs font-semibold text-white shadow-md hover:scale-110"
              >
                {KIND_META[m.kind].tag}
              </button>
            );
          })}

        {selected && positions[`${selected.kind}:${selected.id}`] && (
          <div
            style={{
              left: positions[`${selected.kind}:${selected.id}`]!.x,
              top: positions[`${selected.kind}:${selected.id}`]!.y,
            }}
            className="pointer-events-auto absolute z-20 w-60 -translate-x-1/2 translate-y-4 rounded-lg border border-border bg-surface-primary p-3 shadow-lg"
          >
            <div className="mb-1 flex items-start justify-between gap-2">
              <h5 className="min-w-0 text-sm font-semibold text-content-primary">
                {[selected.number, selected.title].filter(Boolean).join(' ')}
              </h5>
              <button
                type="button"
                onClick={() => setSelected(null)}
                aria-label={t('common.close', { defaultValue: 'Close' })}
                className="shrink-0 rounded p-0.5 text-content-tertiary hover:bg-surface-secondary"
              >
                <X size={14} />
              </button>
            </div>
            <p className="text-xs text-content-secondary">
              {t(KIND_META[selected.kind].labelKey, { defaultValue: KIND_META[selected.kind].defaultLabel })}
              {selected.status ? ` · ${selected.status}` : ''}
            </p>
            {selected.missing_element_ids.length > 0 && (
              <p className="mt-1.5 text-xs text-semantic-warning">
                {t('issue_anchors.elements_gone', {
                  defaultValue: '{{count}} anchored element(s) are no longer in the model.',
                  count: selected.missing_element_ids.length,
                })}
              </p>
            )}
            <div className="mt-2 flex flex-wrap items-center justify-end gap-2 border-t border-border-light pt-2">
              <Button variant="ghost" size="sm" icon={<Focus size={14} />} onClick={() => showInModel(selected)}>
                {t('issue_anchors.show_in_model', { defaultValue: 'Show in model' })}
              </Button>
              {selected.sheet_link && (
                <Link to={selected.sheet_link} className="text-xs font-medium text-oe-blue hover:underline">
                  {t('issue_anchors.show_on_sheet', { defaultValue: 'Show on sheet' })}
                </Link>
              )}
              <Link to={selected.record_link} className="text-xs font-medium text-oe-blue hover:underline">
                {t('issue_anchors.open_record', { defaultValue: 'Open record' })}
              </Link>
            </div>
          </div>
        )}
      </div>

      {/* Layer controls, bottom-right over the viewer. */}
      <div className="absolute bottom-4 right-4 z-20 flex items-center gap-1.5 rounded-lg border border-border-light bg-surface-primary/90 px-2 py-1 shadow-sm backdrop-blur-sm">
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-content-secondary hover:bg-surface-secondary"
        >
          {visible ? <Eye size={14} /> : <EyeOff size={14} />}
          {t('issue_anchors.markers_label', { defaultValue: 'Issues ({{count}})', count: markers.length })}
        </button>
        <label className="inline-flex items-center gap-1 text-xs text-content-secondary">
          <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
          {t('issue_anchors.include_closed', { defaultValue: 'Closed too' })}
        </label>
        {canWrite && (
          <Button
            variant="secondary"
            size="sm"
            icon={<Flag size={14} />}
            disabled={selectedStableIds.length === 0}
            onClick={startRaise}
            title={
              selectedStableIds.length === 0
                ? t('issue_anchors.select_first', { defaultValue: 'Select elements in the model first' })
                : undefined
            }
          >
            {t('issue_anchors.raise_from_selection', { defaultValue: 'Raise issue' })}
          </Button>
        )}
      </div>

      <CreateAnchoredIssueModal
        open={!!raising}
        onClose={() => setRaising(null)}
        projectId={projectId}
        kinds={MODEL_KINDS}
        anchor={
          raising
            ? {
                model: { bim_model_id: modelId, element_stable_ids: raising.ids, camera: raising.camera },
                origin: 'model_selection',
              }
            : null
        }
        placeLabel={t('issue_anchors.place_model', {
          defaultValue: '{{count}} selected element(s)',
          count: raising?.ids.length ?? 0,
        })}
        onCreated={(_record: AnchoredRecord) => void query.refetch()}
      />
    </>
  );
}

