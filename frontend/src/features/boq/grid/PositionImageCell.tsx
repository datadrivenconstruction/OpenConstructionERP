// "Image" column of the BOQ grid and the section-row image button: a lazy authenticated
// thumbnail (own or inherited from the group), and the dialog that previews, uploads,
// replaces, removes or picks an image, shows the linked 3D elements and snapshots them.
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import type { GridApi, ICellRendererParams } from 'ag-grid-community';
import {
  Box,
  Camera,
  ChevronLeft,
  ChevronRight,
  ImageIcon,
  ImageOff,
  ImagePlus,
  Layers,
  Loader2,
  Minus,
  Plus,
  RotateCcw,
  Trash2,
  Undo2,
  Upload,
  X,
} from 'lucide-react';

import { AuthImage } from '@/shared/ui/AuthImage';
import { fetchPhotos, type PhotoItem } from '@/features/documents/api';
import type { Position } from '../api';
import {
  assignPositionImage,
  exceedsImageSide,
  imageErrorText,
  imageUrl,
  POSITION_IMAGE_MAX_BYTES,
  readImageSize,
  removePositionImage,
  uploadPositionImage,
  validatePositionImage,
  type PositionImageProblem,
} from '../positionImageApi';
import { groupImageDisplayPref } from '../ExportImageOptions';
import { displayedImage, resolveVisualSources, type SnapshotView, type VisualSource } from '../positionVisual';
import type { ModelSnapshotter, SnapshotBackground } from './PositionModelView';

const PositionModelView = lazy(() => import('./PositionModelView'));

type T = (key: string, opts?: Record<string, string | number>) => string;

export interface PositionImageGridContext {
  t?: T;
  readOnly?: boolean;
  projectId?: string | null;
  /** Called with the saved position so the host can refresh its data. */
  onPositionImageChanged?: (position: Position) => void;
  /** Line id -> image of its nearest section with one. */
  groupImages?: Map<string, string>;
  showGroupImages?: boolean;
  positions?: Position[];
  bimModelId?: string | null;
}

const fallbackT: T = (key, opts) =>
  String(opts?.defaultValue ?? key).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(opts?.[name] ?? ''));

export function problemText(t: T, problem: PositionImageProblem): string {
  if (problem === 'type') return t('boq.thumbnail.err_type', { defaultValue: 'Use a JPEG, PNG or WebP image.' });
  if (problem === 'size') return t('boq.thumbnail.err_size', { defaultValue: 'The image is larger than 5 MB.' });
  return t('boq.thumbnail.err_dimensions', { defaultValue: 'The image is larger than 8000 px on a side.' });
}

let webgl: boolean | null = null;
function webglAvailable(): boolean {
  if (webgl !== null) return webgl;
  try {
    const c = document.createElement('canvas');
    webgl = Boolean(c.getContext('webgl2') || c.getContext('webgl'));
  } catch {
    webgl = false;
  }
  return webgl;
}

type Row = Record<string, unknown>;

interface ImageTarget {
  id: string;
  version?: number;
  docId: string | null;
  inheritedDocId: string | null;
  isSection: boolean;
  label: string;
}

function targetOf(row: Row, ctx: PositionImageGridContext | undefined): ImageTarget {
  const id = String(row.id);
  const isSection = Boolean(row._isSection);
  return {
    id,
    version: row.version as number | undefined,
    docId: (row.image_document_id as string | null | undefined) ?? null,
    inheritedDocId: isSection ? null : (ctx?.groupImages?.get(id) ?? null),
    isSection,
    label: [row.ordinal, row.description].filter((x) => typeof x === 'string' && x).join(' · '),
  };
}

const isImageRow = (d: Row | undefined): d is Row =>
  Boolean(d && d.id && !d._isFooter && !d._isResource && !d._isAddResource && !d._isCopilot && !d._isVariantHeader);

/** Lines and sections in the order the grid shows them, for arrow-key navigation in the dialog. */
function rowsInView(api: GridApi | undefined): Row[] {
  const out: Row[] = [];
  api?.forEachNodeAfterFilterAndSort((n) => {
    if (isImageRow(n.data as Row | undefined)) out.push(n.data as Row);
  });
  return out;
}

function Thumb({ docId, inherited, t }: { docId: string; inherited: boolean; t: T }) {
  return (
    <span className="relative inline-flex h-7 w-10 items-center justify-center overflow-hidden rounded-sm bg-surface-secondary">
      <AuthImage
        src={imageUrl(docId, 'thumbnail')}
        alt=""
        loading="lazy"
        decoding="async"
        className={`h-full w-full object-cover transition-opacity duration-150 motion-reduce:transition-none ${inherited ? 'opacity-60' : ''}`}
        placeholder={<span className="h-full w-full animate-pulse bg-surface-tertiary motion-reduce:animate-none" />}
        fallback={<ImageOff size={14} className="text-content-quaternary" aria-hidden="true" />}
      />
      {inherited && (
        <span
          className="absolute bottom-0 end-0 flex h-3.5 w-3.5 items-center justify-center rounded-ss-sm bg-surface-elevated/90 text-content-secondary"
          aria-hidden="true"
        >
          <Layers size={9} />
        </span>
      )}
      <span className="sr-only">
        {inherited ? t('boq.thumbnail.inherited', { defaultValue: 'Group image (inherited from the section)' }) : ''}
      </span>
    </span>
  );
}

function useDialog(params: ICellRendererParams) {
  const ctx = params.context as PositionImageGridContext | undefined;
  const [open, setOpen] = useState(false);
  const portal = open
    ? createPortal(
        <PositionImageDialog
          ctx={ctx}
          start={params.data as Row}
          rows={() => rowsInView(params.api)}
          onClose={() => setOpen(false)}
        />,
        document.body,
      )
    : null;
  return { ctx, open: () => setOpen(true), portal };
}

export function PositionImageCellRenderer(params: ICellRendererParams) {
  const { data } = params;
  const { ctx, open, portal } = useDialog(params);
  if (!isImageRow(data) || data._isSection) return null;
  const t = ctx?.t ?? fallbackT;
  const target = targetOf(data, ctx);
  const shown = displayedImage(target.docId, target.inheritedDocId, ctx?.showGroupImages ?? true);
  const readOnly = Boolean(ctx?.readOnly);
  const tip = shown?.inherited
    ? t('boq.thumbnail.inherited', { defaultValue: 'Group image (inherited from the section)' })
    : shown
      ? t('boq.thumbnail.open', { defaultValue: 'Show image' })
      : t('boq.thumbnail.add', { defaultValue: 'Add image' });

  return (
    <>
      {shown ? (
        <button
          type="button"
          onClick={open}
          title={tip}
          aria-label={tip}
          data-testid={shown.inherited ? 'boq-thumbnail-inherited' : 'boq-thumbnail'}
          className="flex h-full w-full items-center justify-center rounded-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue"
        >
          <Thumb docId={shown.docId} inherited={shown.inherited} t={t} />
        </button>
      ) : readOnly ? null : (
        <button
          type="button"
          onClick={open}
          title={tip}
          aria-label={tip}
          className="flex h-full w-full items-center justify-center text-content-quaternary transition-colors hover:text-oe-blue focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue motion-reduce:transition-none"
        >
          <Plus size={14} />
        </button>
      )}
      {portal}
    </>
  );
}

/** Image button on a section header row: the group image or a quiet "add" affordance. */
export function SectionImageButton(params: ICellRendererParams) {
  const { ctx, open, portal } = useDialog(params);
  const data = params.data as Row | undefined;
  if (!isImageRow(data)) return null;
  const t = ctx?.t ?? fallbackT;
  const docId = (data.image_document_id as string | null | undefined) ?? null;
  if (!docId && ctx?.readOnly) return null;
  const label = docId
    ? t('boq.thumbnail.group_open', { defaultValue: 'Group image' })
    : t('boq.thumbnail.group_add', { defaultValue: 'Add group image' });
  return (
    <>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          open();
        }}
        title={label}
        aria-label={label}
        data-testid="boq-section-image"
        className="flex shrink-0 items-center justify-center rounded-sm text-content-tertiary transition-colors hover:text-oe-blue focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue motion-reduce:transition-none"
      >
        {docId ? <Thumb docId={docId} inherited={false} t={t} /> : <ImagePlus size={13} />}
      </button>
      {portal}
    </>
  );
}

// ── image viewer with zoom and pan ────────────────────────────────────────

function ZoomableImage({ src, alt, t }: { src: string; alt: string; t: T }) {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number } | null>(null);
  const reset = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };
  useEffect(reset, [src]);
  const step = (f: number) => setZoom((z) => Math.min(8, Math.max(1, z * f)));
  const btn = 'rounded p-1 text-content-secondary hover:bg-surface-tertiary disabled:opacity-40';
  return (
    <div className="relative flex min-h-0 flex-1 overflow-hidden rounded-md bg-surface-secondary">
      <div
        className={`flex h-[60vh] w-full items-center justify-center ${zoom > 1 ? 'cursor-grab active:cursor-grabbing' : ''}`}
        onWheel={(e) => step(e.deltaY < 0 ? 1.15 : 1 / 1.15)}
        onDoubleClick={() => (zoom > 1 ? reset() : step(2))}
        onPointerDown={(e) => {
          if (zoom <= 1) return;
          drag.current = { x: e.clientX - pan.x, y: e.clientY - pan.y };
          (e.target as Element).setPointerCapture?.(e.pointerId);
        }}
        onPointerMove={(e) => drag.current && setPan({ x: e.clientX - drag.current.x, y: e.clientY - drag.current.y })}
        onPointerUp={() => (drag.current = null)}
      >
        <AuthImage
          src={src}
          alt={alt}
          draggable={false}
          style={{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }}
          className="max-h-full max-w-full select-none object-contain transition-transform duration-100 motion-reduce:transition-none"
          placeholder={<Loader2 size={18} className="animate-spin text-content-tertiary motion-reduce:animate-none" aria-label={t('boq.thumbnail.loading', { defaultValue: 'Loading...' })} />}
          fallback={<span className="text-sm text-content-tertiary">{t('boq.thumbnail.unavailable', { defaultValue: 'The image could not be loaded.' })}</span>}
        />
      </div>
      <div className="absolute bottom-2 end-2 flex items-center gap-0.5 rounded-md border border-border-light bg-surface-elevated/95 p-0.5 shadow-sm">
        <button type="button" className={btn} onClick={() => step(1 / 1.5)} disabled={zoom <= 1} aria-label={t('boq.thumbnail.zoom_out', { defaultValue: 'Zoom out' })}>
          <Minus size={14} />
        </button>
        <span className="w-10 text-center text-xs tabular-nums text-content-secondary">{Math.round(zoom * 100)}%</span>
        <button type="button" className={btn} onClick={() => step(1.5)} disabled={zoom >= 8} aria-label={t('boq.thumbnail.zoom_in', { defaultValue: 'Zoom in' })}>
          <Plus size={14} />
        </button>
        <button type="button" className={btn} onClick={reset} disabled={zoom === 1} aria-label={t('boq.thumbnail.zoom_reset', { defaultValue: 'Reset zoom' })}>
          <RotateCcw size={14} />
        </button>
      </div>
    </div>
  );
}

function Segmented<V extends string>({ value, options, onChange, label }: { value: V; options: { value: V; label: string }[]; onChange: (v: V) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-md border border-border p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={`rounded px-2 py-1 text-xs transition-colors motion-reduce:transition-none ${value === o.value ? 'bg-oe-blue-subtle font-medium text-oe-blue-text' : 'text-content-secondary hover:bg-surface-secondary'}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

const sourceLabel = (t: T, s: VisualSource) =>
  s.kind === 'design'
    ? t('boq.thumbnail.source_design', { defaultValue: 'Design revision' })
    : t('boq.thumbnail.source_bim', { defaultValue: 'BIM model' });

// ── dialog ────────────────────────────────────────────────────────────────

interface DialogProps {
  ctx: PositionImageGridContext | undefined;
  start: Row;
  rows: () => Row[];
  onClose: () => void;
}

function PositionImageDialog({ ctx, start, rows, onClose }: DialogProps) {
  const t = ctx?.t ?? fallbackT;
  const readOnly = Boolean(ctx?.readOnly);
  const projectId = ctx?.projectId ?? null;
  const [row, setRow] = useState<Row>(start);
  const target = useMemo(() => targetOf(row, ctx), [row, ctx]);
  // The grid row repaints only after the host refetches; show the saved result meanwhile.
  const [current, setCurrent] = useState<{ docId: string | null; version?: number }>({ docId: target.docId, version: target.version });
  const [undo, setUndo] = useState<{ docId: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [tab, setTab] = useState<'image' | '3d'>('image');
  const showGroup = groupImageDisplayPref.use();
  const fileRef = useRef<HTMLInputElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);

  const sources = useMemo(
    () => resolveVisualSources(ctx?.positions ?? [], target.id, ctx?.bimModelId ?? null),
    [ctx?.positions, ctx?.bimModelId, target.id],
  );
  const [sourceIdx, setSourceIdx] = useState(0);
  const source = sources[Math.min(sourceIdx, Math.max(0, sources.length - 1))];
  const canWebgl = webglAvailable();
  const [snap, setSnap] = useState<ModelSnapshotter | null>(null);
  const [view, setView] = useState<SnapshotView>('iso');
  const [bg, setBg] = useState<SnapshotBackground>('light');

  useEffect(() => {
    setCurrent({ docId: target.docId, version: target.version });
    setUndo(null);
    setError(null);
    setPicking(false);
    setTab('image');
    setSourceIdx(0);
  }, [target.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback(
    (dir: 1 | -1) => {
      const list = rows();
      const i = list.findIndex((r) => r.id === row.id);
      const next = list[i + dir];
      if (next) setRow(next);
    },
    [rows, row.id],
  );

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    boxRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') return onClose();
      const typing = (e.target as HTMLElement | null)?.closest('input, textarea, select, canvas');
      if (!typing && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
        const rtl = document.documentElement.dir === 'rtl';
        go((e.key === 'ArrowRight') !== rtl ? 1 : -1);
        e.preventDefault();
      }
      if (e.key === 'Tab' && boxRef.current) {
        const f = boxRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select, [tabindex="0"]');
        if (!f.length) return;
        const first = f[0]!;
        const last = f[f.length - 1]!;
        if (e.shiftKey && document.activeElement === first) {
          last.focus();
          e.preventDefault();
        } else if (!e.shiftKey && document.activeElement === last) {
          first.focus();
          e.preventDefault();
        }
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      previous?.focus?.();
    };
  }, [onClose, go]);

  const run = useCallback(
    async (job: () => Promise<Position>, rememberUndo = true) => {
      setBusy(true);
      setError(null);
      const before = current.docId;
      try {
        const saved = await job();
        setCurrent({ docId: saved.image_document_id ?? null, version: saved.version });
        setUndo(rememberUndo ? { docId: before } : null);
        setPicking(false);
        ctx?.onPositionImageChanged?.(saved);
      } catch (err) {
        setError(imageErrorText(err));
      } finally {
        setBusy(false);
      }
    },
    [ctx, current.docId],
  );

  const upload = useCallback(
    async (file: File | undefined | null) => {
      if (!file || readOnly) return;
      const problem = validatePositionImage(file);
      if (problem) return setError(problemText(t, problem));
      const size = await readImageSize(file);
      if (size && exceedsImageSide(size.width, size.height)) return setError(problemText(t, 'dimensions'));
      setTab('image');
      await run(() => uploadPositionImage(target.id, file, current.version));
    },
    [readOnly, t, run, target.id, current.version],
  );

  useEffect(() => {
    if (readOnly) return undefined;
    const onPaste = (e: ClipboardEvent) => {
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.kind === 'file' && i.type.startsWith('image/'));
      const file = item?.getAsFile();
      if (file) {
        e.preventDefault();
        void upload(file);
      }
    };
    document.addEventListener('paste', onPaste);
    return () => document.removeEventListener('paste', onPaste);
  }, [readOnly, upload]);

  const saveSnapshot = useCallback(async () => {
    if (!snap || readOnly) return;
    setBusy(true);
    setError(null);
    try {
      let blob = await snap.capture(view, bg);
      if (blob.size > POSITION_IMAGE_MAX_BYTES) blob = await snap.capture(view, bg, 1024);
      const stem = (String(row.ordinal ?? '') || 'position').replace(/[^\w.-]+/g, '_');
      const file = new File([blob], `3d-${stem}.png`, { type: 'image/png' });
      setBusy(false);
      await upload(file);
    } catch {
      setBusy(false);
      setError(t('boq.thumbnail.snapshot_failed', { defaultValue: 'The snapshot could not be taken. Try again once the model has loaded.' }));
    }
  }, [snap, readOnly, view, bg, row.ordinal, upload, t]);

  const inheritedShown = !current.docId && showGroup ? target.inheritedDocId : null;
  const title = target.isSection
    ? t('boq.thumbnail.group_title', { defaultValue: 'Group image' })
    : t('boq.thumbnail.title', { defaultValue: 'Position image' });
  const snapshotTip = !sources.length
    ? t('boq.thumbnail.snapshot_no_links', { defaultValue: 'Link model elements to this position first.' })
    : !canWebgl
      ? t('boq.thumbnail.snapshot_no_webgl', { defaultValue: 'This browser cannot display 3D (WebGL is unavailable).' })
      : t('boq.thumbnail.snapshot', { defaultValue: 'Snapshot from 3D model' });
  const btn = 'flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm text-content-primary transition-colors hover:bg-surface-secondary disabled:cursor-not-allowed disabled:opacity-50 motion-reduce:transition-none';
  const iconBtn = 'rounded p-1 text-content-secondary hover:bg-surface-secondary disabled:opacity-30';

  let body: ReactNode;
  if (picking) {
    body = (
      <ProjectImagePicker
        t={t}
        projectId={projectId}
        onPick={(documentId) => void run(() => assignPositionImage(target.id, documentId, current.version))}
        onBack={() => setPicking(false)}
      />
    );
  } else if (tab === '3d' && source) {
    body = (
      <div className="flex min-h-0 flex-1 flex-col gap-2">
        {sources.length > 1 && (
          <label className="flex items-center gap-2 text-xs text-content-secondary">
            {t('boq.thumbnail.source', { defaultValue: 'Geometry source' })}
            <select
              value={sourceIdx}
              onChange={(e) => setSourceIdx(Number(e.target.value))}
              className="rounded-md border border-border bg-surface-primary px-2 py-1 text-xs text-content-primary"
            >
              {sources.map((s, i) => (
                <option key={`${s.kind}:${s.modelId}`} value={i}>
                  {sourceLabel(t, s)} · {s.elementIds.length} {s.updatedAt ? `· ${s.updatedAt.slice(0, 10)}` : ''}
                </option>
              ))}
            </select>
          </label>
        )}
        <Suspense fallback={<div className="h-[55vh] animate-pulse rounded-md bg-surface-secondary motion-reduce:animate-none" />}>
          <PositionModelView key={`${source.kind}:${source.modelId}`} t={t} projectId={projectId ?? ''} source={source} onReady={setSnap} className="h-[55vh]" />
        </Suspense>
        {!readOnly && (
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              label={t('boq.thumbnail.view_angle', { defaultValue: 'View' })}
              value={view}
              onChange={(v) => {
                setView(v);
                snap?.frame(v);
              }}
              options={[
                { value: 'iso', label: t('boq.thumbnail.view_iso', { defaultValue: 'Isometric' }) },
                { value: 'front', label: t('boq.thumbnail.view_front', { defaultValue: 'Front' }) },
                { value: 'top', label: t('boq.thumbnail.view_top', { defaultValue: 'Top' }) },
              ]}
            />
            <Segmented
              label={t('boq.thumbnail.background', { defaultValue: 'Background' })}
              value={bg}
              onChange={setBg}
              options={[
                { value: 'light', label: t('boq.thumbnail.bg_light', { defaultValue: 'Light' }) },
                { value: 'transparent', label: t('boq.thumbnail.bg_transparent', { defaultValue: 'Transparent' }) },
              ]}
            />
            <div className="flex-1" />
            <button type="button" disabled={busy || !snap} onClick={() => void saveSnapshot()} className="flex items-center gap-1.5 rounded-md bg-oe-blue px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-oe-blue-hover disabled:cursor-not-allowed disabled:opacity-50 motion-reduce:transition-none">
              {busy ? <Loader2 size={14} className="animate-spin motion-reduce:animate-none" /> : <Camera size={14} />}
              {current.docId
                ? t('boq.thumbnail.snapshot_replace', { defaultValue: 'Save as image (replaces current)' })
                : t('boq.thumbnail.snapshot_save', { defaultValue: 'Save as image' })}
            </button>
          </div>
        )}
      </div>
    );
  } else if (current.docId || inheritedShown) {
    body = (
      <div className="flex min-h-0 flex-1 flex-col gap-2">
        {inheritedShown && (
          <p className="flex items-center gap-1.5 text-xs text-content-secondary">
            <Layers size={12} aria-hidden="true" />
            {t('boq.thumbnail.inherited_note', { defaultValue: 'This position has no image of its own; the image of its section is shown.' })}
          </p>
        )}
        <ZoomableImage src={imageUrl((current.docId ?? inheritedShown)!, 'original')} alt={title} t={t} />
      </div>
    );
  } else {
    body = (
      <div className="flex h-56 flex-col items-center justify-center gap-3 rounded-md border border-dashed border-border text-center text-sm text-content-tertiary">
        <ImageIcon size={22} aria-hidden="true" />
        {readOnly ? (
          t('boq.thumbnail.none', { defaultValue: 'No image' })
        ) : (
          <>
            <span>{t('boq.thumbnail.drop_paste', { defaultValue: 'Drop an image here, paste it (Ctrl+V) or upload one. JPEG, PNG, WebP up to 5 MB.' })}</span>
            <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className="flex items-center gap-1.5 rounded-md bg-oe-blue px-3 py-1.5 text-sm font-medium text-white hover:bg-oe-blue-hover disabled:opacity-50">
              <Upload size={14} />
              {t('boq.thumbnail.upload', { defaultValue: 'Upload' })}
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/60 p-2 sm:p-4 animate-fade-in motion-reduce:animate-none"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={boxRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`flex max-h-full w-full max-w-4xl flex-col gap-3 rounded-lg border bg-surface-elevated p-3 shadow-lg outline-none sm:p-4 ${dragOver ? 'border-oe-blue ring-2 ring-oe-blue/30' : 'border-border'}`}
        onDragOver={(e) => {
          if (readOnly) return;
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          void upload(e.dataTransfer.files?.[0]);
        }}
      >
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => go(-1)} className={iconBtn} aria-label={t('boq.thumbnail.prev', { defaultValue: 'Previous position' })}>
            <ChevronLeft size={16} className="rtl:rotate-180" />
          </button>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-content-primary">{title}</h2>
            {target.label && <p className="truncate text-xs text-content-tertiary">{target.label}</p>}
          </div>
          <button type="button" onClick={() => go(1)} className={iconBtn} aria-label={t('boq.thumbnail.next', { defaultValue: 'Next position' })}>
            <ChevronRight size={16} className="rtl:rotate-180" />
          </button>
          <button type="button" onClick={onClose} aria-label={t('common.close', { defaultValue: 'Close' })} className={iconBtn}>
            <X size={16} />
          </button>
        </div>

        {sources.length > 0 && !picking && (
          <Segmented
            label={t('boq.thumbnail.title', { defaultValue: 'Position image' })}
            value={tab}
            onChange={(v) => {
              if (v === '3d' && !canWebgl) return setError(snapshotTip);
              setTab(v);
            }}
            options={[
              { value: 'image', label: t('boq.thumbnail.tab_image', { defaultValue: 'Image' }) },
              { value: '3d', label: t('boq.thumbnail.tab_3d', { defaultValue: '3D view' }) },
            ]}
          />
        )}

        {body}

        {error && (
          <p role="alert" className="text-sm text-semantic-error">
            {error}
          </p>
        )}
        {undo && !busy && (
          <div role="status" className="flex items-center gap-2 rounded-md bg-surface-secondary px-3 py-1.5 text-xs text-content-secondary">
            {t('boq.thumbnail.saved', { defaultValue: 'Image saved.' })}
            <button
              type="button"
              onClick={() =>
                void run(
                  () => (undo.docId ? assignPositionImage(target.id, undo.docId, current.version) : removePositionImage(target.id, current.version)),
                  false,
                )
              }
              className="flex items-center gap-1 font-medium text-oe-blue hover:underline"
            >
              <Undo2 size={12} />
              {t('boq.thumbnail.undo', { defaultValue: 'Undo' })}
            </button>
          </div>
        )}

        <input
          ref={fileRef}
          type="file"
          accept="image/jpeg,image/png,image/webp"
          className="hidden"
          data-testid="boq-thumbnail-file"
          onChange={(e) => {
            void upload(e.target.files?.[0]);
            e.target.value = '';
          }}
        />
        {!readOnly && !picking && tab === 'image' && (
          <div className="flex flex-wrap items-center gap-2">
            {(current.docId || inheritedShown) && (
              <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className={btn}>
                <Upload size={14} />
                {current.docId ? t('boq.thumbnail.replace', { defaultValue: 'Replace' }) : t('boq.thumbnail.set_own', { defaultValue: 'Set own image' })}
              </button>
            )}
            {projectId && (
              <button type="button" disabled={busy} onClick={() => setPicking(true)} className={btn}>
                <ImageIcon size={14} />
                {t('boq.thumbnail.choose', { defaultValue: 'Choose from project images' })}
              </button>
            )}
            <span title={snapshotTip}>
              <button type="button" disabled={busy || !sources.length || !canWebgl} onClick={() => setTab('3d')} className={btn} aria-label={snapshotTip}>
                <Box size={14} />
                {t('boq.thumbnail.snapshot', { defaultValue: 'Snapshot from 3D model' })}
              </button>
            </span>
            {current.docId && (
              <button type="button" disabled={busy} onClick={() => void run(() => removePositionImage(target.id, current.version))} className={`${btn} text-semantic-error`}>
                <Trash2 size={14} />
                {t('boq.thumbnail.remove', { defaultValue: 'Remove' })}
              </button>
            )}
            {busy && <Loader2 size={14} className="animate-spin text-content-tertiary motion-reduce:animate-none" aria-hidden="true" />}
          </div>
        )}
        {!target.isSection && (
          <label className="flex items-center gap-2 text-xs text-content-secondary">
            <input type="checkbox" checked={showGroup} onChange={(e) => groupImageDisplayPref.write(e.target.checked)} />
            {t('boq.thumbnail.show_group', { defaultValue: 'Show the group image on positions without their own' })}
          </label>
        )}
      </div>
    </div>
  );
}

function ProjectImagePicker({ t, projectId, onPick, onBack }: { t: T; projectId: string | null; onPick: (documentId: string) => void; onBack: () => void }) {
  const [photos, setPhotos] = useState<PhotoItem[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    if (!projectId) return undefined;
    fetchPhotos(projectId).then(
      (page) => live && setPhotos(page.items.filter((p) => p.document_id)),
      () => live && setFailed(true),
    );
    return () => {
      live = false;
    };
  }, [projectId]);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <button type="button" onClick={onBack} className="self-start text-sm text-oe-blue hover:underline">
        {t('boq.thumbnail.back', { defaultValue: 'Back' })}
      </button>
      {failed ? (
        <p className="text-sm text-semantic-error">{t('boq.thumbnail.picker_failed', { defaultValue: 'Project images could not be loaded.' })}</p>
      ) : photos === null ? (
        <p className="text-sm text-content-tertiary">{t('boq.thumbnail.loading', { defaultValue: 'Loading...' })}</p>
      ) : photos.length === 0 ? (
        <p className="text-sm text-content-tertiary">{t('boq.thumbnail.picker_empty', { defaultValue: 'The project has no images yet.' })}</p>
      ) : (
        <ul className="grid max-h-[50vh] grid-cols-4 gap-2 overflow-auto sm:grid-cols-6">
          {photos.map((p) => (
            <li key={p.id}>
              <button type="button" onClick={() => onPick(p.document_id!)} title={p.caption || p.filename} className="flex h-20 w-full items-center justify-center overflow-hidden rounded border border-border hover:border-oe-blue">
                <AuthImage
                  src={imageUrl(p.document_id!, 'thumbnail')}
                  alt={p.caption || p.filename}
                  loading="lazy"
                  className="max-h-full max-w-full object-contain"
                  fallback={<ImageOff size={16} className="text-content-quaternary" />}
                />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
