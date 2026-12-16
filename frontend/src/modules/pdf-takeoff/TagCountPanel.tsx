// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Count by text tag: count plant, fixture or device codes on the drawing,
 * read the schedule (a page of the PDF or a spreadsheet) and flag every code
 * whose count differs. Stored counts arrive as suggestions the estimator
 * accepts before they reach a bill.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Hash, Loader2, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { takeoffApi, type TagCountsResult } from '@/features/takeoff/api';
import { mismatches, parsePageList, statusTone, type StatusTone } from './tagCounts';

const TONE_CLASS: Record<StatusTone, string> = {
  ok: 'bg-semantic-success-bg text-semantic-success',
  warn: 'bg-semantic-warning-bg text-semantic-warning',
  error: 'bg-semantic-error-bg text-semantic-error',
  muted: 'bg-surface-secondary text-content-tertiary',
};

export interface TagCountPanelProps {
  open: boolean;
  onClose: () => void;
  documentId: string;
  page: number;
  pageCount: number;
  /** Called after a run that stored proposals, so the canvas can show them. */
  onStored: (result: TagCountsResult) => void;
}

export function TagCountPanel(p: TagCountPanelProps) {
  const { t } = useTranslation();
  const [pattern, setPattern] = useState('');
  const [regex, setRegex] = useState(false);
  const [pagesText, setPagesText] = useState('');
  const [schedulePage, setSchedulePage] = useState('');
  const [scheduleFile, setScheduleFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<TagCountsResult | null>(null);

  if (!p.open) return null;

  const run = async (persist: boolean) => {
    const pages = parsePageList(pagesText, Math.max(1, p.pageCount));
    const sp = schedulePage.trim() ? Number(schedulePage) : null;
    if (pages === null || (sp !== null && (!Number.isInteger(sp) || sp < 1 || sp > p.pageCount))) {
      setError(t('takeoff_viewer.tag_count.bad_pages', { defaultValue: 'Enter pages like 1, 3-5' }));
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await takeoffApi.tagCounts(p.documentId, {
        pattern,
        regex,
        pages,
        schedulePage: sp,
        scheduleFile,
        persist,
      });
      setResult(res);
      if (persist) p.onStored(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const diffs = result ? mismatches(result.reconciliation) : [];

  return (
    <aside
      className="fixed right-3 top-16 bottom-3 z-40 flex w-[26rem] max-w-[95vw] flex-col rounded-lg border border-border bg-surface-elevated shadow-xl"
      aria-label={t('takeoff_viewer.tag_count.title', { defaultValue: 'Count by tag' })}
      data-testid="tag-count-panel"
    >
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Hash size={16} className="text-semantic-success" aria-hidden />
        <h2 className="min-w-0 flex-1 truncate text-sm font-semibold">
          {t('takeoff_viewer.tag_count.title', { defaultValue: 'Count by tag' })}
        </h2>
        <button type="button" onClick={p.onClose} className="rounded p-1 text-content-tertiary hover:bg-surface-secondary" aria-label={t('common.close', { defaultValue: 'Close' })}>
          <X size={15} />
        </button>
      </header>

      <div className="space-y-2 border-b border-border px-3 py-2 text-xs">
        <label className="block font-semibold text-content-tertiary">
          {t('takeoff_viewer.tag_count.pattern', { defaultValue: 'Tag' })}
          <input
            value={pattern}
            onChange={(e) => setPattern(e.target.value)}
            placeholder={t('takeoff_viewer.tag_count.pattern_hint', { defaultValue: 'e.g. AC-3; empty counts the schedule codes' })}
            className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm font-normal"
            data-testid="tag-count-pattern"
          />
        </label>
        <label className="flex items-center gap-1.5 text-content-secondary">
          <input type="checkbox" checked={regex} onChange={(e) => setRegex(e.target.checked)} />
          {t('takeoff_viewer.tag_count.regex', { defaultValue: 'Regular expression' })}
        </label>
        <div className="flex gap-2">
          <label className="flex-1 font-semibold text-content-tertiary">
            {t('takeoff_viewer.tag_count.pages', { defaultValue: 'Pages (empty = all)' })}
            <input
              value={pagesText}
              onChange={(e) => setPagesText(e.target.value)}
              placeholder={String(p.page)}
              className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm font-normal"
            />
          </label>
          <label className="w-28 font-semibold text-content-tertiary">
            {t('takeoff_viewer.tag_count.schedule_page', { defaultValue: 'Schedule page' })}
            <input
              value={schedulePage}
              onChange={(e) => setSchedulePage(e.target.value)}
              inputMode="numeric"
              className="mt-0.5 w-full rounded border border-border bg-surface-primary px-2 py-1 text-sm font-normal"
              data-testid="tag-count-schedule-page"
            />
          </label>
        </div>
        <label className="block font-semibold text-content-tertiary">
          {t('takeoff_viewer.tag_count.schedule_file', { defaultValue: 'Or schedule file (.xlsx, .csv)' })}
          <input
            type="file"
            accept=".xlsx,.csv"
            onChange={(e) => setScheduleFile(e.target.files?.[0] ?? null)}
            className="mt-0.5 block w-full text-xs font-normal"
          />
        </label>
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" disabled={busy || !p.documentId} onClick={() => void run(false)} data-testid="tag-count-run">
            {busy ? <Loader2 size={14} className="animate-spin" /> : null}
            {t('takeoff_viewer.tag_count.run', { defaultValue: 'Count' })}
          </Button>
          <Button size="sm" variant="primary" disabled={busy || !p.documentId || !result || result.total === 0} onClick={() => void run(true)} data-testid="tag-count-store">
            {t('takeoff_viewer.tag_count.store', { defaultValue: 'Add as suggested counts' })}
          </Button>
        </div>
        {error && <p className="text-semantic-error" role="alert">{error}</p>}
      </div>

      {result && (
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2 text-xs">
          <p className="mb-1 text-content-secondary">
            {t('takeoff_viewer.tag_count.summary', {
              defaultValue: 'Tags: {{total}}, codes: {{codes}}, pages: {{pages}}',
              total: result.total,
              codes: result.tags.length,
              pages: result.pages_searched.length,
            })}
          </p>
          {result.truncated && (
            <p className="mb-1 text-semantic-warning">
              {t('takeoff_viewer.tag_count.truncated', { defaultValue: 'Stopped early on a large set: narrow the pages to finish.' })}
            </p>
          )}
          {result.reconciliation.length > 0 ? (
            <>
              <p className="mb-1 font-semibold">
                {diffs.length === 0
                  ? t('takeoff_viewer.tag_count.all_match', { defaultValue: 'Drawing matches the schedule' })
                  : t('takeoff_viewer.tag_count.diffs', { defaultValue: 'Codes that differ from the schedule: {{n}}', n: diffs.length })}
              </p>
              <table className="w-full" data-testid="tag-count-reconcile">
                <thead className="text-content-tertiary">
                  <tr>
                    <th className="text-left">{t('takeoff_viewer.tag_count.code', { defaultValue: 'Code' })}</th>
                    <th className="text-right">{t('takeoff_viewer.tag_count.drawing', { defaultValue: 'Drawing' })}</th>
                    <th className="text-right">{t('takeoff_viewer.tag_count.schedule', { defaultValue: 'Schedule' })}</th>
                    <th className="text-right">{t('takeoff_viewer.tag_count.status', { defaultValue: 'Status' })}</th>
                  </tr>
                </thead>
                <tbody>
                  {result.reconciliation.map((r) => (
                    <tr key={r.code} title={r.description}>
                      <td className="py-0.5 font-medium">{r.code}</td>
                      <td className="text-right tabular-nums">{r.drawing_count}</td>
                      <td className="text-right tabular-nums">{r.schedule_quantity ?? '-'}</td>
                      <td className="text-right">
                        <span className={`rounded-full px-1.5 py-0.5 text-2xs ${TONE_CLASS[statusTone(r.status)]}`}>
                          {t(`takeoff_viewer.tag_count.status_${r.status}`, { defaultValue: r.status })}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : (
            <ul className="divide-y divide-border">
              {result.tags.map((tag) => (
                <li key={tag.tag} className="flex justify-between py-0.5">
                  <span className="font-medium">{tag.tag}</span>
                  <span className="tabular-nums">{tag.count}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </aside>
  );
}
