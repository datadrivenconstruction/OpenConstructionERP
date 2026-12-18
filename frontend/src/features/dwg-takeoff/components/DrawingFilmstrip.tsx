// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { formatDistanceToNow } from 'date-fns';
import clsx from 'clsx';
import { AlertTriangle, Layers, Loader2, Plus, Trash2 } from 'lucide-react';
import { FileFormatTile, projectFileFormat } from '@/shared/ui/ProjectFilesRail';
import { getDateFnsLocale } from '@/shared/lib/dateFnsLocale';
import type { DxfEntity } from '../api';

interface DrawingFilmstripProps {
  drawings: {
    id: string;
    name: string;
    discipline: string;
    entity_count: number;
    created_at?: string;
    filename?: string;
    status?: string;
  }[];
  isLoading: boolean;
  activeDrawingId: string | null;
  entities: DxfEntity[];
  onSelectDrawing: (id: string) => void;
  onDeleteDrawing?: (id: string) => void;
  onUpload: () => void;
  uploadDisabledReason?: string;
}

/**
 * Bottom-of-page strip of drawing cards.
 *
 * Changes vs. the previous revision:
 *  - Cards are ~30% smaller in both axes (w-36 × h-[72px] vs. w-52 × h-[108px])
 *    so a wider set of drawings fits in one row without horizontal scroll.
 *  - Shows "Uploaded <relative>" using date-fns `formatDistanceToNow` so
 *    estimators can spot stale vs. fresh drawings at a glance.
 *  - Always visible - no auto-hide / collapse toggle. All drawings in the
 *    active project are always on screen. A compact header still shows
 *    the count.
 */
export function DrawingFilmstrip({
  drawings,
  isLoading,
  activeDrawingId,
  entities,
  onSelectDrawing,
  onDeleteDrawing,
  onUpload,
  uploadDisabledReason,
}: DrawingFilmstripProps) {
  const { t } = useTranslation();

  return (
    <div
      className="shrink-0 border-t border-border-light bg-surface-primary"
      data-testid="dwg-filmstrip"
    >
      <div className="flex items-center gap-1.5 px-3 pt-2 sm:px-4">
        <Layers size={14} className="shrink-0 text-content-tertiary" />
        <span className="text-xs font-semibold text-content-secondary">
          {t('dwg_takeoff.drawings', 'Drawings')}
        </span>
        <span className="rounded-full bg-surface-secondary px-1.5 text-2xs tabular-nums text-content-tertiary">
          {drawings.length}
        </span>
      </div>

      {/* Drawing cards, horizontally scrolling when the project has many. */}
      <div className="flex items-stretch gap-2 overflow-x-auto ps-3 pe-32 pb-2.5 pt-1.5 sm:ps-4 lg:pe-4">
        {isLoading ? (
          [0, 1, 2].map((i) => (
            <div key={i} className="h-14 w-52 shrink-0 animate-pulse rounded-xl bg-surface-secondary" />
          ))
        ) : drawings.length > 0 ? (
          drawings.map((d) => {
            // Prefer date-fns' formatDistanceToNow for the upload label;
            // fall back to empty if it's missing or malformed (older rows
            // in dev DBs without a timestamp).
            let uploadedLabel = '';
            if (d.created_at) {
              try {
                const dt = new Date(d.created_at);
                if (!Number.isNaN(dt.getTime())) {
                  uploadedLabel = t('dwg_takeoff.uploaded_relative', {
                    defaultValue: 'Uploaded {{when}}',
                    // `locale` is required for a localised answer: date-fns
                    // defaults to en-US rather than to the UI language.
                    when: formatDistanceToNow(dt, {
                      addSuffix: true,
                      locale: getDateFnsLocale(),
                    }),
                  });
                }
              } catch {
                uploadedLabel = '';
              }
            }

            return (
              // Card itself acts as a button (click selects); rendered as a
              // <div role="button"> so the inner delete button can stay a
              // real <button> - nesting buttons trips React's DOM warning.
              <div
                key={d.id}
                role="button"
                tabIndex={0}
                onClick={() => onSelectDrawing(d.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectDrawing(d.id);
                  }
                }}
                aria-current={activeDrawingId === d.id ? 'true' : undefined}
                className={clsx(
                  'group relative flex h-14 w-64 shrink-0 cursor-pointer items-center gap-2.5 rounded-xl border ps-2 pe-7 text-start transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/50',
                  activeDrawingId === d.id
                    ? 'border-oe-blue bg-oe-blue/5'
                    : 'border-border-light bg-surface-primary hover:border-border hover:bg-surface-secondary',
                )}
                data-testid="dwg-filmstrip-card"
              >
                <FileFormatTile format={projectFileFormat(d.filename) === 'dxf' ? 'dxf' : 'dwg'} />
                <div className="flex min-w-0 flex-col">
                  <span
                    className={clsx(
                      'truncate text-xs font-semibold',
                      activeDrawingId === d.id ? 'text-oe-blue' : 'text-content-primary',
                    )}
                    title={d.name}
                  >
                    {d.name}
                  </span>
                  <div className="flex min-w-0 items-center gap-1 whitespace-nowrap text-2xs text-content-tertiary">
                    <span className="min-w-0 capitalize truncate">{d.discipline}</span>
                    <span>&middot;</span>
                    <span className="shrink-0 tabular-nums">
                      {t('project_files.objects', {
                        defaultValue: 'Objects: {{n}}',
                        n: activeDrawingId === d.id && entities.length > 0 ? entities.length : d.entity_count || 0,
                      })}
                    </span>
                    {d.status === 'processing' && (
                      <Loader2 size={12} className="shrink-0 animate-spin text-oe-blue" aria-label={t('project_files.status_processing', { defaultValue: 'Processing' })} />
                    )}
                    {d.status === 'error' && (
                      <AlertTriangle size={12} className="shrink-0 text-semantic-error" aria-label={t('project_files.status_failed', { defaultValue: 'Conversion failed' })} />
                    )}
                  </div>
                  {uploadedLabel && (
                    <div
                      className="text-2xs text-content-quaternary truncate"
                      title={uploadedLabel}
                    >
                      {uploadedLabel}
                    </div>
                  )}
                </div>
                {/* Delete button */}
                {onDeleteDrawing && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDeleteDrawing(d.id);
                  }}
                  aria-label={t('dwg_takeoff.delete_drawing', { defaultValue: 'Delete drawing' })}
                  title={t('dwg_takeoff.delete_drawing', { defaultValue: 'Delete drawing' })}
                  className="absolute end-1 top-1 flex h-6 w-6 items-center justify-center rounded-lg text-content-tertiary opacity-0 transition-opacity hover:bg-semantic-error-bg hover:text-semantic-error focus-visible:opacity-100 group-hover:opacity-100"
                >
                  <Trash2 size={14} />
                </button>
                )}
              </div>
            );
          })
        ) : (
          <span className="self-center text-xs text-content-tertiary">
            {t('dwg_takeoff.no_drawings', 'No drawings uploaded yet')}
          </span>
        )}
        <button
          type="button"
          onClick={onUpload}
          disabled={!!uploadDisabledReason}
          className="flex h-14 shrink-0 items-center gap-1.5 rounded-xl border border-dashed border-border px-4 text-xs font-medium text-content-secondary transition-colors hover:border-oe-blue hover:bg-oe-blue/5 hover:text-oe-blue disabled:pointer-events-none disabled:opacity-40"
          title={uploadDisabledReason ?? t('dwg_takeoff.upload_drawing', 'Upload drawing')}
          data-testid="dwg-filmstrip-upload"
        >
          <Plus size={16} />
          <span className="hidden sm:inline">{t('dwg_takeoff.upload_drawing', 'Upload drawing')}</span>
        </button>
      </div>
    </div>
  );
}
