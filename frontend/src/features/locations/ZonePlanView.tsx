// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Plan view of progress by zone: each zone outline on its sheet, coloured by status or by planned vs
 * actual, with a legend. Lasso or click zones to record progress on them; draw a zone's outline by
 * clicking its corners. The sheet is the PDF drawing page from the CDE, rendered underneath;
 * coordinates are normalised to that page (0 to 1).
 */

import { useMemo, useRef, useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { Button, EmptyState, TabBar } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { fetchPlanRoomDrawings } from '@/features/plan-room/api';
import { updateLocation, type Point, type ProjectLocation, type ZoneSummaryRow } from './api';
import { LocationPicker } from './LocationPicker';
import { MarkZoneDialog } from './MarkZoneDialog';
import { SheetBackground } from './SheetBackground';
import { StatusLegend, PlanLegend, statusLabel } from './legends';
import { PLAN_HEX, SELECT_HEX, ZONE_STATUS_HEX, centroid, zonesInLasso } from './zoneMath';

const W = 1000;

type Tool = 'select' | 'lasso' | 'draw';
type Colouring = 'status' | 'plan';

function planColour(row: ZoneSummaryRow | undefined): string {
  if (!row || row.planned_pct == null) return PLAN_HEX.no_plan;
  return row.behind_plan ? PLAN_HEX.behind : PLAN_HEX.on_plan;
}

export function ZonePlanView({
  projectId,
  locations,
  rows,
}: {
  projectId: string;
  locations: ProjectLocation[];
  rows: ZoneSummaryRow[];
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const svgRef = useRef<SVGSVGElement>(null);
  const [tool, setTool] = useState<Tool>('select');
  const [colouring, setColouring] = useState<Colouring>('status');
  const [selected, setSelected] = useState<string[]>([]);
  const [lasso, setLasso] = useState<Point[]>([]);
  const [draft, setDraft] = useState<Point[]>([]);
  const [drawFor, setDrawFor] = useState<string | null>(null);
  const [markOpen, setMarkOpen] = useState(false);

  const drawings = useQuery({
    queryKey: ['plan-room', 'drawings', projectId],
    queryFn: () => fetchPlanRoomDrawings(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const usedSheet = locations.find((l) => l.polygon && l.polygon.length >= 3 && l.sheet_document_id);
  const [docId, setDocId] = useState<string | null>(null);
  const [page, setPage] = useState<number | null>(null);
  const activeDoc = docId ?? usedSheet?.sheet_document_id ?? drawings.data?.[0]?.id ?? '';
  const activePage = page ?? (docId == null ? usedSheet?.sheet_page ?? 1 : 1);
  const [pageCount, setPageCount] = useState(1);
  const [aspect, setAspect] = useState(0.7);
  const H = Math.round(W * (activeDoc ? aspect : 0.7));
  const docOptions = useMemo(() => {
    const opts = new Map((drawings.data ?? []).map((d) => [d.id, d.drawing_number || d.filename]));
    for (const l of locations) {
      if (l.sheet_document_id && !opts.has(l.sheet_document_id)) opts.set(l.sheet_document_id, l.sheet_document_id.slice(0, 8));
    }
    return [...opts.entries()];
  }, [drawings.data, locations]);
  const shapes = locations.filter(
    (l) =>
      l.polygon &&
      l.polygon.length >= 3 &&
      (l.sheet_document_id ?? '') === activeDoc &&
      (l.sheet_page ?? 1) === activePage,
  );
  const rowBy = useMemo(() => new Map(rows.map((r) => [r.location_id, r])), [rows]);

  const toSheet = (e: PointerEvent<SVGSVGElement>): Point => {
    const box = svgRef.current!.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    const y = Math.min(1, Math.max(0, (e.clientY - box.top) / box.height));
    return [Number(x.toFixed(4)), Number(y.toFixed(4))];
  };

  const onDown = (e: PointerEvent<SVGSVGElement>) => {
    if (tool === 'lasso') {
      (e.target as Element).setPointerCapture?.(e.pointerId);
      setLasso([toSheet(e)]);
    } else if (tool === 'draw' && drawFor) {
      setDraft((d) => [...d, toSheet(e)]);
    }
  };
  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    if (tool === 'lasso' && lasso.length) setLasso((l) => [...l, toSheet(e)]);
  };
  const onUp = () => {
    if (tool !== 'lasso' || lasso.length === 0) return;
    const hit = zonesInLasso(lasso, shapes);
    setSelected((s) => [...new Set([...s, ...hit])]);
    setLasso([]);
  };

  const saveOutline = async () => {
    if (!drawFor || draft.length < 3) return;
    try {
      await updateLocation(drawFor, {
        polygon: draft,
        sheet_document_id: activeDoc || null,
        sheet_page: activeDoc ? activePage : null,
      });
      await queryClient.invalidateQueries({ queryKey: ['locations', projectId] });
      setDraft([]);
      setTool('select');
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.outline_failed', { defaultValue: 'Could not save the outline' }),
        message: err instanceof Error ? err.message : '',
      });
    }
  };

  const pts = (p: Point[]) => p.map(([x, y]) => `${x * W},${y * H}`).join(' ');

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <TabBar
          ariaLabel={t('locations.plan_tool', { defaultValue: 'Plan tool' })}
          variant="segmented"
          size="sm"
          activeId={tool}
          onChange={(next) => {
            setTool(next);
            setLasso([]);
          }}
          tabs={[
            { id: 'select', label: t('locations.tool_select', { defaultValue: 'Select' }) },
            { id: 'lasso', label: t('locations.tool_lasso', { defaultValue: 'Lasso' }) },
            { id: 'draw', label: t('locations.tool_draw', { defaultValue: 'Draw outline' }) },
          ]}
        />
        <TabBar
          ariaLabel={t('locations.plan_colouring', { defaultValue: 'Colour by' })}
          variant="segmented"
          size="sm"
          activeId={colouring}
          onChange={setColouring}
          tabs={[
            { id: 'status', label: t('locations.colour_status', { defaultValue: 'Status' }) },
            { id: 'plan', label: t('locations.colour_plan', { defaultValue: 'Planned vs actual' }) },
          ]}
        />
        <select
          className="oe-select max-w-[220px]"
          aria-label={t('locations.sheet', { defaultValue: 'Sheet' })}
          value={activeDoc}
          onChange={(e) => {
            setDocId(e.target.value);
            setPage(1);
          }}
        >
          <option value="">{t('locations.sheet_none', { defaultValue: 'No drawing (blank sheet)' })}</option>
          {docOptions.map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
        {activeDoc && pageCount > 1 && (
          <select
            className="oe-select"
            aria-label={t('locations.sheet_page', { defaultValue: 'Page' })}
            value={activePage}
            onChange={(e) => setPage(Number(e.target.value))}
          >
            {Array.from({ length: pageCount }, (_, k) => (
              <option key={k + 1} value={k + 1}>
                {k + 1}
              </option>
            ))}
          </select>
        )}
        <div className="ml-auto flex items-center gap-2">
          {selected.length > 0 && (
            <>
              <span className="text-xs text-content-secondary">
                {t('locations.selected_count', { defaultValue: '{{count}} selected', count: selected.length })}
              </span>
              <Button size="sm" variant="secondary" onClick={() => setSelected([])}>
                {t('locations.clear_selection', { defaultValue: 'Clear' })}
              </Button>
              <Button size="sm" onClick={() => setMarkOpen(true)}>
                {t('locations.mark_open', { defaultValue: 'Record progress' })}
              </Button>
            </>
          )}
        </div>
      </div>

      {tool === 'draw' && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border-light bg-surface-secondary/40 p-2">
          <div className="w-64">
            <LocationPicker
              projectId={projectId}
              value={drawFor}
              onChange={(id) => {
                setDrawFor(id);
                setDraft([]);
              }}
            />
          </div>
          <span className="text-2xs text-content-tertiary">
            {t('locations.draw_hint', { defaultValue: 'Click the corners of the zone on the sheet.' })}
          </span>
          <Button size="sm" variant="secondary" onClick={() => setDraft([])} disabled={!draft.length}>
            {t('locations.draw_reset', { defaultValue: 'Start over' })}
          </Button>
          <Button size="sm" onClick={() => void saveOutline()} disabled={!drawFor || draft.length < 3}>
            {t('locations.draw_save', { defaultValue: 'Save outline' })}
          </Button>
        </div>
      )}

      {shapes.length === 0 && tool !== 'draw' && !activeDoc ? (
        <EmptyState
          title={t('locations.plan_empty', { defaultValue: 'No zone outlines yet' })}
          description={t('locations.plan_empty_hint', {
            defaultValue: 'Use Draw outline to trace zones on the sheet, then colour them by progress.',
          })}
        />
      ) : (
        <div className="relative overflow-hidden rounded-lg border border-border-light bg-surface-secondary/30">
          {activeDoc && (
            <SheetBackground
              documentId={activeDoc}
              page={activePage}
              onAspect={setAspect}
              onPageCount={setPageCount}
            />
          )}
          <svg
            ref={svgRef}
            viewBox={`0 0 ${W} ${H}`}
            className={`relative block h-auto w-full touch-none select-none ${tool === 'select' ? '' : 'cursor-crosshair'}`}
            onPointerDown={onDown}
            onPointerMove={onMove}
            onPointerUp={onUp}
            role="img"
            aria-label={t('locations.plan_aria', { defaultValue: 'Zones on the sheet coloured by progress' })}
          >
            {shapes.map((l) => {
              const row = rowBy.get(l.id);
              const fill = colouring === 'status' ? ZONE_STATUS_HEX[row?.status ?? 'not_started'] : planColour(row);
              const [cx, cy] = centroid(l.polygon!);
              const isSel = selected.includes(l.id);
              return (
                <g
                  key={l.id}
                  onClick={() =>
                    tool === 'select' &&
                    setSelected((s) => (s.includes(l.id) ? s.filter((x) => x !== l.id) : [...s, l.id]))
                  }
                  className={tool === 'select' ? 'cursor-pointer' : undefined}
                >
                  <title>
                    {`${l.path} · ${l.name}: ${row?.actual_pct ?? 0}%${
                      row?.planned_pct != null ? ` / ${row.planned_pct}%` : ''
                    } · ${statusLabel(t, row?.status ?? 'not_started')}`}
                  </title>
                  <polygon
                    points={pts(l.polygon!)}
                    fill={fill}
                    fillOpacity={0.45}
                    stroke={isSel ? SELECT_HEX.selected : fill}
                    strokeWidth={isSel ? 4 : 2}
                  />
                  <text x={cx * W} y={cy * H} textAnchor="middle" fontSize={22} className="fill-content-primary font-semibold">
                    {l.code}
                  </text>
                  <text x={cx * W} y={cy * H + 24} textAnchor="middle" fontSize={18} className="fill-content-secondary">
                    {row?.actual_pct != null ? `${Math.round(row.actual_pct)}%` : '—'}
                  </text>
                </g>
              );
            })}
            {lasso.length > 1 && (
              <polygon points={pts(lasso)} fill={SELECT_HEX.tool} fillOpacity={0.08} stroke={SELECT_HEX.tool} strokeDasharray="6 4" />
            )}
            {draft.length > 0 && (
              <polyline points={pts([...draft, draft[0]!])} fill="none" stroke={SELECT_HEX.tool} strokeWidth={3} />
            )}
          </svg>
          <div className="absolute bottom-3 right-3">
            {colouring === 'status' ? <StatusLegend /> : <PlanLegend />}
          </div>
        </div>
      )}

      <MarkZoneDialog
        open={markOpen}
        onClose={() => {
          setMarkOpen(false);
          setSelected([]);
        }}
        projectId={projectId}
        locationIds={selected}
      />
    </div>
  );
}
