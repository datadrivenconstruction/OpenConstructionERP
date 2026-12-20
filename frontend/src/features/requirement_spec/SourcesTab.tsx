// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Sources of requirements: the profiles that say how a kind of source is read,
// the sources read so far with their processing state, reading a file, and the
// review step where a person looks over what was extracted and confirms it.

import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, FileSearch, FileSpreadsheet, FileUp, Plus, Settings2 } from 'lucide-react';

import { fetchRequirementSetDetail } from '@/features/requirements/api';
import { Badge, Button, Card, ConfidenceBadge, DateDisplay, EmptyState, WideModal } from '@/shared/ui';
import { fmtList } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';

import {
  ELEMENT_SCHEMES,
  SOURCE_FIELDS,
  SOURCE_KINDS,
  checkSource,
  createProfile,
  ingestSource,
  refusalText,
  reqSpecKeys,
  reviewSource,
  setProfileActive,
  type ElementScheme,
  type IngestResult,
  type Profile,
  type Source,
  type SourceKind,
} from './api';
import { SOURCE_STATUS_TONE, constraintLabel, fieldLabel, sourceStatusLabel, type TFn } from './labels';
import { contentHash, fileBytesHash, isXlsx, parseSourceText, readFileText, type ParsedSource } from './sourceFile';
import { XlsxImportDialog } from './XlsxImportDialog';

interface Props {
  projectId: string;
  profiles: Profile[];
  sources: Source[];
}

export function SourcesTab({ projectId, profiles, sources }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [profileOpen, setProfileOpen] = useState(false);
  const [ingestOpen, setIngestOpen] = useState(false);
  const [xlsxOpen, setXlsxOpen] = useState(false);
  const [reviewing, setReviewing] = useState<Source | null>(null);
  const [checking, setChecking] = useState<Source | null>(null);
  const checkInput = useRef<HTMLInputElement>(null);
  const profileById = useMemo(() => new Map(profiles.map((p) => [p.id, p])), [profiles]);
  const refresh = () => qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
  const fail = (e: unknown) => addToast({ type: 'error', title: refusalText(e) });

  const toggle = useMutation({
    mutationFn: (p: Profile) => setProfileActive(projectId, p.id, !p.is_active),
    onSuccess: refresh,
    onError: fail,
  });
  const check = useMutation({
    mutationFn: async ({ source, file }: { source: Source; file: File }) => {
      const profile = profileById.get(source.profile_id);
      const hash = isXlsx(file.name) ? await fileBytesHash(file) : await contentHash(await readFileText(file));
      return checkSource(projectId, { profile_code: profile?.code ?? '', source_ref: source.source_ref, source_hash: hash });
    },
    onSuccess: (state) => {
      void refresh();
      addToast({
        type: state.status === 'stale' ? 'warning' : 'success',
        title:
          state.status === 'stale'
            ? t('requirementSpec.check.changed', { defaultValue: 'The file changed since it was read. Read it again to update the requirements.' })
            : t('requirementSpec.check.same', { defaultValue: 'The file is unchanged.' }),
      });
    },
    onError: fail,
  });

  if (profiles.length === 0) {
    return (
      <>
        <EmptyState
          icon={<Settings2 size={28} />}
          title={t('requirementSpec.empty.profiles_title', { defaultValue: 'Start with a source profile' })}
          description={t('requirementSpec.empty.profiles_body', {
            defaultValue: 'A profile says how one kind of source is read: which column holds the element, the property, the operator and the value. Then read a specification table into requirements and review them.',
          })}
          action={{ label: t('requirementSpec.action.new_profile', { defaultValue: 'New profile' }), onClick: () => setProfileOpen(true) }}
        />
        <ProfileDialog projectId={projectId} open={profileOpen} onClose={() => setProfileOpen(false)} onDone={refresh} />
      </>
    );
  }

  return (
    <div className="space-y-4">
      <Card padding="none">
        <div className="flex items-center justify-between gap-2 p-3">
          <h3 className="oe-card-title">{t('requirementSpec.sources.title', { defaultValue: 'Sources' })}</h3>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" icon={<FileSpreadsheet size={14} />} onClick={() => setXlsxOpen(true)} data-testid="reqspec-add-xlsx">
              {t('requirementSpec.action.import_xlsx', { defaultValue: 'Import from Excel' })}
            </Button>
            <Button variant="primary" size="sm" icon={<FileUp size={14} />} onClick={() => setIngestOpen(true)} data-testid="reqspec-add-source">
              {t('requirementSpec.action.read_source', { defaultValue: 'Read a source' })}
            </Button>
          </div>
        </div>
        {sources.length === 0 ? (
          <EmptyState
            icon={<FileUp size={28} />}
            title={t('requirementSpec.empty.sources_title', { defaultValue: 'No source read yet' })}
            description={t('requirementSpec.empty.sources_body', {
              defaultValue: 'Read a specification table (CSV or JSON). Its rows become requirements that wait for your review.',
            })}
            action={{ label: t('requirementSpec.action.read_source', { defaultValue: 'Read a source' }), onClick: () => setIngestOpen(true) }}
          />
        ) : (
          <table className="oe-table w-full" data-testid="reqspec-sources">
            <thead>
              <tr>
                <th className="text-start">{t('requirementSpec.field.source', { defaultValue: 'Source' })}</th>
                <th className="text-start">{t('requirementSpec.field.profile', { defaultValue: 'Profile' })}</th>
                <th className="text-start">{t('common.status', { defaultValue: 'Status' })}</th>
                <th className="text-end">{t('requirementSpec.field.requirements', { defaultValue: 'Requirements' })}</th>
                <th className="text-start">{t('requirementSpec.field.read_at', { defaultValue: 'Read' })}</th>
                <th className="text-start">{t('requirementSpec.field.reviewed_at', { defaultValue: 'Reviewed' })}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.id}>
                  <td className="max-w-xs truncate font-medium text-content-primary" title={s.source_ref}>{s.source_ref}</td>
                  <td className="text-content-secondary">{profileById.get(s.profile_id)?.code ?? ''}</td>
                  <td>
                    <Badge size="sm" variant={SOURCE_STATUS_TONE[s.status] ?? 'neutral'}>{sourceStatusLabel(t as TFn, s.status)}</Badge>
                  </td>
                  <td className="text-end tabular-nums">{s.requirement_count}</td>
                  <td><DateDisplay value={s.extracted_at} /></td>
                  <td><DateDisplay value={s.reviewed_at} /></td>
                  <td className="text-end whitespace-nowrap">
                    {s.status === 'extracted' ? (
                      <Button size="sm" variant="secondary" icon={<CheckCircle2 size={14} />} onClick={() => setReviewing(s)} data-testid={`reqspec-review-${s.id}`}>
                        {t('requirementSpec.action.review', { defaultValue: 'Review' })}
                      </Button>
                    ) : null}
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<FileSearch size={14} />}
                      loading={check.isPending && checking?.id === s.id}
                      onClick={() => {
                        setChecking(s);
                        checkInput.current?.click();
                      }}
                      title={t('requirementSpec.action.check_hint', { defaultValue: 'Pick the current file to see whether it changed since it was read' })}
                    >
                      {t('requirementSpec.action.check', { defaultValue: 'Check for changes' })}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <input
          ref={checkInput}
          type="file"
          className="hidden"
          accept=".csv,.tsv,.txt,.json,.xlsx"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file && checking) check.mutate({ source: checking, file });
          }}
        />
      </Card>

      <Card padding="none">
        <div className="flex items-center justify-between gap-2 p-3">
          <h3 className="oe-card-title">{t('requirementSpec.profiles.title', { defaultValue: 'Source profiles' })}</h3>
          <Button variant="secondary" size="sm" icon={<Plus size={14} />} onClick={() => setProfileOpen(true)}>
            {t('requirementSpec.action.new_profile', { defaultValue: 'New profile' })}
          </Button>
        </div>
        <table className="oe-table w-full" data-testid="reqspec-profiles">
          <tbody>
            {profiles.map((p) => (
              <tr key={p.id}>
                <td className="font-medium text-content-primary">{p.code}</td>
                <td className="text-content-secondary">{p.name}</td>
                <td className="text-content-secondary">{t(`requirementSpec.source_kind.${p.source_kind}`, { defaultValue: p.source_kind })}</td>
                <td className="text-end">
                  <label className="inline-flex items-center gap-2 text-xs text-content-secondary">
                    <input type="checkbox" checked={p.is_active} disabled={toggle.isPending} onChange={() => toggle.mutate(p)} />
                    {t('common.active', { defaultValue: 'Active' })}
                  </label>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <ProfileDialog projectId={projectId} open={profileOpen} onClose={() => setProfileOpen(false)} onDone={refresh} />
      <XlsxImportDialog projectId={projectId} profiles={profiles.filter((p) => p.is_active)} open={xlsxOpen} onClose={() => setXlsxOpen(false)} onDone={refresh} />
      <IngestDialog projectId={projectId} profiles={profiles.filter((p) => p.is_active)} open={ingestOpen} onClose={() => setIngestOpen(false)} onDone={refresh} />
      {reviewing ? <ReviewDialog projectId={projectId} source={reviewing} onClose={() => setReviewing(null)} onDone={refresh} /> : null}
    </div>
  );
}

/* ── New profile ─────────────────────────────────────────────────────── */

function ProfileDialog({ projectId, open, onClose, onDone }: { projectId: string; open: boolean; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [kind, setKind] = useState<SourceKind>('document');
  const [scheme, setScheme] = useState<ElementScheme>('any');
  const [columns, setColumns] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () => {
      const mapped = Object.fromEntries(Object.entries(columns).filter(([, col]) => col.trim()).map(([f, col]) => [f, col.trim()]));
      return createProfile(projectId, { code: code.trim(), name: name.trim(), source_kind: kind, element_scheme: scheme, mapping: { columns: mapped } });
    },
    onSuccess: () => {
      onDone();
      setCode('');
      setName('');
      setColumns({});
      onClose();
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  return (
    <WideModal
      open={open}
      onClose={onClose}
      busy={save.isPending}
      title={t('requirementSpec.profile.title', { defaultValue: 'New source profile' })}
      subtitle={t('requirementSpec.profile.subtitle', {
        defaultValue: 'Name the column that carries each requirement field. Leave a field empty when the column has the field name itself.',
      })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!code.trim()} onClick={() => save.mutate()} data-testid="reqspec-profile-save">
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="oe-label">{t('common.code', { defaultValue: 'Code' })}</span>
          <input className="oe-input w-full" value={code} maxLength={40} onChange={(e) => setCode(e.target.value)} data-testid="reqspec-profile-code" />
        </label>
        <label className="space-y-1">
          <span className="oe-label">{t('common.name', { defaultValue: 'Name' })}</span>
          <input className="oe-input w-full" value={name} maxLength={255} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="space-y-1">
          <span className="oe-label">{t('requirementSpec.field.source_kind', { defaultValue: 'Kind of source' })}</span>
          <select className="oe-select w-full" value={kind} onChange={(e) => setKind(e.target.value as SourceKind)}>
            {SOURCE_KINDS.map((k) => (
              <option key={k} value={k}>{t(`requirementSpec.source_kind.${k}`, { defaultValue: k })}</option>
            ))}
          </select>
        </label>
        <label className="space-y-1">
          <span className="oe-label">{t('requirementSpec.field.element_scheme', { defaultValue: 'Elements addressed by' })}</span>
          <select className="oe-select w-full" value={scheme} onChange={(e) => setScheme(e.target.value as ElementScheme)}>
            {ELEMENT_SCHEMES.map((k) => (
              <option key={k} value={k}>{t(`requirementSpec.scheme.${k}`, { defaultValue: k })}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="mt-4 grid gap-2 sm:grid-cols-3">
        {SOURCE_FIELDS.map((field) => (
          <label key={field} className="space-y-1">
            <span className="oe-label">{fieldLabel(t as TFn, field)}</span>
            <input
              className="oe-input-sm w-full"
              value={columns[field] ?? ''}
              placeholder={field}
              onChange={(e) => setColumns((prev) => ({ ...prev, [field]: e.target.value }))}
            />
          </label>
        ))}
      </div>
    </WideModal>
  );
}

/* ── Read a source ───────────────────────────────────────────────────── */

function IngestDialog({
  projectId,
  profiles,
  open,
  onClose,
  onDone,
}: {
  projectId: string;
  profiles: Profile[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [profileCode, setProfileCode] = useState('');
  const [ref, setRef] = useState('');
  const [parsed, setParsed] = useState<(ParsedSource & { hash: string }) | null>(null);
  const [parseError, setParseError] = useState('');
  const [result, setResult] = useState<IngestResult | null>(null);
  const chosen = profileCode || profiles[0]?.code || '';

  const close = () => {
    setParsed(null);
    setResult(null);
    setRef('');
    setParseError('');
    onClose();
  };
  const pick = async (file: File) => {
    setResult(null);
    setParseError('');
    try {
      const text = await readFileText(file);
      const rows = parseSourceText(file.name, text);
      setParsed({ ...rows, hash: await contentHash(text) });
      if (!ref) setRef(file.name);
    } catch {
      setParsed(null);
      setParseError(t('requirementSpec.ingest.unreadable', { defaultValue: 'The file could not be read as a table.' }));
    }
  };
  const ingest = useMutation({
    mutationFn: () => ingestSource(projectId, { profile_code: chosen, source_ref: ref.trim(), source_hash: parsed!.hash, rows: parsed!.rows }),
    onSuccess: (r) => {
      setResult(r);
      onDone();
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  return (
    <WideModal
      open={open}
      onClose={close}
      busy={ingest.isPending}
      testId="reqspec-ingest"
      title={t('requirementSpec.ingest.title', { defaultValue: 'Read a source' })}
      subtitle={t('requirementSpec.ingest.subtitle', {
        defaultValue: 'Pick a CSV or JSON table. Reading the same file twice changes nothing; a changed file adds what is new and lists what disappeared.',
      })}
      footer={
        result ? (
          <Button variant="primary" onClick={close}>{t('common.close', { defaultValue: 'Close' })}</Button>
        ) : (
          <>
            <Button variant="secondary" onClick={close}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
            <Button
              variant="primary"
              loading={ingest.isPending}
              disabled={!parsed || !parsed.rows.length || !ref.trim() || !chosen}
              onClick={() => ingest.mutate()}
              data-testid="reqspec-ingest-submit"
            >
              {t('requirementSpec.action.read', { defaultValue: 'Read' })}
            </Button>
          </>
        )
      }
    >
      {result ? (
        <div className="space-y-2 text-sm" data-testid="reqspec-ingest-result">
          {result.unchanged ? (
            <p>{t('requirementSpec.ingest.unchanged', { defaultValue: 'This file was read before and has not changed.' })}</p>
          ) : (
            <p>
              {t('requirementSpec.ingest.summary', {
                defaultValue: 'New requirements: {{created}}. Already known: {{duplicates}}. Rows skipped: {{skipped}}.',
                created: result.created,
                duplicates: result.duplicates,
                skipped: result.skipped,
              })}
            </p>
          )}
          {result.orphaned.length ? (
            <p className="text-semantic-warning">
              {t('requirementSpec.ingest.orphaned', {
                defaultValue: 'Requirements no longer in the source: {{n}}. Decide about them in the requirements register.',
                n: result.orphaned.length,
              })}
            </p>
          ) : null}
          {result.state?.status === 'extracted' ? (
            <p className="text-content-secondary">{t('requirementSpec.ingest.next', { defaultValue: 'Next: review the extracted requirements and confirm them.' })}</p>
          ) : null}
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1">
            <span className="oe-label">{t('requirementSpec.field.profile', { defaultValue: 'Profile' })}</span>
            <select className="oe-select w-full" value={chosen} onChange={(e) => setProfileCode(e.target.value)} data-testid="reqspec-ingest-profile">
              {profiles.map((p) => (
                <option key={p.id} value={p.code}>{p.name && p.name !== p.code ? `${p.code} · ${p.name}` : p.code}</option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="oe-label">{t('requirementSpec.field.file', { defaultValue: 'File' })}</span>
            <input
              type="file"
              className="oe-input w-full"
              accept=".csv,.tsv,.txt,.json"
              data-testid="reqspec-ingest-file"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void pick(file);
              }}
            />
          </label>
          <label className="space-y-1 sm:col-span-2">
            <span className="oe-label">{fieldLabel(t as TFn, 'source_ref')}</span>
            <input className="oe-input w-full" value={ref} maxLength={500} onChange={(e) => setRef(e.target.value)} />
          </label>
          {parseError ? <p className="text-sm text-semantic-error sm:col-span-2">{parseError}</p> : null}
          {parsed ? (
            <p className="text-sm text-content-secondary sm:col-span-2" data-testid="reqspec-ingest-preview">
              {t('requirementSpec.ingest.preview', {
                defaultValue: 'Rows: {{rows}}. Columns: {{columns}}.',
                rows: parsed.rows.length,
                columns: fmtList(parsed.columns),
              })}
            </p>
          ) : null}
          {!profiles.length ? (
            <p className="text-sm text-semantic-warning sm:col-span-2">{t('requirementSpec.ingest.no_active', { defaultValue: 'No active profile. Switch one on first.' })}</p>
          ) : null}
        </div>
      )}
    </WideModal>
  );
}

/* ── Review what a source produced ───────────────────────────────────── */

function ReviewDialog({ projectId, source, onClose, onDone }: { projectId: string; source: Source; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const setQ = useQuery({
    queryKey: ['requirement-spec', projectId, 'set', source.requirement_set_id],
    queryFn: () => fetchRequirementSetDetail(source.requirement_set_id!),
    enabled: !!source.requirement_set_id,
  });
  const extracted = (setQ.data?.requirements ?? []).filter((r) => (r.metadata ?? {}).reqspec_source === source.id);
  const confirm = useMutation({
    mutationFn: () => reviewSource(projectId, source.id),
    onSuccess: () => {
      onDone();
      addToast({ type: 'success', title: t('requirementSpec.review.done', { defaultValue: 'Source reviewed' }) });
      onClose();
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  return (
    <WideModal
      open
      onClose={onClose}
      busy={confirm.isPending}
      size="xl"
      testId="reqspec-review"
      title={t('requirementSpec.review.title', { defaultValue: 'Review: {{source}}', source: source.source_ref })}
      subtitle={t('requirementSpec.review.subtitle', {
        defaultValue: 'The requirements below were extracted automatically. Check them against the source, then confirm. Nothing counts as reviewed until you do.',
      })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button variant="primary" icon={<CheckCircle2 size={16} />} loading={confirm.isPending} onClick={() => confirm.mutate()} data-testid="reqspec-review-confirm">
            {t('requirementSpec.action.confirm_review', { defaultValue: 'Confirm review' })}
          </Button>
        </>
      }
    >
      {setQ.isLoading ? (
        <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>
      ) : extracted.length === 0 ? (
        <p className="text-sm text-content-secondary">
          {t('requirementSpec.review.none_new', {
            defaultValue: 'This read added no new requirement: its {{rows}} rows match requirements already in the register.',
            rows: source.requirement_count,
          })}
        </p>
      ) : (
        <table className="oe-table oe-table-compact w-full" data-testid="reqspec-review-rows">
          <thead>
            <tr>
              <th className="text-start">{fieldLabel(t as TFn, 'entity')}</th>
              <th className="text-start">{fieldLabel(t as TFn, 'attribute')}</th>
              <th className="text-start">{t('requirementSpec.field.requirement', { defaultValue: 'Requirement' })}</th>
              <th className="text-start">{fieldLabel(t as TFn, 'source_ref')}</th>
              <th className="text-start">{t('requirementSpec.field.confidence', { defaultValue: 'Confidence' })}</th>
            </tr>
          </thead>
          <tbody>
            {extracted.map((r) => (
              <tr key={r.id}>
                <td>{r.entity}</td>
                <td>{r.attribute}</td>
                <td>{[constraintLabel(t as TFn, r.constraint_type), r.constraint_value, r.unit].filter(Boolean).join(' ')}</td>
                <td className="text-content-secondary">{r.source_ref}</td>
                <td>{r.confidence != null ? <ConfidenceBadge score={r.confidence} showScore size="sm" /> : <span className="text-content-tertiary">-</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </WideModal>
  );
}
