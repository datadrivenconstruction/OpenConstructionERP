// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Import requirements from an Excel workbook in three visible steps: pick the
// file, map its header columns onto requirement fields, look at the preview
// (what will be added, which rows have problems and why), then import. The
// preview is a dry run of the same ingest that commits, so what it shows is
// what the import does.

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery } from '@tanstack/react-query';
import { FileSpreadsheet } from 'lucide-react';

import { fmtList } from '@/shared/lib/formatters';
import { Button, WideModal } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';

import { SOURCE_FIELDS, ingestSource, parseXlsx, refusalText, type IngestResult, type Profile, type XlsxSheet } from './api';
import { constraintLabel, fieldLabel, rowProblemLabel, type TFn } from './labels';

const REQUIRED = new Set<string>(['entity', 'attribute', 'constraint_value']);
const PREVIEW_ROWS = 5;

/** The column each field most likely comes from: the profile's own map first, then a header named like the field. */
export function suggestMapping(columns: string[], profile: Profile | undefined, label: (field: string) => string): Record<string, string> {
  const byFold = new Map(columns.map((c) => [c.trim().toLocaleLowerCase(), c]));
  const out: Record<string, string> = {};
  for (const field of SOURCE_FIELDS) {
    const fromProfile = profile?.mapping.columns?.[field];
    const hit =
      (fromProfile && columns.includes(fromProfile) ? fromProfile : undefined) ??
      byFold.get(field) ??
      byFold.get(label(field).trim().toLocaleLowerCase());
    if (hit) out[field] = hit;
  }
  return out;
}

interface Props {
  projectId: string;
  profiles: Profile[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}

export function XlsxImportDialog({ projectId, profiles, open, onClose, onDone }: Props) {
  const { t } = useTranslation();
  const tt = t as TFn;
  const addToast = useToastStore((s) => s.addToast);
  const [profileCode, setProfileCode] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [sheet, setSheet] = useState<XlsxSheet | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [ref, setRef] = useState('');
  const [result, setResult] = useState<IngestResult | null>(null);
  const chosen = profileCode || profiles[0]?.code || '';
  const profile = profiles.find((p) => p.code === chosen);

  const close = () => {
    setFile(null);
    setSheet(null);
    setMapping({});
    setRef('');
    setResult(null);
    onClose();
  };

  const parse = useMutation({
    mutationFn: ({ f, name }: { f: File; name?: string }) => parseXlsx(projectId, f, chosen, name),
    onSuccess: (s) => {
      setSheet(s);
      setMapping(suggestMapping(s.columns, profile, (field) => fieldLabel(tt, field)));
    },
    onError: (e) => {
      setSheet(null);
      addToast({ type: 'error', title: refusalText(e) });
    },
  });

  const columns = useMemo(() => Object.fromEntries(Object.entries(mapping).filter(([, c]) => c)), [mapping]);
  const body = sheet ? { profile_code: chosen, source_ref: ref.trim(), source_hash: sheet.source_hash, rows: sheet.rows, columns } : null;
  const preview = useQuery({
    queryKey: ['requirement-spec', projectId, 'xlsx-preview', chosen, ref.trim(), sheet?.source_hash, sheet?.sheet, columns],
    queryFn: () => ingestSource(projectId, { ...body!, dry_run: true }),
    enabled: !!body && !!ref.trim() && !!chosen && !result,
  });
  const commit = useMutation({
    mutationFn: () => ingestSource(projectId, body!),
    onSuccess: (r) => {
      setResult(r);
      onDone();
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  const sample = (sheet?.rows ?? []).slice(0, PREVIEW_ROWS);
  const cell = (row: Record<string, string>, field: string) => (columns[field] ? row[columns[field]!] ?? '' : '');
  const missingRequired = [...REQUIRED].filter((f) => !columns[f]);
  const p = preview.data;

  return (
    <WideModal
      open={open}
      onClose={close}
      busy={commit.isPending}
      size="xl"
      testId="reqspec-xlsx"
      title={t('requirementSpec.xlsx.title', { defaultValue: 'Import requirements from Excel' })}
      subtitle={t('requirementSpec.xlsx.subtitle', {
        defaultValue: 'Pick an .xlsx file, say which column holds each field, check the preview, then import. Nothing is saved before you click Import.',
      })}
      footer={
        result ? (
          <Button variant="primary" onClick={close}>{t('common.close', { defaultValue: 'Close' })}</Button>
        ) : (
          <>
            <Button variant="secondary" onClick={close}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
            <Button
              variant="primary"
              loading={commit.isPending}
              disabled={!p || p.unchanged || p.created === 0 || missingRequired.length > 0 || preview.isFetching}
              onClick={() => commit.mutate()}
              data-testid="reqspec-xlsx-commit"
            >
              {t('requirementSpec.xlsx.import', { defaultValue: 'Import {{n}} requirements', n: p?.created ?? 0 })}
            </Button>
          </>
        )
      }
    >
      {result ? (
        <p className="text-sm" data-testid="reqspec-xlsx-result">
          {t('requirementSpec.ingest.summary', {
            defaultValue: 'New requirements: {{created}}. Already known: {{duplicates}}. Rows skipped: {{skipped}}.',
            created: result.created,
            duplicates: result.duplicates,
            skipped: result.skipped,
          })}
        </p>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="space-y-1">
              <span className="oe-label">{t('requirementSpec.field.profile', { defaultValue: 'Profile' })}</span>
              <select className="oe-select w-full" value={chosen} onChange={(e) => setProfileCode(e.target.value)} data-testid="reqspec-xlsx-profile">
                {profiles.map((pr) => (
                  <option key={pr.id} value={pr.code}>{pr.name && pr.name !== pr.code ? `${pr.code} · ${pr.name}` : pr.code}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="oe-label">{t('requirementSpec.field.file', { defaultValue: 'File' })}</span>
              <input
                type="file"
                className="oe-input w-full"
                accept=".xlsx"
                data-testid="reqspec-xlsx-file"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  setFile(f);
                  if (!ref) setRef(f.name);
                  parse.mutate({ f });
                }}
              />
            </label>
            <label className="space-y-1">
              <span className="oe-label">{fieldLabel(tt, 'source_ref')}</span>
              <input className="oe-input w-full" value={ref} maxLength={500} onChange={(e) => setRef(e.target.value)} />
            </label>
          </div>

          {parse.isPending ? <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p> : null}

          {sheet ? (
            <>
              <div className="flex flex-wrap items-center gap-3 text-sm text-content-secondary" data-testid="reqspec-xlsx-sheet">
                {sheet.sheets.length > 1 && file ? (
                  <select className="oe-select" value={sheet.sheet} onChange={(e) => parse.mutate({ f: file, name: e.target.value })} aria-label={t('requirementSpec.xlsx.sheet', { defaultValue: 'Sheet' })}>
                    {sheet.sheets.map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                ) : null}
                <span>
                  {t('requirementSpec.xlsx.found', {
                    defaultValue: 'Sheet {{sheet}}: header in row {{header}}, {{rows}} rows.',
                    sheet: sheet.sheet,
                    header: sheet.header_row,
                    rows: sheet.rows.length,
                  })}
                </span>
                {sheet.truncated ? <span className="text-semantic-warning">{t('requirementSpec.xlsx.truncated', { defaultValue: 'Only the first 5,000 rows are read.' })}</span> : null}
              </div>

              <section className="space-y-2">
                <h4 className="oe-label">{t('requirementSpec.xlsx.mapping', { defaultValue: 'Which column holds each field' })}</h4>
                <div className="grid gap-2 sm:grid-cols-3" data-testid="reqspec-xlsx-mapping">
                  {SOURCE_FIELDS.map((field) => (
                    <label key={field} className="space-y-1">
                      <span className="oe-label">{fieldLabel(tt, field)}{REQUIRED.has(field) ? ' *' : ''}</span>
                      <select
                        className="oe-select-sm w-full"
                        value={mapping[field] ?? ''}
                        onChange={(e) => setMapping((prev) => ({ ...prev, [field]: e.target.value }))}
                        data-testid={`reqspec-xlsx-map-${field}`}
                      >
                        <option value="">{t('requirementSpec.xlsx.not_in_file', { defaultValue: 'Not in the file' })}</option>
                        {sheet.columns.map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                    </label>
                  ))}
                </div>
                {missingRequired.length ? (
                  <p className="text-sm text-semantic-warning">
                    {t('requirementSpec.xlsx.needs', { defaultValue: 'Fields marked * need a column.' })}
                  </p>
                ) : null}
              </section>

              {sample.length ? (
                <table className="oe-table oe-table-compact w-full" data-testid="reqspec-xlsx-sample">
                  <thead>
                    <tr>
                      <th className="text-start">{fieldLabel(tt, 'entity')}</th>
                      <th className="text-start">{fieldLabel(tt, 'attribute')}</th>
                      <th className="text-start">{t('requirementSpec.field.requirement', { defaultValue: 'Requirement' })}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sample.map((row, i) => (
                      <tr key={i}>
                        <td>{cell(row, 'entity')}</td>
                        <td>{cell(row, 'attribute')}</td>
                        <td>{[constraintLabel(tt, cell(row, 'constraint_type') || 'equals'), cell(row, 'constraint_value'), cell(row, 'unit')].filter(Boolean).join(' ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : null}

              {p ? (
                <section className="space-y-2" data-testid="reqspec-xlsx-preview">
                  {p.unchanged ? (
                    <p className="text-sm">{t('requirementSpec.ingest.unchanged', { defaultValue: 'This file was read before and has not changed.' })}</p>
                  ) : (
                    <p className="text-sm">
                      {t('requirementSpec.xlsx.preview', {
                        defaultValue: 'Will add {{created}} requirements. Already known: {{duplicates}}. Rows with problems: {{skipped}}.',
                        created: p.created,
                        duplicates: p.duplicates,
                        skipped: p.skipped,
                      })}
                    </p>
                  )}
                  {p.rejected.length ? (
                    <table className="oe-table oe-table-compact w-full" data-testid="reqspec-xlsx-rejected">
                      <thead>
                        <tr>
                          <th className="text-start">{t('requirementSpec.xlsx.row', { defaultValue: 'Row' })}</th>
                          <th className="text-start">{t('requirementSpec.xlsx.problem', { defaultValue: 'Problem' })}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {p.rejected.map((r) => (
                          <tr key={r.row}>
                            <td className="tabular-nums">{sheet.row_numbers[r.row - 1] ?? r.row}</td>
                            <td className="text-semantic-error">{fmtList(r.problems.map((code) => rowProblemLabel(tt, code)))}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : null}
                </section>
              ) : preview.isError ? (
                <p className="text-sm text-semantic-error">{refusalText(preview.error)}</p>
              ) : null}
            </>
          ) : !parse.isPending ? (
            <div className="flex items-center gap-2 text-sm text-content-tertiary">
              <FileSpreadsheet size={16} />
              {t('requirementSpec.xlsx.hint', { defaultValue: 'The first row that names the columns is read as the header; a letterhead above it is skipped.' })}
            </div>
          ) : null}
        </div>
      )}
    </WideModal>
  );
}
