// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The expected sheet set of one design package: every sheet the package must
// contain, coloured by what the CDE holds for it, with the headline "10 of 12,
// missing 011, 012". The verdict is the server's; this screen only edits the
// list (add, generate from a range, import a file) and exports what is missing.

import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';

import { Button } from '@/shared/ui/Button';

import {
  addSheet,
  deleteSheet,
  designKeys,
  downloadMissingSheets,
  generateSheets,
  getPackageSheets,
  getReleaseCompleteness,
  importSheets,
  type CompletenessState,
  type CompletenessSummary,
  type Deliverable,
  type SheetResult,
} from './api';
import { PanelHeader, SUITABILITY_OPTIONS, ToneBadge, WriteButton, type DesignContext } from './DesignBits';
import { FormDialog, flag, str, type FieldSpec } from './FormDialog';
import { refusalText, useDesignAction } from './hooks';
import { ui, type TFn } from './labels';
import type { UiKey } from './text';

type Filter = 'all' | 'missing' | 'wrong_status' | 'late' | 'ok';
const FILTERS: Filter[] = ['all', 'missing', 'wrong_status', 'late', 'ok'];
const FILTER_LABEL: Record<Filter, UiKey> = {
  all: 'design.ui.sheets.filter_all',
  missing: 'design.ui.sheets.state.missing',
  wrong_status: 'design.ui.sheets.state.wrong_status',
  late: 'design.ui.sheets.late',
  ok: 'design.ui.sheets.state.ok',
};

const STATE_LABEL: Record<SheetResult['state'], UiKey> = {
  ok: 'design.ui.sheets.state.ok',
  missing: 'design.ui.sheets.state.missing',
  wrong_status: 'design.ui.sheets.state.wrong_status',
};
const VERDICT_LABEL: Record<Exclude<CompletenessState, 'no_plan'>, UiKey> = {
  complete: 'design.ui.sheets.verdict.complete',
  incomplete: 'design.ui.sheets.verdict.incomplete',
  waived: 'design.ui.sheets.waived',
};

const TILE: Record<SheetResult['state'], string> = {
  ok: 'border-green-300 bg-green-50 text-green-900 dark:border-green-700 dark:bg-green-950 dark:text-green-100',
  missing: 'border-red-300 bg-red-50 text-red-900 dark:border-red-700 dark:bg-red-950 dark:text-red-100',
  wrong_status: 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100',
};

export const COMPLETENESS_TONE: Record<CompletenessState, 'success' | 'warning' | 'neutral'> = {
  complete: 'success',
  incomplete: 'warning',
  no_plan: 'neutral',
  waived: 'neutral',
};

/** "10 of 12, missing 011, 012", or the state when there is nothing to count. */
export function completenessHeadline(t: TFn, v: Partial<CompletenessSummary> | undefined): string {
  if (!v || !v.state || v.state === 'no_plan') return ui(t, 'design.ui.sheets.no_plan');
  if (v.state === 'waived') return ui(t, 'design.ui.sheets.waived');
  const base = ui(t, 'design.ui.sheets.count', { present: v.present ?? 0, expected: v.expected ?? 0 });
  const missing = v.missing ?? [];
  if (missing.length) return ui(t, 'design.ui.sheets.headline_missing', { base, codes: shortList(missing) });
  const wrong = v.wrong_status ?? [];
  if (wrong.length) return ui(t, 'design.ui.sheets.headline_wrong', { base, codes: shortList(wrong) });
  return base;
}

function shortList(codes: string[], limit = 8): string {
  return codes.length > limit ? `${codes.slice(0, limit).join(', ')} +${codes.length - limit}` : codes.join(', ');
}

/** The small badge in the schedule row: the same headline, coloured by the verdict. */
export function CompletenessBadge({ t, line }: { t: TFn; line: Deliverable }) {
  const v = line.completeness;
  const state = (v?.state ?? line.completeness_state ?? 'no_plan') as CompletenessState;
  if (state === 'no_plan' && !v?.derived) return null;
  return (
    <ToneBadge tone={COMPLETENESS_TONE[state]} testId="completeness-badge">
      {completenessHeadline(t, v)}
    </ToneBadge>
  );
}

/** In the release list: whether the packages this release covers are complete. */
export function ReleaseCompletenessBadge({ projectId, releaseId }: { projectId: string; releaseId: string }) {
  const { t: rawT } = useTranslation();
  const t = rawT as TFn;
  const { data } = useQuery({
    queryKey: designKeys.list(projectId, `release-completeness-${releaseId}`),
    queryFn: () => getReleaseCompleteness(projectId, releaseId),
  });
  if (!data || data.mode === 'off' || data.packages.length === 0) return null;
  if (data.incomplete.length === 0) {
    return (
      <ToneBadge tone="success" testId="release-completeness-badge">
        {ui(t, 'design.ui.sheets.verdict.complete')}
      </ToneBadge>
    );
  }
  return (
    <ToneBadge tone="warning" testId="release-completeness-badge">
      {ui(t, 'design.ui.issue.incomplete', { codes: data.incomplete.map((p) => p.code).join(', ') })}
    </ToneBadge>
  );
}

/** In the issue dialog: the packages this release would ship short, and whether that blocks it. */
export function ReleaseCompletenessNote({ projectId, releaseId }: { projectId: string; releaseId: string }) {
  const { t: rawT } = useTranslation();
  const t = rawT as TFn;
  const { data } = useQuery({
    queryKey: designKeys.list(projectId, `release-completeness-${releaseId}`),
    queryFn: () => getReleaseCompleteness(projectId, releaseId),
  });
  if (!data || data.mode === 'off' || data.incomplete.length === 0) return null;
  return (
    <div
      role={data.mode === 'block' ? 'alert' : 'status'}
      className="mt-3 rounded border border-amber-300 bg-amber-50 p-2 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100"
      data-testid="release-completeness"
    >
      <p className="font-medium">
        {ui(t, 'design.ui.issue.incomplete', { codes: data.incomplete.map((p) => p.code).join(', ') })}
      </p>
      <ul className="list-disc pl-5">
        {data.incomplete.map((p) => (
          <li key={p.deliverable_id}>
            {p.code}: {completenessHeadline(t, p)}
          </li>
        ))}
      </ul>
      {data.mode === 'block' && <p>{ui(t, 'design.ui.sheets.gate_block')}</p>}
    </div>
  );
}

type Dialog = 'add' | 'generate' | 'import' | null;

export function SheetSetPanel({ ctx, line, onClose }: { ctx: DesignContext; line: Deliverable; onClose: () => void }) {
  const { t: rawT } = useTranslation();
  const t = rawT as TFn;
  const [filter, setFilter] = useState<Filter>('all');
  const [dialog, setDialog] = useState<Dialog>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const query = useQuery({
    queryKey: designKeys.list(ctx.projectId, `sheets-${line.id}`),
    queryFn: () => getPackageSheets(ctx.projectId, line.id),
  });
  const action = useDesignAction(() => {
    void query.refetch();
    ctx.onChanged();
  });
  const done = () => {
    void query.refetch();
    ctx.onChanged();
  };
  const verdict = query.data?.verdict;
  const sheets = useMemo(() => {
    const all = verdict?.sheets ?? [];
    if (filter === 'all') return all;
    if (filter === 'late') return all.filter((s) => s.late);
    return all.filter((s) => s.state === filter);
  }, [verdict, filter]);

  const sheetFields: FieldSpec[] = [
    { name: 'code', label: ui(t, 'design.ui.sheets.code'), type: 'text', required: true },
    { name: 'title', label: ui(t, 'design.ui.sheets.sheet_title'), type: 'text' },
    { name: 'required_suitability', label: ui(t, 'design.ui.sheets.required_status'), type: 'select', options: SUITABILITY_OPTIONS },
    { name: 'due_date', label: ui(t, 'design.ui.sheets.due'), type: 'date' },
  ];
  const generateFields: FieldSpec[] = [
    { name: 'from_planned_count', label: ui(t, 'design.ui.sheets.from_planned', { count: line.planned_count }), type: 'checkbox' },
    { name: 'start', label: ui(t, 'design.ui.sheets.range_start'), type: 'number', showIf: (v) => !flag(v, 'from_planned_count') },
    { name: 'end', label: ui(t, 'design.ui.sheets.range_end'), type: 'number', showIf: (v) => !flag(v, 'from_planned_count') },
    { name: 'prefix', label: ui(t, 'design.ui.sheets.prefix'), type: 'text', hint: ui(t, 'design.ui.sheets.prefix_hint') },
    { name: 'required_suitability', label: ui(t, 'design.ui.sheets.required_status'), type: 'select', options: SUITABILITY_OPTIONS },
    { name: 'due_date', label: ui(t, 'design.ui.sheets.due'), type: 'date' },
  ];

  const runImport = async (file: File, mode: 'merge' | 'replace') => {
    setImportError(null);
    try {
      await importSheets(ctx.projectId, line.id, file, mode);
      done();
    } catch (err) {
      setImportError(refusalText(t, err));
    }
  };

  return (
    <section className="space-y-3 rounded-lg border border-border-light p-4" data-testid="sheet-set-panel">
      <PanelHeader
        title={ui(t, 'design.ui.sheets.title', { code: line.code })}
        hint={ui(t, 'design.ui.sheets.hint')}
        action={
          <Button size="sm" variant="ghost" onClick={onClose}>
            {ui(t, 'design.ui.sheets.close')}
          </Button>
        }
      />
      {query.isLoading ? (
        <p className="text-sm text-content-tertiary">{ui(t, 'design.ui.loading')}</p>
      ) : query.isError ? (
        <p className="text-sm text-semantic-error">{refusalText(t, query.error)}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-base font-semibold" data-testid="sheet-headline">
              {completenessHeadline(t, verdict)}
            </p>
            {verdict && verdict.state !== 'no_plan' && (
              <ToneBadge tone={COMPLETENESS_TONE[verdict.state]}>{ui(t, VERDICT_LABEL[verdict.state])}</ToneBadge>
            )}
            {verdict?.derived && <span className="text-xs text-content-secondary">{ui(t, 'design.ui.sheets.derived')}</span>}
            {query.data && query.data.gate !== 'off' && (
              <span className="text-xs text-content-secondary" data-testid="sheet-gate">
                {ui(t, query.data.gate === 'block' ? 'design.ui.sheets.gate_block' : 'design.ui.sheets.gate_warn')}
              </span>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <WriteButton size="sm" onClick={() => setDialog('add')} data-testid="sheet-add">
              {ui(t, 'design.ui.sheets.add')}
            </WriteButton>
            <WriteButton size="sm" variant="secondary" onClick={() => setDialog('generate')} data-testid="sheet-generate">
              {ui(t, 'design.ui.sheets.generate')}
            </WriteButton>
            <WriteButton size="sm" variant="secondary" onClick={() => setDialog(dialog === 'import' ? null : 'import')} data-testid="sheet-import">
              {ui(t, 'design.ui.sheets.import')}
            </WriteButton>
            <Button
              size="sm"
              variant="secondary"
              disabled={!verdict?.sheets?.length}
              onClick={() => void downloadMissingSheets(ctx.projectId, line.id, 'xlsx')}
              data-testid="sheet-export"
            >
              {ui(t, 'design.ui.sheets.export')}
            </Button>
          </div>
          {dialog === 'import' && (
            <div className="space-y-2 rounded border border-dashed border-border-light p-3 text-sm" data-testid="sheet-import-box">
              <p className="text-content-secondary">{ui(t, 'design.ui.sheets.import_hint')}</p>
              <input ref={fileRef} type="file" accept=".csv,.txt,.xlsx" data-testid="sheet-import-file" />
              <div className="flex gap-2">
                {(['merge', 'replace'] as const).map((mode) => (
                  <WriteButton
                    key={mode}
                    size="sm"
                    variant={mode === 'merge' ? 'primary' : 'secondary'}
                    onClick={() => {
                      const file = fileRef.current?.files?.[0];
                      if (file) void runImport(file, mode);
                    }}
                  >
                    {ui(t, mode === 'merge' ? 'design.ui.sheets.import_merge' : 'design.ui.sheets.import_replace')}
                  </WriteButton>
                ))}
              </div>
              {importError && (
                <p className="text-semantic-error" role="alert">
                  {importError}
                </p>
              )}
            </div>
          )}
          {(verdict?.sheets?.length ?? 0) > 0 && (
            <div className="flex flex-wrap gap-1" role="group" aria-label={ui(t, 'design.ui.sheets.filters')}>
              {FILTERS.map((f) => (
                <Button
                  key={f}
                  size="sm"
                  variant={filter === f ? 'primary' : 'ghost'}
                  aria-pressed={filter === f}
                  onClick={() => setFilter(f)}
                  data-testid={`sheet-filter-${f}`}
                >
                  {ui(t, FILTER_LABEL[f])}
                </Button>
              ))}
            </div>
          )}
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-2" data-testid="sheet-grid">
            {sheets.map((s) => (
              <li
                key={s.code}
                className={`rounded border px-2 py-1.5 text-xs ${TILE[s.state]}`}
                data-testid="sheet-tile"
                data-state={s.state}
                title={s.title}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-mono font-semibold">{s.code}</span>
                  {s.id && (
                    <WriteButton
                      size="sm"
                      variant="ghost"
                      aria-label={ui(t, 'design.ui.action.delete')}
                      onClick={() => action.run(() => deleteSheet(ctx.projectId, s.id as string))}
                    >
                      ×
                    </WriteButton>
                  )}
                </div>
                <div className="truncate">{s.title || ' '}</div>
                <div>
                  {ui(t, STATE_LABEL[s.state])}
                  {s.state !== 'missing' && s.suitability ? ` · ${s.suitability}` : ''}
                  {s.state === 'wrong_status' ? ` → ${s.target}` : ''}
                </div>
                {s.late && <div className="font-semibold">{ui(t, 'design.ui.sheets.late_due', { date: s.due_date ?? '' })}</div>}
              </li>
            ))}
          </ul>
          {(verdict?.extras?.length ?? 0) > 0 && (
            <p className="text-sm text-content-secondary" data-testid="sheet-extras">
              {ui(t, 'design.ui.sheets.extras', { codes: shortList(verdict?.extras ?? [], 20) })}
            </p>
          )}
        </>
      )}
      {dialog === 'add' && (
        <FormDialog
          projectId={ctx.projectId}
          title={ui(t, 'design.ui.sheets.add')}
          fields={sheetFields}
          initial={{ code: '', title: '', required_suitability: '', due_date: '' }}
          submitLabel={ui(t, 'design.ui.sheets.add')}
          submit={(v) =>
            addSheet(ctx.projectId, line.id, {
              code: str(v, 'code'),
              title: str(v, 'title'),
              required_suitability: str(v, 'required_suitability') || null,
              due_date: str(v, 'due_date') || null,
            })
          }
          onClose={() => setDialog(null)}
          onDone={done}
        />
      )}
      {dialog === 'generate' && (
        <FormDialog
          projectId={ctx.projectId}
          title={ui(t, 'design.ui.sheets.generate')}
          fields={generateFields}
          initial={{ from_planned_count: false, start: '1', end: String(line.planned_count || 1), prefix: '', required_suitability: '', due_date: '' }}
          submitLabel={ui(t, 'design.ui.sheets.generate')}
          submit={(v) =>
            generateSheets(ctx.projectId, line.id, {
              from_planned_count: flag(v, 'from_planned_count'),
              start: Number(str(v, 'start')) || 1,
              end: Number(str(v, 'end')) || undefined,
              prefix: str(v, 'prefix'),
              required_suitability: str(v, 'required_suitability') || null,
              due_date: str(v, 'due_date') || null,
            })
          }
          onClose={() => setDialog(null)}
          onDone={done}
        />
      )}
    </section>
  );
}
