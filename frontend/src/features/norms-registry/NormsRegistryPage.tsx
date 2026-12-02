// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Building codes and norms registry: browse documents down to the clause,
 * search with highlights, set which norms apply to a project, and import
 * packs or split a PDF/DOCX into clauses for a person to confirm.
 */

import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AlertTriangle, BookMarked, Copy, FileUp, Globe2, Layers, Library, Trash2 } from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  ConfidenceBadge,
  DismissibleInfo,
  EmptyState,
  ErrorState,
  Skeleton,
} from '@/shared/ui';
import { KpiBand } from '@/shared/ui/KpiBand';
import { PageHeader } from '@/shared/ui/PageHeader';
import { TabBar } from '@/shared/ui/TabBar';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { Highlight } from './ClauseCitePicker';
import {
  normsApi,
  type DocumentMeta,
  type DraftClause,
  type ImportDraft,
  type LicenceMode,
  type NormDocument,
  type Selection,
} from './api';

type TabId = 'browse' | 'search' | 'project' | 'import';

const INPUT =
  'rounded-md border border-border bg-surface-primary px-2.5 py-1.5 text-sm text-content-primary focus:border-oe-blue focus:outline-none';

function StatusBadge({ status }: { status: string }) {
  const { t } = useTranslation();
  if (status === 'current') return null;
  return (
    <Badge variant={status === 'withdrawn' ? 'error' : 'warning'} size="sm">
      {t(`norms_registry.status.${status}`, { defaultValue: status })}
    </Badge>
  );
}

// ── Browse ──────────────────────────────────────────────────────────────────

function BrowseTab({ documentId, clauseId }: { documentId: string | null; clauseId: string | null }) {
  const { t } = useTranslation();
  const [, setParams] = useSearchParams();
  const [country, setCountry] = useState('');
  const select = (doc: string, clause?: string) =>
    setParams((p) => {
      p.set('document', doc);
      if (clause) p.set('clause', clause);
      else p.delete('clause');
      return p;
    });

  const docs = useQuery({
    queryKey: ['norms-registry', 'documents', country],
    queryFn: () => normsApi.documents({ country: country || undefined }),
  });
  const tree = useQuery({
    queryKey: ['norms-registry', 'tree', documentId],
    queryFn: () => normsApi.clauses(documentId as string),
    enabled: !!documentId,
  });
  const clause = useQuery({
    queryKey: ['norms-registry', 'clause', clauseId],
    queryFn: () => normsApi.clause(clauseId as string),
    enabled: !!clauseId,
  });
  const current = docs.data?.items.find((d) => d.id === documentId);

  if (docs.isError) return <ErrorState title={t('norms_registry.load_failed', { defaultValue: 'Could not load the registry' })} onRetry={() => void docs.refetch()} />;
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.4fr)]">
      <Card padding="sm" className="space-y-2">
        <input
          value={country}
          onChange={(e) => setCountry(e.target.value.toUpperCase())}
          placeholder={t('norms_registry.filter.country', { defaultValue: 'Country, e.g. DE or EU' })}
          className={`${INPUT} w-full`}
        />
        {docs.isLoading ? (
          <Skeleton className="h-40" />
        ) : (
          <ul className="max-h-[60vh] space-y-0.5 overflow-y-auto">
            {docs.data?.items.map((doc) => (
              <li key={doc.id}>
                <button
                  type="button"
                  onClick={() => select(doc.id)}
                  className={`w-full rounded px-2 py-1.5 text-left text-sm hover:bg-surface-secondary ${
                    doc.id === documentId ? 'bg-surface-secondary' : ''
                  }`}
                >
                  <div className="flex items-center gap-1.5 font-medium text-content-primary">
                    <span className="text-2xs text-content-tertiary">{doc.country}</span>
                    {doc.code}
                    {doc.edition && <span className="text-content-tertiary">:{doc.edition}</span>}
                    <StatusBadge status={doc.status} />
                  </div>
                  <div className="truncate text-xs text-content-secondary">{doc.title}</div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card padding="sm">
        {!documentId ? (
          <p className="text-sm text-content-tertiary">
            {t('norms_registry.browse.pick_document', { defaultValue: 'Pick a document to see its clauses.' })}
          </p>
        ) : tree.isLoading ? (
          <Skeleton className="h-40" />
        ) : (
          <div className="space-y-2">
            {current && (
              <div className="space-y-1 border-b border-border pb-2 text-xs text-content-secondary">
                <div className="flex flex-wrap gap-1.5">
                  <Badge size="sm">{t(`norms_registry.licence.${current.licence_mode}`, { defaultValue: current.licence_mode })}</Badge>
                  {current.verification === 'to_verify' && (
                    <Badge variant="warning" size="sm">
                      {t('norms_registry.to_verify', { defaultValue: 'To verify' })}
                    </Badge>
                  )}
                </div>
                {current.superseded_by_id && (
                  <button type="button" className="text-oe-blue-text hover:underline" onClick={() => select(current.superseded_by_id as string)}>
                    {t('norms_registry.browse.open_successor', { defaultValue: 'Open the edition that replaces it' })}
                  </button>
                )}
              </div>
            )}
            {tree.data?.length === 0 && (
              <p className="text-sm text-content-tertiary">
                {t('norms_registry.browse.no_clauses', { defaultValue: 'Only the document reference is stored.' })}
              </p>
            )}
            <ul className="max-h-[60vh] overflow-y-auto">
              {tree.data?.map((node) => (
                <li key={node.id} style={{ paddingLeft: `${(node.depth - 1) * 12}px` }}>
                  <button
                    type="button"
                    onClick={() => select(documentId, node.id)}
                    className={`w-full rounded px-2 py-1 text-left text-sm hover:bg-surface-secondary ${
                      node.id === clauseId ? 'bg-surface-secondary' : ''
                    }`}
                  >
                    <span className="font-medium text-content-primary">{node.number}</span>{' '}
                    <span className="text-content-secondary">{node.title}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </Card>
      <Card padding="md">
        {!clause.data ? (
          <p className="text-sm text-content-tertiary">
            {t('norms_registry.browse.pick_clause', { defaultValue: 'Pick a clause to read it and copy its citation.' })}
          </p>
        ) : (
          <div className="space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="text-sm font-semibold text-content-primary">{clause.data.citation}</div>
                <div className="text-sm text-content-secondary">{clause.data.title}</div>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void navigator.clipboard?.writeText(clause.data.citation)}
              >
                <Copy className="h-3.5 w-3.5" />
                {t('norms_registry.copy_citation', { defaultValue: 'Copy citation' })}
              </Button>
            </div>
            <StatusBadge status={clause.data.document_status} />
            {clause.data.text ? (
              <p className="whitespace-pre-wrap text-sm text-content-primary">{clause.data.text}</p>
            ) : clause.data.summary ? (
              <p className="text-sm italic text-content-secondary">{clause.data.summary}</p>
            ) : (
              <p className="text-xs text-content-tertiary">
                {t('norms_registry.browse.reference_only', {
                  defaultValue: 'The full text is not licensed here; consult the official source.',
                })}
              </p>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

// ── Search ──────────────────────────────────────────────────────────────────

function SearchTab({ projectId }: { projectId: string | null }) {
  const { t } = useTranslation();
  const [, setParams] = useSearchParams();
  const [input, setInput] = useState('');
  const [country, setCountry] = useState('');
  const [currentOnly, setCurrentOnly] = useState(true);
  const [scoped, setScoped] = useState(false);
  const [q, setQ] = useState('');
  const result = useQuery({
    queryKey: ['norms-registry', 'search', q, country, currentOnly, scoped && projectId],
    queryFn: () =>
      normsApi.search({
        q,
        country: country || undefined,
        current_only: currentOnly || undefined,
        project_id: scoped && projectId ? projectId : undefined,
        k: 40,
      }),
    enabled: !!q,
  });

  return (
    <div className="space-y-3">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(input.trim());
        }}
      >
        <input
          type="search"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={t('norms_registry.picker.placeholder', {
            defaultValue: 'Search norms by words or clause number, e.g. 5.2 or EN 1992-1-1 4.4',
          })}
          className={`${INPUT} min-w-[16rem] flex-1`}
        />
        <input
          value={country}
          onChange={(e) => setCountry(e.target.value.toUpperCase())}
          placeholder={t('norms_registry.filter.country', { defaultValue: 'Country, e.g. DE or EU' })}
          className={`${INPUT} w-40`}
        />
        <label className="flex items-center gap-1.5 text-sm text-content-secondary">
          <input type="checkbox" checked={currentOnly} onChange={(e) => setCurrentOnly(e.target.checked)} />
          {t('norms_registry.filter.current_only', { defaultValue: 'Current only' })}
        </label>
        {projectId && (
          <label className="flex items-center gap-1.5 text-sm text-content-secondary">
            <input type="checkbox" checked={scoped} onChange={(e) => setScoped(e.target.checked)} />
            {t('norms_registry.filter.project_only', { defaultValue: 'Applicable to the project' })}
          </label>
        )}
        <Button type="submit" size="sm">
          {t('norms_registry.search.go', { defaultValue: 'Search' })}
        </Button>
      </form>
      {result.isLoading && <Skeleton className="h-32" />}
      {result.data && result.data.items.length === 0 && (
        <p className="text-sm text-content-tertiary">
          {t('norms_registry.picker.no_results', { defaultValue: 'No clause matches this search.' })}
        </p>
      )}
      <ul className="space-y-2">
        {result.data?.items.map((hit) => (
          <li key={hit.clause_id}>
            <Card padding="sm" hoverable>
              <button
                type="button"
                className="w-full text-left"
                onClick={() =>
                  setParams((p) => {
                    p.set('tab', 'browse');
                    p.set('document', hit.document_id);
                    p.set('clause', hit.clause_id);
                    return p;
                  })
                }
              >
                <div className="flex items-center gap-2 text-sm font-medium text-content-primary">
                  {hit.citation}
                  <StatusBadge status={hit.document_status} />
                  {hit.match !== 'text' && (
                    <Badge variant="blue" size="sm">
                      {t('norms_registry.search.number_match', { defaultValue: 'Clause number' })}
                    </Badge>
                  )}
                </div>
                <div className="text-xs text-content-secondary">{hit.document_title}</div>
                {hit.highlight && (
                  <p className="mt-1 text-sm text-content-secondary">
                    <Highlight text={hit.highlight} />
                  </p>
                )}
              </button>
            </Card>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ── Project applicability ───────────────────────────────────────────────────

function ApplicabilityTab({ projectId }: { projectId: string | null }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [country, setCountry] = useState('');
  const [docQuery, setDocQuery] = useState('');
  const app = useQuery({
    queryKey: ['norms-registry', 'applicability', projectId],
    queryFn: () => normsApi.applicability(projectId as string),
    enabled: !!projectId,
  });
  const validation = useQuery({
    queryKey: ['norms-registry', 'validation', projectId],
    queryFn: () => normsApi.validation(projectId as string),
    enabled: !!projectId,
  });
  const candidates = useQuery({
    queryKey: ['norms-registry', 'documents', 'q', docQuery],
    queryFn: () => normsApi.documents({ q: docQuery }),
    enabled: docQuery.length >= 2,
  });
  const save = useMutation({
    mutationFn: (selections: Selection[]) => normsApi.setApplicability(projectId as string, selections),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['norms-registry'] }),
  });

  if (!projectId) {
    return (
      <EmptyState
        icon={<Layers className="h-6 w-6" />}
        title={t('norms_registry.project.none', { defaultValue: 'Select a project first' })}
        description={t('norms_registry.project.none_hint', {
          defaultValue: 'Applicable norms are set per project. Pick a project in the header.',
        })}
      />
    );
  }
  if (app.isLoading || !app.data) return <Skeleton className="h-40" />;
  const selections = app.data.selections;
  const put = (next: Selection[]) => save.mutate(next.map(({ id: _id, ...s }) => s));
  const blank = { jurisdiction: '', document_id: null, mode: 'include' as const };
  const addCountry = (code: string) =>
    code && !selections.some((s) => s.kind === 'country' && s.country === code)
      ? put([...selections, { ...blank, kind: 'country', country: code }])
      : undefined;
  const docsById = new Map(app.data.documents.map((d) => [d.id, d]));

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card padding="md" className="space-y-3">
        <h3 className="text-sm font-semibold text-content-primary">
          {t('norms_registry.project.sets', { defaultValue: 'Norm sets by country or region' })}
        </h3>
        <div className="flex flex-wrap gap-1.5">
          {selections.map((s, i) => (
            <Badge key={s.id ?? i} variant={s.mode === 'exclude' ? 'error' : 'blue'}>
              {s.kind === 'country'
                ? s.country + (s.jurisdiction ? ` / ${s.jurisdiction}` : '')
                : `${s.mode === 'exclude' ? '− ' : '+ '}${docsById.get(s.document_id ?? '')?.code ?? s.document_id?.slice(0, 8)}`}
              <button
                type="button"
                className="ml-1"
                aria-label={t('norms_registry.refs.remove', { defaultValue: 'Remove reference' })}
                onClick={() => put(selections.filter((_, j) => j !== i))}
              >
                ×
              </button>
            </Badge>
          ))}
        </div>
        {app.data.suggested_countries.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-content-secondary">
            {t('norms_registry.project.suggested', { defaultValue: 'Suggested:' })}
            {app.data.suggested_countries.map((c) => (
              <Button key={c} variant="secondary" size="sm" onClick={() => addCountry(c)}>
                + {c}
              </Button>
            ))}
          </div>
        )}
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            addCountry(country.trim().toUpperCase());
            setCountry('');
          }}
        >
          <input
            value={country}
            onChange={(e) => setCountry(e.target.value)}
            placeholder={t('norms_registry.filter.country', { defaultValue: 'Country, e.g. DE or EU' })}
            className={`${INPUT} w-48`}
          />
          <Button type="submit" size="sm" variant="secondary">
            {t('norms_registry.project.add_country', { defaultValue: 'Add country' })}
          </Button>
        </form>
        <input
          value={docQuery}
          onChange={(e) => setDocQuery(e.target.value)}
          placeholder={t('norms_registry.project.find_document', { defaultValue: 'Add or exclude a document by code' })}
          className={`${INPUT} w-full`}
        />
        <ul className="space-y-1">
          {candidates.data?.items.slice(0, 8).map((doc: NormDocument) => (
            <li key={doc.id} className="flex items-center gap-2 text-sm">
              <span className="flex-1 truncate">
                {doc.code} · {doc.title}
              </span>
              <Button size="sm" variant="ghost" onClick={() => put([...selections, { ...blank, kind: 'document', country: '', document_id: doc.id }])}>
                {t('norms_registry.project.include', { defaultValue: 'Add' })}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => put([...selections, { ...blank, kind: 'document', country: '', document_id: doc.id, mode: 'exclude' }])}
              >
                {t('norms_registry.project.exclude', { defaultValue: 'Exclude' })}
              </Button>
            </li>
          ))}
        </ul>
      </Card>
      <div className="space-y-4">
        <Card padding="md" className="space-y-2">
          <h3 className="text-sm font-semibold text-content-primary">
            {t('norms_registry.project.applicable', { defaultValue: 'Applicable documents' })} ({app.data.documents.length})
          </h3>
          <ul className="max-h-72 space-y-1 overflow-y-auto text-sm">
            {app.data.documents.map((doc) => (
              <li key={doc.id} className="flex items-center gap-2">
                <span className="text-2xs text-content-tertiary">{doc.country}</span>
                {doc.code}
                <StatusBadge status={doc.status} />
              </li>
            ))}
          </ul>
        </Card>
        <Card padding="md" className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-content-primary">
            <AlertTriangle className="h-4 w-4 text-semantic-warning" />
            {t('norms_registry.project.checks', { defaultValue: 'Reference checks' })}
          </h3>
          {validation.data?.findings.length === 0 && (
            <p className="text-sm text-semantic-success">
              {t('norms_registry.project.checks_ok', { defaultValue: 'No reference to a superseded or unverified norm.' })}
            </p>
          )}
          <ul className="space-y-1.5 text-sm">
            {validation.data?.findings.map((f, i) => (
              <li key={i}>
                <Badge variant={f.severity === 'error' ? 'error' : f.severity === 'warning' ? 'warning' : 'neutral'} size="sm">
                  {f.severity}
                </Badge>{' '}
                {f.message}
                {f.suggestion && <div className="text-xs text-content-tertiary">{f.suggestion}</div>}
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </div>
  );
}

// ── Import ──────────────────────────────────────────────────────────────────

const BLANK_META: DocumentMeta = { country: '', code: '', title: '', edition: '', language: 'en', licence_mode: 'reference' };

function DraftReviewCard({ draft }: { draft: ImportDraft }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [rows, setRows] = useState<DraftClause[]>(draft.payload.clauses);
  const review = useMutation({
    mutationFn: (decision: 'accepted' | 'rejected') =>
      normsApi.reviewDraft(
        draft.id,
        decision,
        decision === 'accepted'
          ? {
              ...draft.payload.document,
              clauses: rows.map((r) => ({ number: r.number, title: r.title, text: r.text || null })),
            }
          : undefined,
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['norms-registry'] }),
  });
  return (
    <Card padding="md" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-content-primary">
          {draft.payload.document.code} · {draft.source_filename}
        </span>
        <ConfidenceBadge score={draft.confidence} showScore />
        <span className="text-xs text-content-tertiary">
          {t('norms_registry.import.review_hint', {
            defaultValue: 'Proposed split by numbering. Check low-confidence rows, then accept or reject.',
          })}
        </span>
      </div>
      <div className="max-h-80 overflow-y-auto">
        <table className="w-full text-sm">
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className={row.confidence < 0.5 ? 'bg-semantic-warning-bg' : ''}>
                <td className="w-24 py-0.5 pr-2">
                  <input
                    value={row.number}
                    onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, number: e.target.value } : r)))}
                    className={`${INPUT} w-full`}
                  />
                </td>
                <td className="py-0.5 pr-2">
                  <input
                    value={row.title}
                    onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, title: e.target.value } : r)))}
                    className={`${INPUT} w-full`}
                  />
                </td>
                <td className="w-28">
                  <ConfidenceBadge score={row.confidence} showScore />
                </td>
                <td className="w-8">
                  <button
                    type="button"
                    aria-label={t('norms_registry.import.drop_row', { defaultValue: 'Drop this row' })}
                    onClick={() => setRows(rows.filter((_, j) => j !== i))}
                    className="text-content-tertiary hover:text-semantic-error"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => review.mutate('accepted')} disabled={review.isPending || rows.length === 0}>
          {t('norms_registry.import.accept', { defaultValue: 'Accept split' })}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => review.mutate('rejected')} disabled={review.isPending}>
          {t('norms_registry.import.reject', { defaultValue: 'Reject' })}
        </Button>
      </div>
    </Card>
  );
}

function ImportTab() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const packRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [meta, setMeta] = useState<DocumentMeta>(BLANK_META);
  const [error, setError] = useState<string | null>(null);
  const presets = useQuery({ queryKey: ['norms-registry', 'presets'], queryFn: normsApi.presets });
  const drafts = useQuery({ queryKey: ['norms-registry', 'drafts'], queryFn: () => normsApi.drafts('pending') });
  const done = () => {
    setError(null);
    void qc.invalidateQueries({ queryKey: ['norms-registry'] });
  };
  const install = useMutation({ mutationFn: normsApi.installPreset, onSuccess: done });
  const pack = useMutation({
    mutationFn: (file: File) => normsApi.importPackFile(file, file.name.toLowerCase().endsWith('.csv') ? meta : undefined),
    onSuccess: done,
    onError: (e: Error) => setError(e.message),
  });
  const split = useMutation({
    mutationFn: (file: File) => normsApi.importFile(file, meta),
    onSuccess: done,
    onError: (e: Error) => setError(e.message),
  });
  const metaReady = !!(meta.country && meta.code && meta.title);
  const field = (key: keyof DocumentMeta, label: string, width = 'w-32') => (
    <input
      value={String(meta[key] ?? '')}
      onChange={(e) => setMeta({ ...meta, [key]: e.target.value })}
      placeholder={label}
      aria-label={label}
      className={`${INPUT} ${width}`}
    />
  );

  return (
    <div className="space-y-4">
      <Card padding="md" className="space-y-3">
        <h3 className="text-sm font-semibold text-content-primary">
          {t('norms_registry.import.presets', { defaultValue: 'Starter presets' })}
        </h3>
        <p className="text-xs text-content-tertiary">
          {t('norms_registry.import.presets_hint', {
            defaultValue:
              'Titles, numbers and short summaries that are free to ship. Import your licensed full texts below.',
          })}
        </p>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {presets.data?.map((p) => (
            <div key={p.key} className="flex items-center justify-between rounded-md border border-border p-3">
              <div>
                <div className="text-sm font-medium text-content-primary">{p.label}</div>
                <div className="text-xs text-content-tertiary">
                  {fmtList(p.countries)} ·{' '}
                  {t('norms_registry.import.preset_counts', {
                    defaultValue: '{{docs}} documents, {{clauses}} clauses',
                    docs: p.document_count,
                    clauses: p.clause_count,
                  })}
                </div>
              </div>
              {p.installed ? (
                <Badge variant="success" size="sm">
                  {t('norms_registry.import.installed', { defaultValue: 'Installed' })}
                </Badge>
              ) : (
                <Button size="sm" variant="secondary" onClick={() => install.mutate(p.key)} disabled={install.isPending}>
                  {t('norms_registry.import.install', { defaultValue: 'Install' })}
                </Button>
              )}
            </div>
          ))}
        </div>
      </Card>
      <Card padding="md" className="space-y-3">
        <h3 className="text-sm font-semibold text-content-primary">
          {t('norms_registry.import.own', { defaultValue: 'Import your own' })}
        </h3>
        <p className="text-xs text-content-tertiary">
          {t('norms_registry.import.own_hint', {
            defaultValue:
              'A JSON pack (oe-norms-pack/1) carries its own metadata. For a CSV or a PDF/DOCX, describe the document first.',
          })}
        </p>
        <div className="flex flex-wrap gap-2">
          {field('country', t('norms_registry.field.country', { defaultValue: 'Country' }), 'w-24')}
          {field('code', t('norms_registry.field.code', { defaultValue: 'Code' }))}
          {field('edition', t('norms_registry.field.edition', { defaultValue: 'Edition' }), 'w-24')}
          {field('title', t('norms_registry.field.title', { defaultValue: 'Title' }), 'w-64')}
          {field('language', t('norms_registry.field.language', { defaultValue: 'Language' }), 'w-20')}
          <select
            value={meta.licence_mode}
            onChange={(e) => setMeta({ ...meta, licence_mode: e.target.value as LicenceMode })}
            aria-label={t('norms_registry.field.licence', { defaultValue: 'Licence' })}
            className={INPUT}
          >
            {(['reference', 'summary', 'full_text'] as const).map((m) => (
              <option key={m} value={m}>
                {t(`norms_registry.licence.${m}`, { defaultValue: m })}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          <input
            ref={packRef}
            type="file"
            accept=".json,.csv"
            hidden
            onChange={(e) => e.target.files?.[0] && pack.mutate(e.target.files[0])}
          />
          <input
            ref={fileRef}
            type="file"
            accept=".pdf,.docx,.txt,.md"
            hidden
            onChange={(e) => e.target.files?.[0] && split.mutate(e.target.files[0])}
          />
          <Button size="sm" variant="secondary" onClick={() => packRef.current?.click()} loading={pack.isPending}>
            <FileUp className="h-3.5 w-3.5" />
            {t('norms_registry.import.pack', { defaultValue: 'Import JSON or CSV pack' })}
          </Button>
          <Button size="sm" variant="secondary" onClick={() => fileRef.current?.click()} disabled={!metaReady} loading={split.isPending}>
            <FileUp className="h-3.5 w-3.5" />
            {t('norms_registry.import.split', { defaultValue: 'Split a PDF or DOCX' })}
          </Button>
        </div>
        {error && <p className="text-sm text-semantic-error">{error}</p>}
      </Card>
      {drafts.data?.map((d) => <DraftReviewCard key={d.id} draft={d} />)}
    </div>
  );
}

// ── Page ────────────────────────────────────────────────────────────────────

export function NormsRegistryPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const ctxProjectId = useProjectContextStore((s) => s.activeProjectId);
  const projectId = params.get('project') || ctxProjectId || null;
  const documentId = params.get('document');
  const clauseId = params.get('clause');
  const tab = (params.get('tab') as TabId) || (params.get('project') ? 'project' : 'browse');
  const stats = useQuery({ queryKey: ['norms-registry', 'stats'], queryFn: normsApi.stats });

  const tabs = useMemo(
    () => [
      { id: 'browse' as const, label: t('norms_registry.tab.browse', { defaultValue: 'Browse' }), icon: <Library className="h-4 w-4" /> },
      { id: 'search' as const, label: t('norms_registry.tab.search', { defaultValue: 'Search' }), icon: <BookMarked className="h-4 w-4" /> },
      { id: 'project' as const, label: t('norms_registry.tab.project', { defaultValue: 'Project norms' }), icon: <Globe2 className="h-4 w-4" /> },
      {
        id: 'import' as const,
        label: t('norms_registry.tab.import', { defaultValue: 'Import' }),
        icon: <FileUp className="h-4 w-4" />,
        badge: stats.data?.pending_drafts ? String(stats.data.pending_drafts) : undefined,
      },
    ],
    [t, stats.data?.pending_drafts],
  );
  const setTab = (next: TabId) =>
    setParams((p) => {
      p.set('tab', next);
      return p;
    });
  const empty = stats.data && stats.data.documents === 0;

  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb items={[{ label: t('nav.norms_registry', { defaultValue: 'Codes & Norms' }) }]} />
      <PageHeader
        srTitle={t('nav.norms_registry', { defaultValue: 'Codes & Norms' })}
        subtitle={t('norms_registry.subtitle', {
          defaultValue: 'Building codes and standards down to the clause, with citations your records can carry',
        })}
      />
      <DismissibleInfo
        storageKey="norms-registry"
        title={t('norms_registry.intro_title', { defaultValue: 'Cite the clause, not just the code' })}
        links={[
          { label: t('nav.compliance_rule_builder', { defaultValue: 'Compliance Rule Builder' }), onClick: () => navigate('/compliance/builder') },
          { label: t('nav.eir_matrix', { defaultValue: 'Requirements' }), onClick: () => navigate('/requirements/matrix') },
        ]}
      >
        {t('norms_registry.intro_body', {
          defaultValue:
            'Set which norms apply to each project, search them by words or clause number, and cite clauses from requirements, compliance rules, NCRs and inspections. Projects relying on a superseded norm are flagged.',
        })}
      </DismissibleInfo>
      <KpiBand
        columns={4}
        items={[
          { key: 'docs', label: t('norms_registry.kpi.documents', { defaultValue: 'Documents' }), value: stats.data?.documents ?? '—' },
          { key: 'clauses', label: t('norms_registry.kpi.clauses', { defaultValue: 'Clauses' }), value: stats.data?.clauses ?? '—' },
          { key: 'countries', label: t('norms_registry.kpi.countries', { defaultValue: 'Countries' }), value: stats.data?.countries ?? '—' },
          {
            key: 'superseded',
            label: t('norms_registry.kpi.superseded', { defaultValue: 'Superseded' }),
            value: stats.data?.superseded ?? '—',
            tone: stats.data?.superseded ? 'warning' : undefined,
          },
        ]}
      />
      {empty && tab !== 'import' ? (
        <EmptyState
          icon={<Library className="h-6 w-6" />}
          title={t('norms_registry.empty.title', { defaultValue: 'No norms in the registry yet' })}
          description={t('norms_registry.empty.body', {
            defaultValue:
              'Install a starter preset or import your own norms as a JSON/CSV pack or a PDF/DOCX. Full texts are kept only where the licence allows; otherwise references and summaries.',
          })}
          action={{ label: t('norms_registry.empty.action', { defaultValue: 'Install or import norms' }), onClick: () => setTab('import') }}
        />
      ) : (
        <>
          <TabBar
            tabs={tabs}
            activeId={tab}
            onChange={setTab}
            ariaLabel={t('nav.norms_registry', { defaultValue: 'Codes & Norms' })}
          />
          {tab === 'browse' && <BrowseTab documentId={documentId} clauseId={clauseId} />}
          {tab === 'search' && <SearchTab projectId={projectId} />}
          {tab === 'project' && <ApplicabilityTab projectId={projectId} />}
          {tab === 'import' && <ImportTab />}
        </>
      )}
    </div>
  );
}
