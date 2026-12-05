// "Image" column of the BOQ grid: a lazy authenticated thumbnail per commercial position,
// and the dialog that previews the original and uploads, replaces, removes or picks an image.
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ICellRendererParams } from 'ag-grid-community';
import { ImageIcon, ImageOff, Plus, Trash2, Upload, X } from 'lucide-react';

import { AuthImage } from '@/shared/ui/AuthImage';
import { fetchPhotos, type PhotoItem } from '@/features/documents/api';
import type { Position } from '../api';
import {
  assignPositionImage,
  exceedsImageSide,
  imageErrorText,
  imageUrl,
  readImageSize,
  removePositionImage,
  uploadPositionImage,
  validatePositionImage,
  type PositionImageProblem,
} from '../positionImageApi';

type T = (key: string, opts?: Record<string, string | number>) => string;

export interface PositionImageGridContext {
  t?: T;
  readOnly?: boolean;
  projectId?: string | null;
  /** Called with the saved position so the host can refresh its data. */
  onPositionImageChanged?: (position: Position) => void;
}

const fallbackT: T = (key, opts) =>
  String(opts?.defaultValue ?? key).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(opts?.[name] ?? ''));

export function problemText(t: T, problem: PositionImageProblem): string {
  if (problem === 'type') return t('boq.thumbnail.err_type', { defaultValue: 'Use a JPEG, PNG or WebP image.' });
  if (problem === 'size') return t('boq.thumbnail.err_size', { defaultValue: 'The image is larger than 5 MB.' });
  return t('boq.thumbnail.err_dimensions', { defaultValue: 'The image is larger than 8000 px on a side.' });
}

export function PositionImageCellRenderer(params: ICellRendererParams) {
  const { data } = params;
  const ctx = params.context as PositionImageGridContext | undefined;
  const [open, setOpen] = useState(false);
  if (!data || data._isFooter || data._isSection || data._isResource || data._isAddResource || data._isCopilot) return null;
  const id = data.id as string | undefined;
  if (!id) return null;
  const t = ctx?.t ?? fallbackT;
  const docId = (data.image_document_id as string | null | undefined) ?? null;
  const readOnly = Boolean(ctx?.readOnly);

  const placeholder = <ImageIcon size={14} className="text-content-quaternary" aria-hidden="true" />;
  return (
    <>
      {docId ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          title={t('boq.thumbnail.open', { defaultValue: 'Show image' })}
          aria-label={t('boq.thumbnail.open', { defaultValue: 'Show image' })}
          data-testid="boq-thumbnail"
          className="flex h-full w-full items-center justify-center"
        >
          <AuthImage
            src={imageUrl(docId, 'thumbnail')}
            alt=""
            loading="lazy"
            className="max-h-7 max-w-full rounded-sm object-contain"
            placeholder={placeholder}
            fallback={<ImageOff size={14} className="text-content-quaternary" aria-hidden="true" />}
          />
        </button>
      ) : readOnly ? null : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          title={t('boq.thumbnail.add', { defaultValue: 'Add image' })}
          aria-label={t('boq.thumbnail.add', { defaultValue: 'Add image' })}
          className="flex h-full w-full items-center justify-center text-content-quaternary hover:text-oe-blue"
        >
          <Plus size={14} />
        </button>
      )}
      {open &&
        createPortal(
          <PositionImageDialog
            t={t}
            positionId={id}
            version={data.version as number | undefined}
            docId={docId}
            readOnly={readOnly}
            projectId={ctx?.projectId ?? null}
            onChanged={(p) => ctx?.onPositionImageChanged?.(p)}
            onClose={() => setOpen(false)}
          />,
          document.body,
        )}
    </>
  );
}

interface DialogProps {
  t: T;
  positionId: string;
  version?: number;
  docId: string | null;
  readOnly: boolean;
  projectId: string | null;
  onChanged: (p: Position) => void;
  onClose: () => void;
}

function PositionImageDialog({ t, positionId, version, docId, readOnly, projectId, onChanged, onClose }: DialogProps) {
  // The grid row repaints only after the host refetches; show the saved result meanwhile.
  const [current, setCurrent] = useState<{ docId: string | null; version?: number }>({ docId, version });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const run = useCallback(
    async (job: () => Promise<Position>) => {
      setBusy(true);
      setError(null);
      try {
        const saved = await job();
        setCurrent({ docId: saved.image_document_id ?? null, version: saved.version });
        setPicking(false);
        onChanged(saved);
      } catch (err) {
        setError(imageErrorText(err));
      } finally {
        setBusy(false);
      }
    },
    [onChanged],
  );

  const upload = useCallback(
    async (file: File | undefined) => {
      if (!file || readOnly) return;
      const problem = validatePositionImage(file);
      if (problem) return setError(problemText(t, problem));
      const size = await readImageSize(file);
      if (size && exceedsImageSide(size.width, size.height)) return setError(problemText(t, 'dimensions'));
      await run(() => uploadPositionImage(positionId, file, current.version));
    },
    [readOnly, t, run, positionId, current.version],
  );

  return (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={t('boq.thumbnail.title', { defaultValue: 'Position image' })}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={`flex max-h-full w-full max-w-3xl flex-col gap-3 rounded-lg border bg-surface-elevated p-4 shadow-lg ${dragOver ? 'border-oe-blue' : 'border-border'}`}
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
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-content-primary">{t('boq.thumbnail.title', { defaultValue: 'Position image' })}</h2>
          <button type="button" onClick={onClose} aria-label={t('common.close', { defaultValue: 'Close' })} className="rounded p-1 text-content-secondary hover:bg-surface-secondary">
            <X size={16} />
          </button>
        </div>

        {picking ? (
          <ProjectImagePicker
            t={t}
            projectId={projectId}
            onPick={(documentId) => void run(() => assignPositionImage(positionId, documentId, current.version))}
            onBack={() => setPicking(false)}
          />
        ) : current.docId ? (
          <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto rounded bg-surface-secondary p-2">
            <AuthImage
              src={imageUrl(current.docId, 'original')}
              alt={t('boq.thumbnail.title', { defaultValue: 'Position image' })}
              className="max-h-[60vh] max-w-full object-contain"
              placeholder={<span className="text-sm text-content-tertiary">{t('boq.thumbnail.loading', { defaultValue: 'Loading...' })}</span>}
              fallback={<span className="text-sm text-content-tertiary">{t('boq.thumbnail.unavailable', { defaultValue: 'The image could not be loaded.' })}</span>}
            />
          </div>
        ) : (
          <div className="flex h-48 items-center justify-center rounded border border-dashed border-border text-sm text-content-tertiary">
            {readOnly
              ? t('boq.thumbnail.none', { defaultValue: 'No image' })
              : t('boq.thumbnail.drop', { defaultValue: 'Drop an image here or use Upload (JPEG, PNG, WebP, up to 5 MB)' })}
          </div>
        )}

        {error && (
          <p role="alert" className="text-sm text-semantic-error">
            {error}
          </p>
        )}

        {!readOnly && !picking && (
          <div className="flex flex-wrap items-center gap-2">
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
            <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-surface-secondary disabled:opacity-50">
              <Upload size={14} />
              {current.docId ? t('boq.thumbnail.replace', { defaultValue: 'Replace' }) : t('boq.thumbnail.upload', { defaultValue: 'Upload' })}
            </button>
            {projectId && (
              <button type="button" disabled={busy} onClick={() => setPicking(true)} className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-surface-secondary disabled:opacity-50">
                <ImageIcon size={14} />
                {t('boq.thumbnail.choose', { defaultValue: 'Choose from project images' })}
              </button>
            )}
            {current.docId && (
              <button type="button" disabled={busy} onClick={() => void run(() => removePositionImage(positionId, current.version))} className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm text-semantic-error hover:bg-surface-secondary disabled:opacity-50">
                <Trash2 size={14} />
                {t('boq.thumbnail.remove', { defaultValue: 'Remove' })}
              </button>
            )}
          </div>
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
