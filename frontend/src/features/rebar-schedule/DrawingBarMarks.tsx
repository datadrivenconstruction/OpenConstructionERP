// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Bar-mark callouts read from a converted drawing's text, shown as suggestions with a
 * confidence score. Nothing is saved here: Use fills the schedule form, the estimator adds the bar.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { ScanText } from 'lucide-react';
import { Button, Card, ConfidenceBadge } from '@/shared/ui';
import { fetchDrawings } from '@/features/dwg-takeoff/api';
import { fetchBarMarksFromDrawing, type BarMarkSuggestion } from './bbsApi';

export function DrawingBarMarks({ projectId, onUse }: { projectId: string; onUse: (s: BarMarkSuggestion) => void }) {
  const { t } = useTranslation();
  const [drawingId, setDrawingId] = useState('');
  const [requested, setRequested] = useState('');

  const drawingsQ = useQuery({ queryKey: ['rebar-bbs', 'drawings', projectId], queryFn: () => fetchDrawings(projectId) });
  const drawings = (drawingsQ.data ?? []).filter((d) => !d.status || d.status === 'ready');
  const marksQ = useQuery({
    queryKey: ['rebar-bbs', 'from-drawing', requested],
    queryFn: () => fetchBarMarksFromDrawing(requested),
    enabled: requested !== '',
  });
  const items = marksQ.data?.items ?? [];

  return (
    <Card padding="sm" data-testid="bbs-from-drawing">
      <h3 className="oe-card-title mb-1 flex items-center gap-1.5">
        <ScanText size={14} />
        {t('rebar_schedule.bbs_from_drawing', { defaultValue: 'Bar marks from a drawing' })}
      </h3>
      <p className="mb-3 text-xs text-content-tertiary">
        {t('rebar_schedule.bbs_from_drawing_hint', {
          defaultValue:
            'Callouts such as 12 T16-200 or 5 Ø12 L=3400 are read from the drawing text. Check each suggestion and press Use to fill the form, then add the bar.',
        })}
      </p>
      {drawingsQ.isSuccess && drawings.length === 0 ? (
        <p className="text-xs text-content-secondary">
          {t('rebar_schedule.bbs_no_drawings', {
            defaultValue: 'No converted drawings in this project yet. Upload one in DWG takeoff.',
          })}
        </p>
      ) : (
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex min-w-[16rem] flex-col gap-1 text-xs text-content-secondary">
            <span>{t('rebar_schedule.bbs_drawing', { defaultValue: 'Drawing' })}</span>
            <select className="oe-select" value={drawingId} onChange={(e) => setDrawingId(e.target.value)}>
              <option value="" />
              {drawings.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name || d.filename}
                </option>
              ))}
            </select>
          </label>
          <Button
            variant="secondary"
            size="sm"
            disabled={!drawingId || marksQ.isFetching}
            onClick={() => (drawingId === requested ? void marksQ.refetch() : setRequested(drawingId))}
          >
            {t('rebar_schedule.bbs_read_marks', { defaultValue: 'Read bar marks' })}
          </Button>
        </div>
      )}

      {marksQ.isSuccess && items.length === 0 && (
        <p className="mt-3 text-xs text-content-secondary">
          {t('rebar_schedule.bbs_no_marks', { defaultValue: 'No bar callouts found in the drawing text.' })}
        </p>
      )}
      {items.length > 0 && (
        <div className="mt-3 overflow-x-auto">
          <table className="oe-table-compact">
            <thead>
              <tr className="text-2xs uppercase text-content-tertiary">
                <th>{t('rebar_schedule.bbs_callout', { defaultValue: 'Callout' })}</th>
                <th>{t('rebar_schedule.bbs_bar_mark', { defaultValue: 'Bar mark' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_diameter', { defaultValue: 'Dia (mm)' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_count', { defaultValue: 'Bars' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_spacing', { defaultValue: 'Spacing (mm)' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_length', { defaultValue: 'Length (mm)' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_weight', { defaultValue: 'Weight (kg)' })}</th>
                <th className="text-end">{t('rebar_schedule.bbs_occurrences', { defaultValue: 'Times on drawing' })}</th>
                <th>{t('rebar_schedule.bbs_confidence', { defaultValue: 'Confidence' })}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((s) => (
                <tr key={s.text}>
                  <td className="font-mono" dir="ltr">{s.text}</td>
                  <td dir="ltr">{s.bar_mark ?? ''}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.diameter_mm}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.count ?? ''}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.spacing_mm ?? ''}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.length_mm ?? ''}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.weight_kg ?? ''}</td>
                  <td className="text-end tabular-nums" dir="ltr">{s.occurrences}</td>
                  <td>
                    <ConfidenceBadge score={s.confidence} showScore size="sm" />
                  </td>
                  <td className="text-end">
                    <Button variant="ghost" size="sm" onClick={() => onUse(s)}>
                      {t('rebar_schedule.bbs_use', { defaultValue: 'Use' })}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
