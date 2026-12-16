import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Loader2 } from 'lucide-react';
import type { PDFPageProxy } from '@/shared/lib/pdfjs';
import { EmptyState } from '@/shared/ui';
import { revisionsApi, type MeasurementChange, type PageDiffResponse, type PairBody, type Piece, type SheetState } from './api';
import { IDENTITY, PageCanvas, SheetPane, type Align } from './SheetPane';
import { usePdfDoc } from './usePdfDoc';
import { isClosedType, STATUS_TONE } from './lib/model';
import { viewForRegion, type Size, type View } from './lib/viewport';

export type CompareMode = 'overlay' | 'slip' | 'side';

const tenth = (v: number): number => Math.round(v * 10) / 10;

const piecesPath = (pieces: Piece[]): string =>
  pieces.map(([a, b, c, d]) => `M${tenth(a)} ${tenth(b)}L${tenth(c)} ${tenth(d)}`).join('');

function usePage(doc: ReturnType<typeof usePdfDoc>['doc'], n: number | null): PDFPageProxy | null {
  const [page, setPage] = useState<PDFPageProxy | null>(null);
  useEffect(() => {
    let off = false;
    setPage(null);
    if (doc && n && n >= 1 && n <= doc.numPages) doc.getPage(n).then((p) => !off && setPage(p)).catch(() => undefined);
    return () => {
      off = true;
    };
  }, [doc, n]);
  return page;
}

interface OverlayProps {
  view: View;
  diff?: PageDiffResponse['diff'];
  changes: MeasurementChange[];
  selectedId: string | null;
  showChanges: boolean;
  showMeasurements: boolean;
  box: Size;
}

/** Vector overlay in page space: removed linework, added linework, and the measurements with their verdicts. */
function ChangeOverlay({ view, diff, changes, selectedId, showChanges, showMeasurements, box }: OverlayProps) {
  const removed = useMemo(() => (diff ? piecesPath(diff.removed) : ''), [diff]);
  const added = useMemo(() => (diff ? piecesPath(diff.added) : ''), [diff]);
  return (
    <svg className="pointer-events-none absolute inset-0" width={box.w} height={box.h} aria-hidden="true">
      <g transform={`translate(${view.panX} ${view.panY}) scale(${view.zoom})`}>
        {showMeasurements &&
          changes.map((c) => {
            if (c.points_after.length < 1) return null;
            const pts = c.points_after.map((p) => `${p.x},${p.y}`).join(' ');
            const sel = c.measurement_id === selectedId;
            const stroke = STATUS_TONE[c.status].stroke;
            const common = {
              fill: 'none',
              stroke,
              strokeWidth: sel ? 4 : 2,
              vectorEffect: 'non-scaling-stroke' as const,
              strokeDasharray: c.status === 'removed' ? '6 4' : undefined,
              opacity: sel || c.status !== 'unchanged' ? 1 : 0.55,
            };
            if (c.type === 'count' || c.points_after.length === 1) {
              const p0 = c.points_after[0];
              if (!p0) return null;
              return <circle key={c.measurement_id} cx={p0.x} cy={p0.y} r={6 / view.zoom} {...common} />;
            }
            return isClosedType(c.type) ? (
              <polygon key={c.measurement_id} points={pts} {...common} fillOpacity={sel ? 0.18 : 0.06} fill={stroke} />
            ) : (
              <polyline key={c.measurement_id} points={pts} {...common} />
            );
          })}
        {showChanges && (
          <>
            <path d={removed} fill="none" stroke="rgb(220 38 38)" strokeWidth={3} strokeLinecap="round" vectorEffect="non-scaling-stroke" opacity={0.9} />
            <path d={added} fill="none" stroke="rgb(22 163 74)" strokeWidth={3} strokeLinecap="round" vectorEffect="non-scaling-stroke" opacity={0.9} />
          </>
        )}
      </g>
    </svg>
  );
}

interface Props {
  body: PairBody;
  sheet: SheetState;
  changes: MeasurementChange[];
  mode: CompareMode;
  selectedId: string | null;
  focus: { region: number[]; nonce: number } | null;
  showMeasurements: boolean;
  fromLabel: string;
  toLabel: string;
}

export function RevisionCompare({ body, sheet, changes, mode, selectedId, focus, showMeasurements, fromLabel, toLabel }: Props) {
  const { t } = useTranslation();
  const oldPdf = usePdfDoc(body.fromId);
  const newPdf = usePdfDoc(body.toId);
  const oldPage = usePage(oldPdf.doc, sheet.old);
  const newPage = usePage(newPdf.doc, sheet.new);
  const diffQ = useQuery({
    queryKey: ['takeoff-revisions', 'page-diff', body.projectId, body.fromId, body.toId, sheet.old],
    queryFn: () => revisionsApi.pageDiff(body, sheet.old),
    enabled: sheet.state === 'changed' || sheet.state === 'identical',
    staleTime: 5 * 60_000,
  });
  const [view, setView] = useState<View | null>(null);
  const [wipe, setWipe] = useState(0.5);
  const boxRef = useRef<Size>({ w: 0, h: 0 });
  const onBox = useCallback((b: Size) => {
    boxRef.current = b;
  }, []);

  const newSize = useMemo<Size>(() => {
    const vp = newPage?.getViewport({ scale: 1 });
    return vp ? { w: vp.width, h: vp.height } : { w: 0, h: 0 };
  }, [newPage]);

  const tf = sheet.transform ?? diffQ.data?.transform;
  const align: Align = tf ? { scale: tf.scale, dx: tf.dx, dy: tf.dy } : IDENTITY;

  useEffect(() => {
    if (focus && boxRef.current.w > 0) setView(viewForRegion(focus.region, boxRef.current));
  }, [focus]);
  useEffect(() => setView(null), [sheet.old, sheet.new]);

  if (sheet.state === 'missing' || sheet.new == null)
    return (
      <EmptyState
        icon={<AlertTriangle size={20} />}
        title={t('takeoff_revisions.sheet_missing_title', { defaultValue: 'This sheet is not in the new revision' })}
        description={t('takeoff_revisions.sheet_missing_desc', {
          defaultValue: 'No sheet matched by number, title or position. Measurements on it are listed as removed.',
        })}
      />
    );
  const err = oldPdf.error || newPdf.error;
  if (err)
    return (
      <EmptyState
        icon={<AlertTriangle size={20} />}
        title={t('takeoff_revisions.pdf_error', { defaultValue: 'A drawing could not be opened' })}
        description={err}
      />
    );
  if (!newPage || (!oldPage && mode !== 'overlay'))
    return (
      <div className="flex h-full items-center justify-center text-content-tertiary" role="status">
        <Loader2 className="animate-spin" size={20} aria-label={t('common.loading', { defaultValue: 'Loading' })} />
      </div>
    );

  const diff = diffQ.data?.diff;
  const overlay = (box: Size, v: View, showChanges: boolean) => (
    <ChangeOverlay view={v} box={box} diff={diff} changes={changes} selectedId={selectedId} showChanges={showChanges} showMeasurements={showMeasurements} />
  );
  const note =
    sheet.state === 'no_vector' ? (
      <p className="flex items-center gap-1.5 px-3 pb-2 text-xs text-semantic-warning" role="note">
        <AlertTriangle size={13} aria-hidden="true" />
        {t('takeoff_revisions.no_vector', {
          defaultValue: 'This sheet has no vector linework (scan or image). Compare it visually; measurements cannot be verified.',
        })}
      </p>
    ) : sheet.truncated || diff?.truncated ? (
      <p className="flex items-center gap-1.5 px-3 pb-2 text-xs text-semantic-warning" role="note">
        <AlertTriangle size={13} aria-hidden="true" />
        {t('takeoff_revisions.truncated', { defaultValue: 'Very dense sheet: only part of the changed linework is drawn.' })}
      </p>
    ) : null;

  if (mode === 'side')
    return (
      <div className="flex h-full min-h-0 flex-col">
        {note}
        <div className="flex min-h-0 flex-1 gap-3">
          <SheetPane label={fromLabel} sublabel={t('takeoff_revisions.page_n', { defaultValue: 'Sheet {{n}}', n: sheet.old })} tone="old" pageSize={newSize} view={view} onView={setView} onBox={onBox}>
            {(box, v) => (
              <>
                <PageCanvas page={oldPage} view={v} box={box} align={align} />
                {overlay(box, v, false)}
              </>
            )}
          </SheetPane>
          <SheetPane label={toLabel} sublabel={t('takeoff_revisions.page_n', { defaultValue: 'Sheet {{n}}', n: sheet.new })} tone="new" pageSize={newSize} view={view} onView={setView}>
            {(box, v) => (
              <>
                <PageCanvas page={newPage} view={v} box={box} />
                {overlay(box, v, true)}
              </>
            )}
          </SheetPane>
        </div>
      </div>
    );

  if (mode === 'slip')
    return (
      <div className="flex h-full min-h-0 flex-col">
        {note}
        <SheetPane
          label={t('takeoff_revisions.slip_label', { defaultValue: 'Slip-sheet: {{from}} over {{to}}', from: fromLabel, to: toLabel })}
          tone="neutral"
          pageSize={newSize}
          view={view}
          onView={setView}
          onBox={onBox}
          actions={
            <label className="flex items-center gap-2 text-2xs text-content-tertiary">
              {t('takeoff_revisions.wipe', { defaultValue: 'Reveal' })}
              <input
                type="range"
                min={0}
                max={100}
                value={Math.round(wipe * 100)}
                onChange={(e) => setWipe(Number(e.target.value) / 100)}
                aria-label={t('takeoff_revisions.wipe_aria', { defaultValue: 'Share of the old revision shown' })}
                className="h-1 w-28 accent-oe-blue"
              />
            </label>
          }
        >
          {(box, v) => (
            <>
              <PageCanvas page={newPage} view={v} box={box} />
              <div className="absolute inset-0" style={{ clipPath: `inset(0 ${100 - wipe * 100}% 0 0)` }}>
                <PageCanvas page={oldPage} view={v} box={box} align={align} />
              </div>
              <div aria-hidden="true" className="absolute inset-y-0 w-0.5 bg-oe-blue shadow" style={{ left: `${wipe * 100}%` }} />
              {overlay(box, v, false)}
            </>
          )}
        </SheetPane>
      </div>
    );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {note}
      <SheetPane
        label={t('takeoff_revisions.overlay_label', { defaultValue: 'Changes: {{from}} to {{to}}', from: fromLabel, to: toLabel })}
        tone="neutral"
        pageSize={newSize}
        view={view}
        onView={setView}
        onBox={onBox}
        actions={
          diffQ.isFetching ? <Loader2 size={13} className="animate-spin text-content-tertiary" aria-label={t('common.loading', { defaultValue: 'Loading' })} /> : null
        }
      >
        {(box, v) => (
          <>
            <PageCanvas page={newPage} view={v} box={box} className="opacity-45" />
            {overlay(box, v, true)}
          </>
        )}
      </SheetPane>
    </div>
  );
}
