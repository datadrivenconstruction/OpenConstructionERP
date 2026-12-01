// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Document naming settings: pick a preset, edit its fields and code lists,
// choose off / warn / block, try a name live with each field marked, and see
// per folder whether the mask is inherited or the folder's own.

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { ArrowDown, ArrowUp, FileSignature, Plus, Trash2 } from 'lucide-react';

import { Badge, Button, Card } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import {
  deleteFolderNaming,
  fetchNamingFolders,
  fetchNamingPresets,
  fetchNamingSettings,
  saveFolderNaming,
  saveNamingSettings,
  testNamingName,
  type NamingCheck,
  type NamingField,
  type NamingMode,
  type NamingPreset,
  type NamingScheme,
} from './naming';

const MODES: NamingMode[] = ['off', 'warn', 'block'];

function presetLabel(p: NamingPreset, lang: string): string {
  return p.labels[lang] || p.labels[lang.split('-')[0] ?? ''] || p.labels.en || p.id;
}

/** Comma list of a field's codes; labels survive for codes that stay. */
function codesText(f: NamingField): string {
  return (f.code_list ?? []).map((c) => c.code).join(', ');
}

function withCodes(f: NamingField, text: string): NamingField {
  const known = new Map((f.code_list ?? []).map((c) => [c.code, c]));
  const codes = text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  return { ...f, code_list: codes.length ? codes.map((code) => known.get(code) ?? { code }) : null };
}

/** The tested name, each field coloured by whether it fits. */
export function NamingParts({ check }: { check: NamingCheck }) {
  const { t } = useTranslation();
  if (!check.parts.length) return null;
  return (
    <div className="flex flex-wrap gap-1" data-testid="naming-parts">
      {check.parts.map((p, i) => (
        <span
          key={`${p.code}-${i}`}
          title={p.ok ? p.code : `${p.code}: ${p.expected ?? p.issue ?? ''}`}
          data-ok={p.ok ? 'true' : 'false'}
          className={clsx(
            'inline-flex flex-col rounded border px-1.5 py-0.5 text-2xs',
            p.ok
              ? 'border-semantic-success/40 bg-semantic-success-bg text-content-primary'
              : 'border-semantic-error/40 bg-semantic-error-bg text-semantic-error',
          )}
        >
          <span className="font-mono text-xs">{p.value || '∅'}</span>
          <span className="text-content-tertiary">{t(`cde.naming.field_${p.code}`, { defaultValue: p.code })}</span>
        </span>
      ))}
    </div>
  );
}

export function CDENamingCard({ projectId }: { projectId: string }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const presetsQ = useQuery({ queryKey: ['cde-naming-presets'], queryFn: fetchNamingPresets, staleTime: 300_000 });
  const settingsQ = useQuery({
    queryKey: ['cde-naming', projectId],
    queryFn: () => fetchNamingSettings(projectId),
    enabled: !!projectId,
  });
  const foldersQ = useQuery({
    queryKey: ['cde-naming-folders', projectId],
    queryFn: () => fetchNamingFolders(projectId),
    enabled: !!projectId,
  });

  const presets = useMemo(() => presetsQ.data?.items ?? [], [presetsQ.data]);
  const [mode, setMode] = useState<NamingMode>('off');
  const [presetId, setPresetId] = useState('');
  const [scheme, setScheme] = useState<NamingScheme | null>(null);
  const [sample, setSample] = useState('');
  const [check, setCheck] = useState<NamingCheck | null>(null);

  // Seed the draft from the stored mask, else from the preset of the project's country.
  useEffect(() => {
    const s = settingsQ.data;
    if (!s || !presets.length) return;
    const id = s.configured ? s.preset_id : s.suggested_preset_id;
    setMode(s.mode);
    setPresetId(id);
    setScheme(s.scheme ?? presets.find((p) => p.id === id)?.scheme ?? null);
  }, [settingsQ.data, presets]);

  // Live test against the draft, debounced.
  useEffect(() => {
    if (!sample.trim() || !scheme) {
      setCheck(null);
      return;
    }
    const handle = window.setTimeout(() => {
      testNamingName(projectId, { name: sample.trim(), scheme })
        .then(setCheck)
        .catch(() => setCheck(null));
    }, 300);
    return () => window.clearTimeout(handle);
  }, [sample, scheme, projectId]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['cde-naming', projectId] });
    void qc.invalidateQueries({ queryKey: ['cde-naming-folders', projectId] });
    void qc.invalidateQueries({ queryKey: ['cde-settings', projectId] });
  };
  const onError = (e: unknown) =>
    addToast({
      type: 'error',
      title: t('cde.naming.save_failed', { defaultValue: 'Could not save the naming mask' }),
      message: getErrorMessage(e),
    });

  const save = useMutation({
    mutationFn: () => saveNamingSettings(projectId, { mode, preset_id: presetId, scheme }),
    onSuccess: () => {
      refresh();
      addToast({ type: 'success', title: t('cde.naming.saved', { defaultValue: 'Naming mask saved' }) });
    },
    onError,
  });
  const ownMask = useMutation({
    mutationFn: (folderId: string) => saveFolderNaming(projectId, folderId, { preset_id: presetId, scheme }),
    onSuccess: refresh,
    onError,
  });
  const inherit = useMutation({
    mutationFn: (folderId: string) => deleteFolderNaming(projectId, folderId),
    onSuccess: refresh,
    onError,
  });

  if (!projectId) return null;
  const fields = scheme?.fields ?? [];
  const patchField = (i: number, next: NamingField) =>
    scheme && setScheme({ ...scheme, fields: fields.map((f, j) => (j === i ? next : f)) });
  const moveField = (i: number, by: number) => {
    if (!scheme || i + by < 0 || i + by >= fields.length) return;
    const next = [...fields];
    const [f] = next.splice(i, 1);
    next.splice(i + by, 0, f as NamingField);
    setScheme({ ...scheme, fields: next });
  };
  const preset = presets.find((p) => p.id === presetId);

  return (
    <Card padding="md" data-testid="cde-naming-card">
      <h2 className="oe-card-title flex items-center gap-1.5">
        <FileSignature size={16} className="text-oe-blue" />
        {t('cde.naming.title', { defaultValue: 'Document naming' })}
      </h2>
      <p className="mt-1 max-w-2xl text-xs text-content-tertiary">
        {t('cde.naming.intro', {
          defaultValue: 'Checked at every upload, revision, rename and new container.',
        })}
      </p>

      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="text-xs text-content-secondary">
          {t('cde.naming.preset', { defaultValue: 'Preset' })}
          <select
            className="oe-select-sm mt-1 block"
            value={presetId}
            onChange={(e) => {
              setPresetId(e.target.value);
              setScheme(presets.find((p) => p.id === e.target.value)?.scheme ?? scheme);
            }}
          >
            {presets.map((p) => (
              <option key={p.id} value={p.id}>
                {presetLabel(p, i18n.language)}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-content-secondary">
          {t('cde.naming.mode', { defaultValue: 'Enforcement' })}
          <select
            className="oe-select-sm mt-1 block"
            value={mode}
            onChange={(e) => setMode(e.target.value as NamingMode)}
          >
            {MODES.map((m) => (
              <option key={m} value={m}>
                {t(`cde.naming.mode_${m}`, { defaultValue: m })}
              </option>
            ))}
          </select>
        </label>
        {scheme && (
          <label className="text-xs text-content-secondary">
            {t('cde.naming.separator', { defaultValue: 'Separator' })}
            <input
              className="oe-input-sm mt-1 block w-14 font-mono"
              value={scheme.separator}
              maxLength={1}
              onChange={(e) => setScheme({ ...scheme, separator: e.target.value })}
            />
          </label>
        )}
        <Button size="sm" onClick={() => save.mutate()} disabled={!scheme || save.isPending}>
          {t('cde.naming.save', { defaultValue: 'Save' })}
        </Button>
      </div>
      {preset?.review_status === 'unconfirmed' && (
        <p className="mt-2 text-2xs text-content-tertiary">
          {t('cde.naming.unconfirmed', {
            defaultValue: 'Based on {{source}}; check the code lists for your project.',
            source: preset.source_title || preset.standard,
          })}
        </p>
      )}

      {scheme && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-content-tertiary">
              <tr>
                <th className="py-1 pr-2">{t('cde.naming.col_field', { defaultValue: 'Field' })}</th>
                <th className="py-1 pr-2">{t('cde.naming.col_codes', { defaultValue: 'Codes (comma separated)' })}</th>
                <th className="py-1 pr-2">{t('cde.naming.col_pattern', { defaultValue: 'Pattern' })}</th>
                <th className="py-1 pr-2">{t('cde.naming.col_required', { defaultValue: 'Required' })}</th>
                <th className="py-1" />
              </tr>
            </thead>
            <tbody>
              {fields.map((f, i) => (
                <tr key={i} className="border-t border-border-light align-top">
                  <td className="py-1 pr-2">
                    <input
                      className="oe-input-sm w-28 font-mono"
                      value={f.code}
                      aria-label={t('cde.naming.col_field', { defaultValue: 'Field' })}
                      onChange={(e) => patchField(i, { ...f, code: e.target.value })}
                    />
                  </td>
                  <td className="py-1 pr-2">
                    <input
                      className="oe-input-sm w-full min-w-[12rem] font-mono"
                      defaultValue={codesText(f)}
                      key={`${presetId}-${i}-${codesText(f)}`}
                      aria-label={t('cde.naming.col_codes', { defaultValue: 'Codes (comma separated)' })}
                      onBlur={(e) => patchField(i, withCodes(f, e.target.value))}
                    />
                  </td>
                  <td className="py-1 pr-2">
                    <input
                      className="oe-input-sm w-36 font-mono"
                      value={f.pattern ?? ''}
                      aria-label={t('cde.naming.col_pattern', { defaultValue: 'Pattern' })}
                      onChange={(e) => patchField(i, { ...f, pattern: e.target.value || null })}
                    />
                  </td>
                  <td className="py-1 pr-2">
                    <input
                      type="checkbox"
                      checked={f.required !== false}
                      aria-label={t('cde.naming.col_required', { defaultValue: 'Required' })}
                      onChange={(e) => patchField(i, { ...f, required: e.target.checked })}
                    />
                  </td>
                  <td className="whitespace-nowrap py-1">
                    <button type="button" className="p-1" onClick={() => moveField(i, -1)} aria-label={t('cde.naming.move_up', { defaultValue: 'Move up' })}>
                      <ArrowUp size={12} />
                    </button>
                    <button type="button" className="p-1" onClick={() => moveField(i, 1)} aria-label={t('cde.naming.move_down', { defaultValue: 'Move down' })}>
                      <ArrowDown size={12} />
                    </button>
                    <button
                      type="button"
                      className="p-1 text-semantic-error"
                      onClick={() => setScheme({ ...scheme, fields: fields.filter((_, j) => j !== i) })}
                      aria-label={t('cde.naming.remove_field', { defaultValue: 'Remove' })}
                    >
                      <Trash2 size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <Button
            size="sm"
            variant="ghost"
            className="mt-1"
            onClick={() => setScheme({ ...scheme, fields: [...fields, { code: 'suffix', pattern: '^[A-Z0-9]{1,10}$', required: false }] })}
          >
            <Plus size={12} className="mr-1" />
            {t('cde.naming.add_field', { defaultValue: 'Add field' })}
          </Button>
        </div>
      )}

      <div className="mt-3 space-y-2">
        <label className="block text-xs text-content-secondary">
          {t('cde.naming.test_label', { defaultValue: 'Try a file name' })}
          <input
            className="oe-input-sm mt-1 block w-full max-w-md font-mono"
            value={sample}
            onChange={(e) => setSample(e.target.value)}
            placeholder="PRJ1-ABC-ZZ-01-DR-A-0001.pdf"
            data-testid="naming-test-input"
          />
        </label>
        {check && (
          <div className="space-y-1">
            <Badge variant={check.valid ? 'success' : 'error'} size="sm">
              {check.valid
                ? t('cde.naming.test_ok', { defaultValue: 'Matches the mask' })
                : t('cde.naming.test_bad', { defaultValue: 'Does not match' })}
            </Badge>
            <NamingParts check={check} />
            {!check.valid && check.suggestion && (
              <button type="button" className="text-xs text-oe-blue-text underline" onClick={() => setSample(check.suggestion as string)}>
                {t('cde.naming.suggested_name', { defaultValue: 'Suggested name:' })} {check.suggestion}
              </button>
            )}
          </div>
        )}
      </div>

      {(foldersQ.data?.items.length ?? 0) > 0 && (
        <div className="mt-4">
          <h3 className="oe-overline mb-1">{t('cde.naming.folders', { defaultValue: 'Folders' })}</h3>
          <ul className="divide-y divide-border-light rounded-lg border border-border-light">
            {foldersQ.data?.items.map((row) => (
              <li key={row.folder_id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs" data-testid="naming-folder-row">
                <span className="min-w-0 flex-1 truncate">
                  {row.name_key ? t(row.name_key, { defaultValue: row.name }) : row.name}
                </span>
                <code className="font-mono text-2xs text-content-tertiary">{row.effective.mask ?? '—'}</code>
                {row.override ? (
                  <Badge variant="blue" size="sm">{t('cde.naming.overridden', { defaultValue: 'Own mask' })}</Badge>
                ) : (
                  <Badge variant="neutral" size="sm">{t('cde.naming.inherited', { defaultValue: 'Inherited' })}</Badge>
                )}
                {row.override ? (
                  <Button size="sm" variant="ghost" disabled={inherit.isPending} onClick={() => inherit.mutate(row.folder_id)}>
                    {t('cde.naming.inherit', { defaultValue: 'Inherit project mask' })}
                  </Button>
                ) : (
                  <Button size="sm" variant="ghost" disabled={!scheme || ownMask.isPending} onClick={() => ownMask.mutate(row.folder_id)}>
                    {t('cde.naming.override', { defaultValue: 'Use this mask here' })}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}
