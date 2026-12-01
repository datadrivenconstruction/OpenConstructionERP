// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Tables" tab of the document viewer.
 *
 * Find the tables of a document, preview and select them, export the
 * selection to a branded workbook stored as a schedule document, upload the
 * edited workbook back, read the row and cell diff, confirm it as the next
 * schedule version, and push rows into a BOQ through a saved mapping.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Boxes, Download, FileSpreadsheet, Loader2, Table2, Upload } from 'lucide-react';
import { Badge, Button, EmptyState } from '@/shared/ui';
import { BOQPicker } from '@/shared/ui/BOQPicker';
import { downloadWithAuth } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { fetchRequirementSets } from '@/features/requirements/api';
import { documentTablesApi, type DiffResult, type ExtractedTable, type PushTarget, type TableSet } from './api';
import { diffIsEmpty, guessMapping, TARGET_FIELDS, TARGET_REQUIRED } from './mapping';
import { ModelScheduleDialog } from './ModelScheduleDialog';

const PREVIEW_ROWS = 15;

interface Props {
  projectId: string;
  /** The document whose tables are read, or */
  documentId?: string;
  /** the BIM model whose element quantities become the tables. */
  modelId?: string;
}

export function DocumentTablesPanel({ documentId, modelId, projectId }: Props) {
  const sourceId = documentId ?? modelId ?? '';
  const [modelDialog, setModelDialog] = useState(false);
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [setId, setSetId] = useState<string | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [upload, setUpload] = useState<File | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const setsQuery = useQuery({
    queryKey: ['document-tables', 'sets', projectId, sourceId],
    queryFn: () => documentTablesApi.listSets(projectId, sourceId),
    enabled: !!projectId && !!sourceId,
  });
  useEffect(() => {
    if (!setId && setsQuery.data && setsQuery.data.length > 0) setSetId(setsQuery.data[0]!.id);
  }, [setsQuery.data, setId]);

  const setQuery = useQuery({
    queryKey: ['document-tables', 'set', setId],
    queryFn: () => documentTablesApi.getSet(setId as string),
    enabled: !!setId,
  });
  const tset = setQuery.data;
  useEffect(() => {
    if (tset) setSelected(tset.selected.length ? tset.selected : tset.tables.map((tb) => tb.index));
  }, [tset]);

  const onError = (err: unknown) =>
    addToast({
      type: 'error',
      title: t('document_tables.error', { defaultValue: 'The table operation failed' }),
      message: err instanceof Error ? err.message : String(err),
    });
  const refresh = (next: TableSet) => {
    qc.setQueryData(['document-tables', 'set', next.id], next);
    void qc.invalidateQueries({ queryKey: ['document-tables', 'sets', projectId, sourceId] });
  };

  const extract = useMutation({
    mutationFn: () =>
      modelId ? documentTablesApi.bimSchedule(projectId, modelId) : documentTablesApi.extract(documentId as string),
    onSuccess: (next) => {
      setSetId(next.id);
      refresh(next);
      setDiff(null);
    },
    onError,
  });
  const exportSet = useMutation({
    mutationFn: () => documentTablesApi.exportSet(tset!.id, selected),
    onSuccess: (res) => {
      refresh(res.set);
      addToast({
        type: 'success',
        title: t('document_tables.exported', {
          defaultValue: 'Schedule stored as version {{version}}',
          version: res.schedule_version,
        }),
      });
      void downloadWithAuth(`/api/v1/documents/${res.schedule_document_id}/download`, res.file_name).catch(() => {});
    },
    onError,
  });
  const diffMut = useMutation({
    mutationFn: (file: File) => documentTablesApi.diff(tset!.id, file),
    onSuccess: setDiff,
    onError,
  });
  const confirm = useMutation({
    mutationFn: () => documentTablesApi.createVersion(tset!.id, upload as File),
    onSuccess: (res) => {
      refresh(res.set);
      setDiff(null);
      setUpload(null);
      addToast({
        type: 'success',
        title: t('document_tables.version_created', {
          defaultValue: 'Schedule version {{version}} stored',
          version: res.schedule_version,
        }),
      });
    },
    onError,
  });

  if (setsQuery.isLoading || (setId && setQuery.isLoading)) {
    return (
      <div className="flex justify-center py-10">
        <Loader2 size={20} className="animate-spin text-content-tertiary" />
      </div>
    );
  }

  const fromModel = documentId ? (
    <>
      <Button variant="ghost" size="sm" icon={<Boxes size={14} />} onClick={() => setModelDialog(true)}>
        {t('document_tables.from_model', { defaultValue: 'Schedule from a model' })}
      </Button>
      {modelDialog && <ModelScheduleDialog projectId={projectId} onClose={() => setModelDialog(false)} />}
    </>
  ) : null;

  if (!tset && modelId) {
    return (
      <EmptyState
        icon={<Boxes size={28} />}
        title={t('document_tables.model_none_title', { defaultValue: 'No model schedule yet' })}
        description={t('document_tables.model_none_hint', {
          defaultValue: 'Sum the element quantities of this model by category into tables.',
        })}
        action={
          <Button variant="primary" loading={extract.isPending} onClick={() => extract.mutate()}>
            {t('document_tables.model_build', { defaultValue: 'Build schedule' })}
          </Button>
        }
      />
    );
  }

  if (!tset) {
    return (
      <div className="space-y-2">
      <EmptyState
        icon={<Table2 size={28} />}
        title={t('document_tables.none_title', { defaultValue: 'No tables extracted yet' })}
        description={t('document_tables.none_hint', {
          defaultValue: 'Find the schedules and tables in this document and take them to Excel.',
        })}
        action={
          <Button variant="primary" loading={extract.isPending} onClick={() => extract.mutate()}>
            {t('document_tables.extract', { defaultValue: 'Find tables' })}
          </Button>
        }
      />
      <div className="flex justify-center">{fromModel}</div>
      </div>
    );
  }

  const tables = tset.current_tables.length ? tset.current_tables : tset.tables;
  const toggle = (index: number) =>
    setSelected((cur) => (cur.includes(index) ? cur.filter((i) => i !== index) : [...cur, index]));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-content-secondary">
          {t('document_tables.found', { defaultValue: 'Tables found: {{count}}', count: tset.tables.length })}
        </span>
        {tset.schedule_document_id && (
          <Badge variant="blue">
            {t('document_tables.schedule_version', {
              defaultValue: 'Schedule v{{version}}',
              version: tset.schedule_version,
            })}
          </Badge>
        )}
        {Boolean(tset.info?.truncated) && (
          <Badge variant="warning">{t('document_tables.truncated', { defaultValue: 'Only the first pages were read' })}</Badge>
        )}
        <div className="ms-auto flex flex-wrap gap-2">
          {fromModel}
          <Button variant="ghost" size="sm" loading={extract.isPending} onClick={() => extract.mutate()}>
            {modelId
              ? t('document_tables.model_rebuild', { defaultValue: 'Build again' })
              : t('document_tables.reextract', { defaultValue: 'Extract again' })}
          </Button>
          <Button
            variant="primary"
            size="sm"
            icon={<FileSpreadsheet size={14} />}
            disabled={selected.length === 0}
            loading={exportSet.isPending}
            onClick={() => exportSet.mutate()}
          >
            {tset.schedule_document_id
              ? t('document_tables.reexport', { defaultValue: 'Export selection again' })
              : t('document_tables.export', { defaultValue: 'Export to Excel' })}
          </Button>
          {tset.schedule_document_id && (
            <>
              <Button
                variant="secondary"
                size="sm"
                icon={<Download size={14} />}
                onClick={() =>
                  void downloadWithAuth(`/api/v1/documents/${tset.schedule_document_id}/download`, 'schedule.xlsx').catch(
                    () => {},
                  )
                }
              >
                {t('document_tables.download', { defaultValue: 'Download workbook' })}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<Upload size={14} />}
                loading={diffMut.isPending}
                onClick={() => fileRef.current?.click()}
              >
                {t('document_tables.upload_back', { defaultValue: 'Upload edited workbook' })}
              </Button>
              <input
                ref={fileRef}
                type="file"
                accept=".xlsx"
                className="hidden"
                aria-label={t('document_tables.upload_back', { defaultValue: 'Upload edited workbook' })}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (!file) return;
                  setUpload(file);
                  diffMut.mutate(file);
                }}
              />
            </>
          )}
        </div>
      </div>

      {diff && (
        <DiffView
          diff={diff}
          busy={confirm.isPending}
          onConfirm={() => confirm.mutate()}
          onCancel={() => {
            setDiff(null);
            setUpload(null);
          }}
        />
      )}

      {tables.length === 0 ? (
        <EmptyState
          icon={<Table2 size={28} />}
          title={t('document_tables.empty_title', { defaultValue: 'No tables in this document' })}
          description={t('document_tables.empty_hint', {
            defaultValue: 'Scanned pages and dense drawings have no table structure to read.',
          })}
        />
      ) : (
        tables.map((table) => (
          <TablePreview
            key={table.index}
            table={table}
            checked={selected.includes(table.index)}
            onToggle={() => toggle(table.index)}
          />
        ))
      )}

      {tables.length > 0 && <PushSection set={tset} tables={tables} projectId={projectId} />}
    </div>
  );
}

function TablePreview({ table, checked, onToggle }: { table: ExtractedTable; checked: boolean; onToggle: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="rounded-lg border border-border-light">
      <label className="flex items-center gap-2 border-b border-border-light bg-surface-secondary px-3 py-2 text-sm">
        <input type="checkbox" checked={checked} onChange={onToggle} />
        <span className="font-medium text-content-primary">
          {table.title || t('document_tables.table_n', { defaultValue: 'Table {{n}}', n: table.index + 1 })}
        </span>
        {table.page ? (
          <span className="text-xs text-content-tertiary">
            {t('document_tables.page_n', { defaultValue: 'Page {{n}}', n: table.page })}
          </span>
        ) : null}
        <span className="text-xs text-content-tertiary">
          {t('document_tables.rows_n', { defaultValue: 'Rows: {{count}}', count: table.rows.length })}
        </span>
        {table.warnings.includes('no_header') && (
          <Badge variant="warning" size="sm">
            {t('document_tables.no_header', { defaultValue: 'No header row' })}
          </Badge>
        )}
      </label>
      <div className="max-h-72 overflow-auto">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-surface-primary">
            <tr>
              {table.columns.map((col) => (
                <th key={col.key} className="px-2 py-1 text-start font-medium text-content-secondary">
                  {col.header}
                  {col.kind !== 'text' && (
                    <span className="ms-1 text-2xs text-content-quaternary">
                      {col.kind === 'number'
                        ? t('document_tables.kind_number', { defaultValue: 'number' })
                        : t('document_tables.kind_unit', { defaultValue: 'unit' })}
                    </span>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.slice(0, PREVIEW_ROWS).map((row) => (
              <tr key={row.id} className="border-t border-border-light">
                {table.columns.map((col, i) => (
                  <td key={col.key} className={col.kind === 'number' ? 'px-2 py-1 text-end tabular-nums' : 'px-2 py-1'}>
                    {row.cells[i] ?? ''}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {table.rows.length > PREVIEW_ROWS && (
          <p className="px-3 py-1 text-2xs text-content-tertiary">
            {t('document_tables.more_rows', {
              defaultValue: '+ {{count}} more rows in the workbook',
              count: table.rows.length - PREVIEW_ROWS,
            })}
          </p>
        )}
      </div>
    </div>
  );
}

function DiffView({
  diff,
  busy,
  onConfirm,
  onCancel,
}: {
  diff: DiffResult;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const empty = diffIsEmpty(diff);
  const blocked = (diff.validation.errors ?? []).length > 0;
  return (
    <div className="rounded-lg border border-oe-blue/40 bg-oe-blue/5 p-3 space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium text-content-primary">
          {t('document_tables.diff_title', { defaultValue: 'Changes against version {{version}}', version: diff.base_version })}
        </span>
        <Badge variant="success" size="sm">
          {t('document_tables.diff_added', { defaultValue: 'Added: {{count}}', count: diff.totals.rows_added ?? 0 })}
        </Badge>
        <Badge variant="error" size="sm">
          {t('document_tables.diff_removed', { defaultValue: 'Removed: {{count}}', count: diff.totals.rows_removed ?? 0 })}
        </Badge>
        <Badge variant="warning" size="sm">
          {t('document_tables.diff_changed', { defaultValue: 'Changed: {{count}}', count: diff.totals.rows_changed ?? 0 })}
        </Badge>
      </div>
      {empty && (
        <p className="text-sm text-content-secondary">
          {t('document_tables.diff_empty', { defaultValue: 'The workbook has no changes.' })}
        </p>
      )}
      {[...(diff.validation.errors ?? []), ...(diff.validation.warnings ?? [])].slice(0, 8).map((v, i) => (
        <p key={`${v.rule_id}-${i}`} className="text-xs text-semantic-warning">
          {v.message}
        </p>
      ))}
      {diff.tables.map((tb) => (
        <div key={tb.index} className="space-y-1 text-xs">
          {(tb.rows_changed.length > 0 || tb.rows_added.length > 0 || tb.rows_removed.length > 0) && (
            <p className="font-medium text-content-secondary">{tb.title || `#${tb.index + 1}`}</p>
          )}
          {tb.rows_changed.map((r) => (
            <div key={r.id} className="flex flex-wrap gap-2">
              <span className="font-mono text-content-tertiary">{r.id}</span>
              {r.changes.map((c) => (
                <span key={c.column}>
                  {c.column}: <s className="text-content-tertiary">{c.old || '-'}</s>{' '}
                  <span className="text-content-primary">{c.new || '-'}</span>
                </span>
              ))}
            </div>
          ))}
          {tb.rows_added.map((r, i) => (
            <div key={`a${i}`} className="text-semantic-success">
              + {Object.values(r.cells).filter(Boolean).join(' | ')}
            </div>
          ))}
          {tb.rows_removed.map((r) => (
            <div key={r.id} className="text-semantic-error">
              - {Object.values(r.cells).filter(Boolean).join(' | ')}
            </div>
          ))}
        </div>
      ))}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={onCancel}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
        <Button variant="primary" size="sm" loading={busy} disabled={empty || blocked} onClick={onConfirm}>
          {t('document_tables.confirm_version', {
            defaultValue: 'Store as version {{version}}',
            version: diff.base_version + 1,
          })}
        </Button>
      </div>
    </div>
  );
}

const FIELD_DEFAULTS: Record<string, string> = {
  ordinal: 'Position no.',
  description: 'Description',
  unit: 'Unit',
  quantity: 'Quantity',
  unit_rate: 'Unit rate',
  entity: 'Element',
  attribute: 'Attribute',
  constraint_type: 'Constraint',
  constraint_value: 'Value',
  category: 'Category',
  source_ref: 'Source',
};

const selectClass = 'rounded border border-border-light bg-surface-primary px-2 py-1 text-sm';

function PushSection({ set, tables, projectId }: { set: TableSet; tables: ExtractedTable[]; projectId: string }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [target, setTarget] = useState<PushTarget>('boq');
  const [tableIndex, setTableIndex] = useState<number>(tables[0]?.index ?? 0);
  const [boqId, setBoqId] = useState<string | null>(null);
  const [reqSetId, setReqSetId] = useState<string>('');
  const [templateId, setTemplateId] = useState<string>('');
  const [saveAs, setSaveAs] = useState('');
  const table = tables.find((tb) => tb.index === tableIndex) ?? tables[0];
  const fields = TARGET_FIELDS[target];
  const [mapping, setMapping] = useState<Record<string, string>>({});
  useEffect(() => {
    if (table) setMapping(guessMapping(table.columns, fields));
    setTemplateId('');
  }, [table, fields]);

  const templates = useQuery({
    queryKey: ['document-tables', 'mappings', projectId, target],
    queryFn: () => documentTablesApi.listMappings(projectId, target),
  });
  const reqSets = useQuery({
    queryKey: ['requirements', 'sets', projectId],
    queryFn: () => fetchRequirementSets(projectId),
    enabled: target === 'requirements',
  });
  const headers = useMemo(() => table?.columns.map((c) => c.header) ?? [], [table]);

  const targetId = target === 'boq' ? boqId : target === 'requirements' ? reqSetId || null : null;
  const needsExport = target === 'procurement' && !set.schedule_document_id;
  const ready =
    TARGET_REQUIRED[target].every((f) => !!mapping[f]) && (target === 'procurement' ? !needsExport : !!targetId);

  const push = useMutation({
    mutationFn: () =>
      documentTablesApi.push(set.id, {
        table_index: tableIndex,
        target,
        target_id: targetId,
        column_map: Object.fromEntries(Object.entries(mapping).filter(([, h]) => h)),
        save_template_as: saveAs.trim() || null,
      }),
    onSuccess: (res) => {
      addToast({
        type: res.skipped.length ? 'warning' : 'success',
        title: t(res.target === 'boq' ? 'document_tables.pushed' : `document_tables.pushed_${res.target}`, {
          defaultValue: {
            boq: 'Positions added: {{count}}, rows skipped: {{skipped}}',
            requirements: 'Requirements added: {{count}}, rows skipped: {{skipped}}',
            procurement: 'Draft requisition with {{count}} lines created, rows skipped: {{skipped}}',
          }[res.target],
          count: res.created,
          skipped: res.skipped.length,
        }),
      });
      if (saveAs.trim()) void templates.refetch();
    },
    onError: (err: unknown) =>
      addToast({
        type: 'error',
        title: t('document_tables.error', { defaultValue: 'The table operation failed' }),
        message: err instanceof Error ? err.message : String(err),
      }),
  });

  if (!table) return null;
  const fieldLabel = (f: string) => t(`document_tables.field_${f}`, { defaultValue: FIELD_DEFAULTS[f] ?? f });
  const targetLabels: Record<PushTarget, string> = {
    boq: t('document_tables.target_boq', { defaultValue: 'BOQ' }),
    requirements: t('document_tables.target_requirements', { defaultValue: 'Requirement set' }),
    procurement: t('document_tables.target_procurement', { defaultValue: 'Material requisition' }),
  };

  return (
    <div className="rounded-lg border border-border-light p-3 space-y-3">
      <p className="text-sm font-medium text-content-primary">
        {t('document_tables.push_title_any', { defaultValue: 'Send rows to another module' })}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <select
          className={selectClass}
          value={target}
          aria-label={t('document_tables.push_target', { defaultValue: 'Target' })}
          onChange={(e) => setTarget(e.target.value as PushTarget)}
        >
          {(Object.keys(targetLabels) as PushTarget[]).map((k) => (
            <option key={k} value={k}>
              {targetLabels[k]}
            </option>
          ))}
        </select>
        <select
          className={selectClass}
          value={tableIndex}
          aria-label={t('document_tables.push_table', { defaultValue: 'Table' })}
          onChange={(e) => setTableIndex(Number(e.target.value))}
        >
          {tables.map((tb) => (
            <option key={tb.index} value={tb.index}>
              {tb.title || t('document_tables.table_n', { defaultValue: 'Table {{n}}', n: tb.index + 1 })}
            </option>
          ))}
        </select>
        {target === 'boq' && (
          <BOQPicker projectId={projectId} selectedBoqId={boqId} onSelectBoq={setBoqId} showProjectSelector={false} />
        )}
        {target === 'requirements' && (
          <select
            className={selectClass}
            value={reqSetId}
            aria-label={targetLabels.requirements}
            onChange={(e) => setReqSetId(e.target.value)}
          >
            <option value="">{t('document_tables.pick_requirement_set', { defaultValue: 'Choose a requirement set' })}</option>
            {(reqSets.data ?? []).map((rs) => (
              <option key={rs.id} value={rs.id}>
                {rs.name}
              </option>
            ))}
          </select>
        )}
        <select
          className={selectClass}
          value={templateId}
          aria-label={t('document_tables.mapping_template', { defaultValue: 'Saved mapping' })}
          onChange={(e) => {
            setTemplateId(e.target.value);
            const tpl = templates.data?.find((m) => m.id === e.target.value);
            if (tpl) setMapping({ ...tpl.column_map });
          }}
        >
          <option value="">{t('document_tables.mapping_template', { defaultValue: 'Saved mapping' })}</option>
          {(templates.data ?? []).map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
      </div>
      {needsExport && (
        <p className="text-xs text-semantic-warning">
          {t('document_tables.procurement_needs_export', {
            defaultValue: 'Export the tables first: requisitions are raised from a stored schedule version.',
          })}
        </p>
      )}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {fields.map((f) => (
          <label key={f} className="flex items-center gap-2 text-xs text-content-secondary">
            <span className="w-28 shrink-0">
              {fieldLabel(f)}
              {TARGET_REQUIRED[target].includes(f) ? ' *' : ''}
            </span>
            <select
              className={`min-w-0 flex-1 ${selectClass}`}
              value={mapping[f] ?? ''}
              onChange={(e) => setMapping((m) => ({ ...m, [f]: e.target.value }))}
            >
              <option value="">-</option>
              {headers.map((h) => (
                <option key={h} value={h}>
                  {h}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        <input
          className={selectClass}
          value={saveAs}
          placeholder={t('document_tables.save_mapping_as', { defaultValue: 'Save mapping as...' })}
          aria-label={t('document_tables.save_mapping_as', { defaultValue: 'Save mapping as...' })}
          onChange={(e) => setSaveAs(e.target.value)}
        />
        <Button variant="primary" size="sm" disabled={!ready} loading={push.isPending} onClick={() => push.mutate()}>
          {target === 'boq'
            ? t('document_tables.push', { defaultValue: 'Add to BOQ' })
            : target === 'requirements'
              ? t('document_tables.push_requirements', { defaultValue: 'Add to requirement set' })
              : t('document_tables.push_procurement', { defaultValue: 'Create requisition' })}
        </Button>
      </div>
    </div>
  );
}
