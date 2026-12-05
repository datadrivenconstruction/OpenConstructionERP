// Interactive 3D view of only the elements linked to a BOQ line or section, and the
// snapshot that turns the current framing into a PNG (issue #601). Loaded lazily, so
// Three.js stays out of the grid's chunk.
import { useCallback, useEffect, useMemo, useState } from 'react';
import * as THREE from 'three';
import { Box, Loader2, Maximize2 } from 'lucide-react';

import { BIMViewer } from '@/shared/ui/BIMViewer/BIMViewer';
import type { SceneManager } from '@/shared/ui/BIMViewer/SceneManager';
import type { BIMElementData } from '@/shared/ui/BIMViewer/ElementManager';
import { fetchBIMElementsByIds, fetchGeometryBlobUrl } from '@/features/bim/api';
import { capElements, fitCamera, snapshotSize, type SnapshotView, type Vec3, type VisualSource } from '../positionVisual';

type T = (key: string, opts?: Record<string, string | number>) => string;

export type SnapshotBackground = 'transparent' | 'light';

export interface ModelSnapshotter {
  capture: (view: SnapshotView, background: SnapshotBackground, maxSide?: number) => Promise<Blob>;
  frame: (view: SnapshotView) => void;
}

const LIGHT_BG = 0xf5f6f8;

/** Frame the current orbit target from ``view`` at a distance that keeps today's framing. */
function framed(scene: SceneManager, view: SnapshotView, aspect: number) {
  const cam = scene.camera;
  const target = scene.controls.target;
  const radius = cam.position.distanceTo(target) * Math.sin(((cam.fov / 2) * Math.PI) / 180) / 1.1;
  const t: Vec3 = [target.x, target.y, target.z];
  const r = radius / Math.sqrt(3);
  const up = cam.up.z > 0.5 ? 'z' : 'y';
  return fitCamera([t[0] - r, t[1] - r, t[2] - r], [t[0] + r, t[1] + r, t[2] + r], {
    view,
    up,
    fovDeg: cam.fov,
    aspect,
  });
}

function makeSnapshotter(scene: SceneManager): ModelSnapshotter {
  return {
    frame(view) {
      const fit = framed(scene, view, scene.camera.aspect);
      if (!fit) return;
      scene.camera.position.set(...fit.position);
      scene.controls.target.set(...fit.target);
      scene.camera.up.set(...fit.up);
      scene.camera.lookAt(...fit.target);
      scene.controls.update();
      scene.requestRender();
    },
    async capture(view, background, maxSide = 1600) {
      const canvas = scene.renderer.domElement;
      const { width, height } = snapshotSize(canvas.clientWidth || 4, canvas.clientHeight || 3, maxSide);
      const fit = framed(scene, view, width / height);
      if (!fit) throw new Error('empty');
      const cam = scene.camera.clone();
      cam.aspect = width / height;
      cam.position.set(...fit.position);
      cam.up.set(...fit.up);
      cam.lookAt(...fit.target);
      cam.near = fit.near;
      cam.far = fit.far;
      cam.updateProjectionMatrix();

      const target = new THREE.WebGLRenderTarget(width, height, { samples: 4 });
      target.texture.colorSpace = THREE.SRGBColorSpace;
      const renderer = scene.renderer;
      const prevBg = scene.scene.background;
      const prevClear = renderer.getClearColor(new THREE.Color());
      const prevAlpha = renderer.getClearAlpha();
      const hidden: THREE.Object3D[] = [];
      scene.scene.traverse((o) => {
        if ((o instanceof THREE.GridHelper || o instanceof THREE.AxesHelper) && o.visible) {
          o.visible = false;
          hidden.push(o);
        }
      });
      try {
        scene.scene.background = background === 'light' ? new THREE.Color(LIGHT_BG) : null;
        renderer.setClearColor(LIGHT_BG, background === 'light' ? 1 : 0);
        renderer.setRenderTarget(target);
        renderer.clear();
        renderer.render(scene.scene, cam);
        const px = new Uint8Array(width * height * 4);
        renderer.readRenderTargetPixels(target, 0, 0, width, height, px);
        const out = document.createElement('canvas');
        out.width = width;
        out.height = height;
        const ctx = out.getContext('2d');
        if (!ctx) throw new Error('2d');
        const img = ctx.createImageData(width, height);
        const row = width * 4;
        for (let y = 0; y < height; y++) img.data.set(px.subarray((height - 1 - y) * row, (height - y) * row), y * row);
        ctx.putImageData(img, 0, 0);
        return await new Promise<Blob>((resolve, reject) =>
          out.toBlob((b) => (b ? resolve(b) : reject(new Error('encode'))), 'image/png'),
        );
      } finally {
        renderer.setRenderTarget(null);
        renderer.setClearColor(prevClear, prevAlpha);
        scene.scene.background = prevBg;
        hidden.forEach((o) => (o.visible = true));
        target.dispose();
        scene.requestRender();
      }
    },
  };
}

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; elements: BIMElementData[]; geometryUrl: string; truncated: number }
  | { status: 'error'; reason: 'no-geometry' | 'no-elements' | 'failed' };

export interface PositionModelViewProps {
  t: T;
  projectId: string;
  source: VisualSource;
  /** Receives the snapshot API once the linked elements are on screen; null when gone. */
  onReady?: (snap: ModelSnapshotter | null) => void;
  className?: string;
}

export default function PositionModelView({ t, projectId, source, onReady, className }: PositionModelViewProps) {
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [scene, setScene] = useState<SceneManager | null>(null);
  const [loaded, setLoaded] = useState(false);
  const capped = useMemo(() => capElements(source.elementIds), [source.elementIds]);

  useEffect(() => {
    let live = true;
    let blobUrl: string | null = null;
    setState({ status: 'loading' });
    setLoaded(false);
    (async () => {
      try {
        const els = await fetchBIMElementsByIds(source.modelId, capped.ids);
        if (!live) return;
        if (!els.items.length) return setState({ status: 'error', reason: 'no-elements' });
        let url: string;
        try {
          url = await fetchGeometryBlobUrl(source.modelId);
        } catch {
          if (live) setState({ status: 'error', reason: 'no-geometry' });
          return;
        }
        blobUrl = url;
        if (!live) return URL.revokeObjectURL(url);
        setState({ status: 'ready', elements: els.items, geometryUrl: url, truncated: capped.truncated });
      } catch {
        if (live) setState({ status: 'error', reason: 'failed' });
      }
    })();
    return () => {
      live = false;
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    };
  }, [source.modelId, capped]);

  useEffect(() => {
    onReady?.(scene && loaded ? makeSnapshotter(scene) : null);
  }, [scene, loaded, onReady]);
  useEffect(() => () => onReady?.(null), [onReady]);

  const onGeometryLoaded = useCallback((ratio: number) => {
    if (ratio > 0) setLoaded(true);
    else setState({ status: 'error', reason: 'no-geometry' });
  }, []);

  const isolated = useMemo(() => (state.status === 'ready' ? state.elements.map((e) => e.id) : null), [state]);

  if (state.status === 'error') {
    const msg =
      state.reason === 'no-geometry'
        ? t('boq.thumbnail.model_no_geometry', { defaultValue: 'The model has no 3D geometry for these elements yet. Open it in the BIM module to finish processing.' })
        : state.reason === 'no-elements'
          ? t('boq.thumbnail.model_no_elements', { defaultValue: 'The linked elements are no longer in the model.' })
          : t('boq.thumbnail.model_failed', { defaultValue: 'The 3D model could not be loaded.' });
    return (
      <div role="alert" className={`flex flex-col items-center justify-center gap-2 p-6 text-center text-sm text-content-tertiary ${className ?? ''}`}>
        <Box size={20} aria-hidden="true" />
        {msg}
      </div>
    );
  }

  return (
    <div className={`relative overflow-hidden rounded-md bg-surface-secondary ${className ?? ''}`}>
      {state.status === 'ready' && (
        <BIMViewer
          modelId={source.modelId}
          projectId={projectId}
          elements={state.elements}
          geometryUrl={state.geometryUrl}
          isolatedIds={isolated}
          onSceneReady={setScene}
          onGeometryLoaded={onGeometryLoaded}
          readOnly
          showMeasureTools={false}
          className="h-full w-full"
        />
      )}
      {(state.status === 'loading' || !loaded) && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center gap-2 text-sm text-content-tertiary">
          <Loader2 size={16} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
          {t('boq.thumbnail.model_loading', { defaultValue: 'Loading 3D model...' })}
        </div>
      )}
      {state.status === 'ready' && state.truncated > 0 && (
        <p className="absolute bottom-2 start-2 flex items-center gap-1 rounded bg-surface-elevated/90 px-2 py-1 text-xs text-content-secondary shadow-sm">
          <Maximize2 size={12} aria-hidden="true" />
          {t('boq.thumbnail.model_truncated', {
            defaultValue: 'Showing the first {{shown}} of {{total}} elements.',
            shown: state.elements.length,
            total: state.elements.length + state.truncated,
          })}
        </p>
      )}
    </div>
  );
}
