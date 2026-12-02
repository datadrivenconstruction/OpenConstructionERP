// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// One site walk: capture points on the sheet, the 360 viewer with hotspots and issues, compare across dates.

import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Camera, CheckCircle2, Columns2, Crosshair, Link2, Loader2, MapPin, Repeat, SplitSquareHorizontal, Trash2 } from 'lucide-react';
import { Badge, Button, Card, EmptyState, ErrorState, Input } from '@/shared/ui';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { PageHeader } from '@/shared/ui/PageHeader';
import { API_BASE, getAuthToken, getErrorMessage } from '@/shared/lib/api';
import { closePdf, openPdf, type PDFDocumentProxy } from '@/shared/lib/pdfjs';
import type { PanoramaView } from '@/shared/ui/panorama/panorama360';
import { useToastStore } from '@/stores/useToastStore';
import { defaultComparePair, nextPointId, routePath, sheetFraction, todayIso, viewerHotspots } from './walkModel';
import {
  addPoint,
  capturePoint,
  completeWalk,
  deletePoint,
  feedWalk,
  FEED_KINDS,
  fetchPointHistory,
  fetchWalk,
  fetchWalkValidation,
  ISSUE_KINDS,
  patchPoint,
  pinPoint,
  raiseIssue,
  repeatWalk,
  walksKeys,
  type IssueKind,
  type SiteWalk,
  type WalkPoint,
} from './walksApi';
import { DraftInstructionButton } from '@/features/site-notices/PhotoDraftButton';

const Panorama360Viewer = lazy(() => import('@/shared/ui/panorama/Panorama360Viewer'));

const panoUrl = (p: WalkPoint['photo']) => (p ? p.preview_url || p.file_url : null);

/** The drawing page as a canvas, fitted to the box width. */
function SheetCanvas({ documentId, page }: { documentId: string; page: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    let doc: PDFDocumentProxy | null = null;
    (async () => {
      try {
        const token = getAuthToken();
        const res = await fetch(`${API_BASE}/v1/documents/${documentId}/download/`, {
          headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), 'X-DDC-Client': 'OE/1.0' },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        doc = await openPdf(await res.arrayBuffer()).promise;
        if (cancelled) return;
        const pdfPage = await doc.getPage(Math.min(Math.max(1, page), doc.numPages));
        const canvas = canvasRef.current;
        if (!canvas || cancelled) return;
        const base = pdfPage.getViewport({ scale: 1 });
        const viewport = pdfPage.getViewport({ scale: Math.min(3, 1600 / base.width) });
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        await pdfPage.render({ canvas, viewport }).promise;
      } catch {
        if (!cancelled) setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      closePdf(doc);
    };
  }, [documentId, page]);
  if (failed) return <div className="aspect-[4/3] w-full bg-surface-secondary" />;
  return <canvas ref={canvasRef} className="block h-auto w-full" />;
}

function PlanBoard({
  walk,
  selectedId,
  placing,
  onSelect,
  onPlace,
}: {
  walk: SiteWalk;
  selectedId: string | null;
  placing: boolean;
  onSelect: (id: string) => void;
  onPlace: (x: number, y: number) => void;
}) {
  const { t } = useTranslation();
  const boxRef = useRef<HTMLDivElement>(null);
  const click = (e: React.MouseEvent) => {
    if (!placing || !boxRef.current) return;
    const at = sheetFraction(boxRef.current.getBoundingClientRect(), e.clientX, e.clientY);
    if (at) onPlace(at.x, at.y);
  };
  return (
    <div
      ref={boxRef}
      onClick={click}
      className={`relative w-full overflow-hidden rounded-lg border border-border-light bg-surface-secondary ${placing ? 'cursor-crosshair' : ''}`}
      data-testid="site-walk-plan"
    >
      {walk.document_id ? (
        <SheetCanvas documentId={walk.document_id} page={walk.page} />
      ) : (
        <div className="flex aspect-[4/3] w-full items-center justify-center text-xs text-content-tertiary">
          {walk.plan_level || t('photoArchive.walks.no_sheet', { defaultValue: 'No sheet (plan level only)' })}
        </div>
      )}
      <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" className="pointer-events-none absolute inset-0 h-full w-full">
        <path d={routePath(walk.points)} fill="none" stroke="currentColor" strokeWidth={3} strokeDasharray="10 8" className="text-oe-blue" vectorEffect="non-scaling-stroke" />
      </svg>
      {walk.points.map((p) => (
        <button
          key={p.id}
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onSelect(p.id);
          }}
          style={{ left: `${p.x * 100}%`, top: `${p.y * 100}%` }}
          className={`absolute flex -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 text-2xs font-semibold shadow ${
            p.id === selectedId ? 'h-8 w-8 border-oe-blue bg-oe-blue text-content-inverse' : 'h-7 w-7 border-surface-primary bg-content-primary text-content-inverse'
          } ${p.photo ? '' : 'opacity-70'}`}
          aria-label={p.station}
          data-testid="site-walk-point"
        >
          {p.heading_deg != null && (
            <span
              aria-hidden
              className="absolute left-1/2 top-1/2 h-5 w-0.5 origin-bottom -translate-x-1/2 -translate-y-full bg-semantic-warning"
              style={{ transform: `translate(-50%, -100%) rotate(${p.heading_deg}deg)` }}
            />
          )}
          <span className="relative">{p.seq}</span>
        </button>
      ))}
    </div>
  );
}

function ComparePanel({ walk, point }: { walk: SiteWalk; point: WalkPoint }) {
  const { t } = useTranslation();
  const history = useQuery({
    queryKey: walksKeys.history(walk.id, point.id),
    queryFn: () => fetchPointHistory(walk.id, point.id),
  });
  const items = history.data?.items ?? [];
  const pair = defaultComparePair(items);
  const [left, setLeft] = useState<string | null>(null);
  const [right, setRight] = useState<string | null>(null);
  const [mode, setMode] = useState<'side' | 'slider'>('side');
  const [split, setSplit] = useState(50);
  const [view, setView] = useState<PanoramaView>({ yaw: 0, pitch: 0 });
  const a = items.find((i) => i.walk_id === (left ?? pair?.[0]));
  const b = items.find((i) => i.walk_id === (right ?? pair?.[1]));
  if (history.isLoading) return <Loader2 className="mx-auto h-5 w-5 animate-spin text-content-tertiary" aria-hidden />;
  if (!pair || !a || !b) {
    return (
      <p className="text-sm text-content-secondary">
        {t('photoArchive.walks.compare_needs_two', { defaultValue: 'Repeat this walk on another date to compare this point.' })}
      </p>
    );
  }
  const captured = items.filter((i) => i.point.photo);
  const pick = (value: string | undefined, set: (v: string) => void) => (
    <select value={value} onChange={(e) => set(e.target.value)} className="h-9 rounded-lg border border-border bg-surface-primary px-2 text-sm">
      {captured.map((i) => (
        <option key={i.walk_id} value={i.walk_id}>
          {i.walk_date} · {i.walk_title}
        </option>
      ))}
    </select>
  );
  const viewer = (item: typeof a) => (
    <Panorama360Viewer
      embedded
      imageUrl={panoUrl(item.point.photo) ?? ''}
      label={`${item.walk_date} · ${point.station}`}
      view={view}
      onViewChange={setView}
    />
  );
  return (
    <div className="space-y-2" data-testid="site-walk-compare">
      <div className="flex flex-wrap items-center gap-2">
        {pick(a.walk_id, setLeft)}
        {pick(b.walk_id, setRight)}
        <Button size="sm" variant="ghost" onClick={() => setMode(mode === 'side' ? 'slider' : 'side')}>
          {mode === 'side' ? <SplitSquareHorizontal className="h-4 w-4" aria-hidden /> : <Columns2 className="h-4 w-4" aria-hidden />}
          {mode === 'side'
            ? t('photoArchive.walks.compare_slider', { defaultValue: 'Slider' })
            : t('photoArchive.walks.compare_side', { defaultValue: 'Side by side' })}
        </Button>
      </div>
      <Suspense fallback={<Loader2 className="mx-auto h-5 w-5 animate-spin" aria-hidden />}>
        {mode === 'side' ? (
          <div className="grid h-[22rem] grid-cols-1 gap-2 md:grid-cols-2">
            {viewer(a)}
            {viewer(b)}
          </div>
        ) : (
          <div className="space-y-1">
            <div className="relative h-[22rem]">
              <div className="absolute inset-0">{viewer(a)}</div>
              <div className="absolute inset-0" style={{ clipPath: `inset(0 0 0 ${split}%)` }}>
                {viewer(b)}
              </div>
            </div>
            <input
              type="range"
              min={0}
              max={100}
              value={split}
              onChange={(e) => setSplit(Number(e.target.value))}
              className="w-full"
              aria-label={t('photoArchive.walks.compare_slider', { defaultValue: 'Slider' })}
            />
          </div>
        )}
      </Suspense>
    </div>
  );
}

function PointPanel({ walk, point, onSelect }: { walk: SiteWalk; point: WalkPoint; onSelect: (id: string) => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [view, setView] = useState<PanoramaView>({ yaw: 0, pitch: 0 });
  const [issueKind, setIssueKind] = useState<IssueKind>('punch');
  const [issueTitle, setIssueTitle] = useState('');
  const [heading, setHeading] = useState(point.heading_deg == null ? '' : String(Math.round(point.heading_deg)));
  const [comparing, setComparing] = useState(false);
  useEffect(() => setHeading(point.heading_deg == null ? '' : String(Math.round(point.heading_deg))), [point.id, point.heading_deg]);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: walksKeys.walk(walk.id) });
    qc.invalidateQueries({ queryKey: walksKeys.validation(walk.id) });
  };
  const fail = (e: unknown) => addToast({ type: 'error', title: t('photoArchive.walks.action_failed', { defaultValue: 'That did not work' }), message: getErrorMessage(e) });

  const capture = useMutation({
    mutationFn: (file: File) => capturePoint(walk.id, point.id, file, { headingDeg: heading === '' ? null : Number(heading) }),
    onSuccess: refresh,
    onError: fail,
  });
  const saveHeading = useMutation({
    mutationFn: () => patchPoint(walk.id, point.id, { heading_deg: heading === '' ? null : Number(heading) }),
    onSuccess: refresh,
    onError: fail,
  });
  const issue = useMutation({
    mutationFn: () => raiseIssue(walk.id, point.id, issueKind, { title: issueTitle.trim(), view }),
    onSuccess: () => {
      setIssueTitle('');
      addToast({ type: 'success', title: t('photoArchive.walks.issue_created', { defaultValue: 'Issue created with this photo and view' }) });
      refresh();
    },
    onError: fail,
  });
  const pin = useMutation({
    mutationFn: () => pinPoint(walk.id, point.id, view),
    onSuccess: () => {
      addToast({ type: 'success', title: t('photoArchive.walks.pin_created', { defaultValue: 'Pin dropped on the sheet' }) });
      refresh();
    },
    onError: fail,
  });
  const remove = useMutation({ mutationFn: () => deletePoint(walk.id, point.id), onSuccess: refresh, onError: fail });

  const onFile = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) capture.mutate(file);
    e.target.value = '';
  };
  const url = panoUrl(point.photo);
  const hotspots = useMemo(
    () =>
      viewerHotspots(
        point.hotspots,
        (h) =>
          h.role === 'next'
            ? t('photoArchive.walks.to_next', { defaultValue: 'Next: {{station}}', station: h.station })
            : t('photoArchive.walks.to_previous', { defaultValue: 'Back: {{station}}', station: h.station }),
        onSelect,
      ),
    [point.hotspots, onSelect, t],
  );

  return (
    <Card className="space-y-3 p-4" data-testid="site-walk-point-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-content-primary">
          {point.station}
          {point.captured_at && (
            <span className="ml-2 text-xs font-normal text-content-tertiary">
              <DateDisplay value={point.captured_at} />
            </span>
          )}
        </h2>
        <div className="flex flex-wrap gap-2">
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-oe-blue px-3 py-1.5 text-sm font-medium text-content-inverse">
            {capture.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <Camera className="h-4 w-4" aria-hidden />}
            {point.photo
              ? t('photoArchive.walks.recapture', { defaultValue: 'Replace 360 photo' })
              : t('photoArchive.walks.capture', { defaultValue: 'Capture 360 photo' })}
            <input type="file" accept="image/*" capture="environment" className="sr-only" onChange={onFile} data-testid="site-walk-capture" />
          </label>
          <Button size="sm" variant="ghost" onClick={() => remove.mutate()} aria-label={t('photoArchive.walks.delete_point', { defaultValue: 'Delete point' })}>
            <Trash2 className="h-4 w-4" aria-hidden />
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        <Input
          type="number"
          label={t('photoArchive.walks.heading_label', { defaultValue: 'Heading of the image centre (degrees from sheet up)' })}
          value={heading}
          min={0}
          max={359}
          onChange={(e) => setHeading(e.target.value)}
          className="w-28"
        />
        <Button size="sm" variant="secondary" onClick={() => saveHeading.mutate()} disabled={saveHeading.isPending}>
          {t('photoArchive.walks.save_heading', { defaultValue: 'Save heading' })}
        </Button>
      </div>

      {url ? (
        <>
          <div className="h-[22rem]">
            <Suspense fallback={<Loader2 className="mx-auto h-5 w-5 animate-spin" aria-hidden />}>
              <Panorama360Viewer
                key={point.id}
                embedded
                imageUrl={url}
                label={`${walk.title} · ${point.station}`}
                initialView={{ yaw: 0, pitch: 0 }}
                onViewChange={setView}
                hotspots={hotspots}
                actions={
                  <Button size="sm" variant="ghost" onClick={() => setComparing((v) => !v)} className="text-content-inverse">
                    <Columns2 className="h-4 w-4" aria-hidden />
                    {t('photoArchive.walks.compare', { defaultValue: 'Compare dates' })}
                  </Button>
                }
              />
            </Suspense>
          </div>
          {!point.photo?.is_panorama && (
            <p className="text-xs text-semantic-warning">
              {t('photoArchive.walks.not_panorama', { defaultValue: 'This photo was not detected as a 360 panorama.' })}
            </p>
          )}
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-border-light p-3">
            <label className="flex flex-col gap-1 text-sm text-content-secondary">
              {t('photoArchive.walks.issue_kind', { defaultValue: 'Issue type' })}
              <select value={issueKind} onChange={(e) => setIssueKind(e.target.value as IssueKind)} className="h-10 rounded-lg border border-border bg-surface-primary px-2 text-sm text-content-primary">
                {ISSUE_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {t(`photoArchive.walks.kind.${k}`, { defaultValue: k })}
                  </option>
                ))}
              </select>
            </label>
            <div className="min-w-[12rem] flex-1">
              <Input
                label={t('photoArchive.walks.issue_title', { defaultValue: 'What is wrong here?' })}
                value={issueTitle}
                onChange={(e) => setIssueTitle(e.target.value)}
                maxLength={255}
              />
            </div>
            <Button variant="primary" onClick={() => issue.mutate()} disabled={!issueTitle.trim() || issue.isPending} data-testid="site-walk-raise-issue">
              <Crosshair className="h-4 w-4" aria-hidden />
              {t('photoArchive.walks.raise_issue', { defaultValue: 'Create issue in this direction' })}
            </Button>
            <DraftInstructionButton projectId={walk.project_id} walkPointIds={[point.id]} size="md" />
            {walk.document_id && (
              <Button variant="secondary" onClick={() => pin.mutate()} disabled={pin.isPending}>
                <MapPin className="h-4 w-4" aria-hidden />
                {t('photoArchive.walks.drop_pin', { defaultValue: 'Drop plan pin' })}
              </Button>
            )}
          </div>
          {point.issues.length > 0 && (
            <ul className="flex flex-wrap gap-1">
              {point.issues.map((i) => (
                <li key={i.id}>
                  <Badge variant="warning" size="sm">
                    {t(`photoArchive.walks.kind.${i.kind}`, { defaultValue: i.kind })}
                  </Badge>
                </li>
              ))}
            </ul>
          )}
          {comparing && <ComparePanel walk={walk} point={point} />}
        </>
      ) : (
        <EmptyState
          icon={<Camera className="h-8 w-8" />}
          title={t('photoArchive.walks.no_photo_title', { defaultValue: 'No photo at this point yet' })}
          description={t('photoArchive.walks.no_photo_body', {
            defaultValue: 'Stand at the point, face the heading arrow and capture a 360 photo with a phone or a 360 camera.',
          })}
        />
      )}
    </Card>
  );
}

function FeedBox({ walk }: { walk: SiteWalk }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [kind, setKind] = useState<(typeof FEED_KINDS)[number]>('diary');
  const [target, setTarget] = useState('');
  const feed = useMutation({
    mutationFn: () => feedWalk(walk.id, kind, target.trim()),
    onSuccess: (r) =>
      addToast({ type: 'success', title: t('photoArchive.walks.linked', { defaultValue: '{{count}} photos linked', count: r.linked }) }),
    onError: (e) => addToast({ type: 'error', title: t('photoArchive.walks.action_failed', { defaultValue: 'That did not work' }), message: getErrorMessage(e) }),
  });
  return (
    <Card className="space-y-2 p-4">
      <h3 className="text-sm font-semibold text-content-primary">{t('photoArchive.walks.feed_title', { defaultValue: 'Use as evidence' })}</h3>
      <div className="flex flex-wrap items-end gap-2">
        <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} className="h-10 rounded-lg border border-border bg-surface-primary px-2 text-sm">
          {FEED_KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`photoArchive.walks.feed.${k}`, { defaultValue: k })}
            </option>
          ))}
        </select>
        <div className="min-w-[12rem] flex-1">
          <Input
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            placeholder={t('photoArchive.walks.feed_target', { defaultValue: 'Record ID' })}
            aria-label={t('photoArchive.walks.feed_target', { defaultValue: 'Record ID' })}
          />
        </div>
        <Button variant="secondary" onClick={() => feed.mutate()} disabled={!target.trim() || feed.isPending}>
          <Link2 className="h-4 w-4" aria-hidden />
          {t('photoArchive.walks.feed_link', { defaultValue: 'Link captured photos' })}
        </Button>
      </div>
    </Card>
  );
}

export function SiteWalkPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { walkId = '' } = useParams();
  const [selected, setSelected] = useState<string | null>(null);
  const [placing, setPlacing] = useState(false);
  const [repeatDate, setRepeatDate] = useState(todayIso());
  const walk = useQuery({ queryKey: walksKeys.walk(walkId), queryFn: () => fetchWalk(walkId), enabled: Boolean(walkId) });
  const validation = useQuery({ queryKey: walksKeys.validation(walkId), queryFn: () => fetchWalkValidation(walkId), enabled: Boolean(walkId) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: walksKeys.walk(walkId) });
    qc.invalidateQueries({ queryKey: walksKeys.validation(walkId) });
  };
  const fail = (e: unknown) => addToast({ type: 'error', title: t('photoArchive.walks.action_failed', { defaultValue: 'That did not work' }), message: getErrorMessage(e) });
  const place = useMutation({
    mutationFn: (at: { x: number; y: number }) => addPoint(walkId, at),
    onSuccess: (p) => {
      setSelected(p.id);
      refresh();
    },
    onError: fail,
  });
  const complete = useMutation({ mutationFn: () => completeWalk(walkId), onSuccess: refresh, onError: fail });
  const repeat = useMutation({
    mutationFn: () => repeatWalk(walkId, repeatDate),
    onSuccess: (w) => navigate(`/photos/walks/${w.id}`),
    onError: fail,
  });

  const data = walk.data;
  const point = data?.points.find((p) => p.id === selected) ?? data?.points[0] ?? null;

  return (
    <div className="space-y-5 animate-fade-in">
      <PageHeader
        srTitle={data?.title || t('photoArchive.walks.page_title', { defaultValue: 'Site walk' })}
        subtitle={data ? `${data.walk_date} · ${data.captured_count}/${data.point_count}` : undefined}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Link to="/photos?view=walks" className="inline-flex items-center gap-1 text-sm text-oe-blue hover:underline">
              <ArrowLeft className="h-4 w-4" aria-hidden />
              {t('photoArchive.walks.back', { defaultValue: 'All walks' })}
            </Link>
            {data && data.status !== 'completed' && (
              <Button size="sm" variant="secondary" onClick={() => complete.mutate()} disabled={complete.isPending}>
                <CheckCircle2 className="h-4 w-4" aria-hidden />
                {t('photoArchive.walks.complete', { defaultValue: 'Complete walk' })}
              </Button>
            )}
            <input
              type="date"
              value={repeatDate}
              onChange={(e) => setRepeatDate(e.target.value)}
              className="h-8 rounded-lg border border-border bg-surface-primary px-2 text-sm"
              aria-label={t('photoArchive.walks.repeat_date', { defaultValue: 'Date of the repeat walk' })}
            />
            <Button size="sm" variant="secondary" onClick={() => repeat.mutate()} disabled={repeat.isPending || !repeatDate}>
              <Repeat className="h-4 w-4" aria-hidden />
              {t('photoArchive.walks.repeat', { defaultValue: 'Repeat route' })}
            </Button>
          </div>
        }
      />
      {walk.isLoading ? (
        <Loader2 className="mx-auto h-6 w-6 animate-spin text-content-tertiary" aria-hidden />
      ) : walk.isError || !data ? (
        <ErrorState title={t('photoArchive.walks.load_failed', { defaultValue: 'Could not load the walk' })} hint={getErrorMessage(walk.error)} onRetry={() => walk.refetch()} />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant={placing ? 'primary' : 'secondary'} onClick={() => setPlacing((v) => !v)} data-testid="site-walk-place">
                <Crosshair className="h-4 w-4" aria-hidden />
                {placing
                  ? t('photoArchive.walks.placing', { defaultValue: 'Click the sheet to add points' })
                  : t('photoArchive.walks.add_points', { defaultValue: 'Add points' })}
              </Button>
              {point && (
                <Button size="sm" variant="ghost" onClick={() => setSelected(nextPointId(data.points, point.id))}>
                  {t('photoArchive.walks.next_point', { defaultValue: 'Next point' })}
                </Button>
              )}
              <Badge variant="neutral" size="sm">
                {t(`photoArchive.walks.status.${data.status}`, { defaultValue: data.status })}
              </Badge>
            </div>
            <PlanBoard walk={data} selectedId={point?.id ?? null} placing={placing} onSelect={setSelected} onPlace={(x, y) => place.mutate({ x, y })} />
            {(validation.data?.findings ?? []).length > 0 && (
              <Card className="space-y-1 p-3">
                <h3 className="text-sm font-semibold text-content-primary">{t('photoArchive.walks.checks', { defaultValue: 'Checks' })}</h3>
                <ul className="space-y-0.5 text-xs">
                  {validation.data!.findings.slice(0, 12).map((f) => (
                    <li key={`${f.rule_id}-${f.element_ref}`} className={f.severity === 'error' ? 'text-semantic-error' : 'text-content-secondary'}>
                      {f.message}
                    </li>
                  ))}
                </ul>
              </Card>
            )}
            <FeedBox walk={data} />
          </div>
          {point ? (
            <PointPanel walk={data} point={point} onSelect={setSelected} />
          ) : (
            <EmptyState
              icon={<MapPin className="h-8 w-8" />}
              title={t('photoArchive.walks.no_points_title', { defaultValue: 'No capture points yet' })}
              description={t('photoArchive.walks.no_points_body', { defaultValue: 'Switch on "Add points" and click the sheet along the route.' })}
            />
          )}
        </div>
      )}
    </div>
  );
}

export default SiteWalkPage;
