// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Document agent: read one contract, specification or RFI closely.
 *
 * Flow: pick a document (contracts first) -> the agent lists the risk flags and the key clauses it
 * found, each with the exact sentence and where it is (page and paragraph, or table cell) -> ask a
 * question; the answer is only sentences tied to a page and paragraph, or a plain refusal.
 *
 * Every citation chip opens the source at that page. Flags are signals for a person, not advice.
 */
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import clsx from 'clsx';
import { AlertTriangle, BookOpenText, FileSearch, FileText, Info, Loader2, MessageCircleQuestion, Quote, Search, ShieldCheck } from 'lucide-react';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { Badge, Button, EmptyState } from '@/shared/ui';
import { ErrorState } from '@/shared/ui/ErrorState';
import { fmtList } from '@/shared/lib/formatters';
import { PageHeader } from '@/shared/ui/PageHeader';
import { Skeleton } from '@/shared/ui/Skeleton';
import { documentAgentApi, type AgentSource, type Answer, type Citation, type Flag } from './api';
import { CATEGORY_LABEL, REFUSAL, citationHref, clauseSummary, locatorText } from './lib';

const SEVERITY: Record<Flag['severity'], { cls: string; label: [string, string] }> = {
  high: { cls: 'border-semantic-error/30 bg-semantic-error/5', label: ['document_agent.high', 'High'] },
  medium: { cls: 'border-semantic-warning/30 bg-semantic-warning/5', label: ['document_agent.medium', 'Medium'] },
  low: { cls: 'border-border-light bg-surface-secondary', label: ['document_agent.low', 'Low'] },
};

function CitationChip({ c, link }: { c: Citation; link: string }) {
  return (
    <figure className="mt-2 rounded-lg border-l-2 border-oe-blue/60 bg-surface-secondary/60 py-1.5 pl-3 pr-2">
      <blockquote className="text-xs leading-relaxed text-content-secondary">
        <Quote className="mr-1 inline h-3 w-3 -translate-y-0.5 text-content-tertiary" aria-hidden />
        {c.quote}
      </blockquote>
      <figcaption className="mt-1">
        <Link
          to={citationHref(c, link)}
          className="inline-flex items-center gap-1 rounded text-2xs font-medium text-oe-blue hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
        >
          <FileText className="h-3 w-3" aria-hidden />
          {locatorText(c)}
        </Link>
      </figcaption>
    </figure>
  );
}

function SourcePicker({ items, value, onPick }: { items: AgentSource[]; value: string | null; onPick: (s: AgentSource) => void }) {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const shown = useMemo(() => items.filter((s) => s.title.toLowerCase().includes(q.trim().toLowerCase())), [items, q]);
  const groups = useMemo(() => {
    const out = new Map<string, AgentSource[]>();
    for (const s of shown) out.set(s.category, [...(out.get(s.category) ?? []), s]);
    return [...out.entries()];
  }, [shown]);
  return (
    <div className="space-y-2">
      <label className="relative block">
        <span className="sr-only">{t('document_agent.filter', { defaultValue: 'Filter documents' })}</span>
        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-content-tertiary" aria-hidden />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder={t('document_agent.filter', { defaultValue: 'Filter documents' })}
          className="h-9 w-full rounded-lg border border-border-light bg-surface-primary pl-8 pr-2 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
        />
      </label>
      <div className="max-h-[60vh] space-y-3 overflow-y-auto pr-1">
        {groups.map(([cat, list]) => (
          <div key={cat}>
            <p className="px-2 pb-1 text-2xs font-semibold uppercase tracking-wide text-content-tertiary">{cat}</p>
            <ul className="space-y-0.5">
              {list.map((s) => (
                <li key={`${s.kind}:${s.id}`}>
                  <button
                    type="button"
                    onClick={() => onPick(s)}
                    aria-current={value === s.id ? 'true' : undefined}
                    className={clsx(
                      'w-full truncate rounded-lg px-2 py-1.5 text-left text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                      value === s.id ? 'bg-oe-blue/10 font-medium text-content-primary' : 'text-content-secondary hover:bg-surface-secondary',
                    )}
                    title={s.title}
                  >
                    {s.title}
                    {s.revision && <span className="ml-1 text-2xs text-content-tertiary">{s.revision}</span>}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
        {!shown.length && <p className="px-2 text-xs text-content-tertiary">{t('document_agent.no_match', { defaultValue: 'Nothing matches.' })}</p>}
      </div>
    </div>
  );
}

function AnswerView({ answer }: { answer: Answer }) {
  const { t } = useTranslation();
  if (answer.status === 'refused') {
    return (
      <div role="status" className="flex gap-2 rounded-xl border border-border-light bg-surface-secondary p-4 text-sm">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-content-tertiary" aria-hidden />
        <div>
          <p className="font-medium text-content-primary">{t('document_agent.refused', { defaultValue: 'No cited answer' })}</p>
          <p className="text-content-secondary">
            {t(`document_agent.refusal.${answer.reason ?? 'no_citation'}`, { defaultValue: REFUSAL[answer.reason ?? 'no_citation'] })}
          </p>
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-2xs text-content-tertiary">
        {answer.mode === 'generated'
          ? t('document_agent.mode_generated', { defaultValue: 'Written by AI; every sentence was checked against the quoted paragraph.' })
          : t('document_agent.mode_extractive', { defaultValue: 'Quoted from the document.' })}
        {answer.dropped.length > 0 &&
          ` ${t('document_agent.dropped', { defaultValue: '{{n}} uncited statement(s) were removed.', n: answer.dropped.length })}`}
      </p>
      <ol className="space-y-3">
        {answer.claims.map((c, i) => (
          <li key={i} className="text-sm text-content-primary">
            {c.text}
            {c.citations.map((cit, j) => (
              <CitationChip key={j} c={cit} link={answer.source.link} />
            ))}
          </li>
        ))}
      </ol>
    </div>
  );
}

export function DocumentAgentPage() {
  const { t, i18n } = useTranslation();
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const [picked, setPicked] = useState<AgentSource | null>(null);
  const [question, setQuestion] = useState('');

  const sources = useQuery({
    queryKey: ['document-agent-sources', projectId],
    queryFn: () => documentAgentApi.sources(projectId!),
    enabled: !!projectId,
  });
  useEffect(() => {
    if (!picked && sources.data?.items.length) setPicked(sources.data.items[0]!);
  }, [sources.data, picked]);

  const analysis = useQuery({
    queryKey: ['document-agent-analysis', projectId, picked?.kind, picked?.id],
    queryFn: () => documentAgentApi.analyze({ project_id: projectId!, kind: picked!.kind, source_id: picked!.id }),
    enabled: !!projectId && !!picked,
  });
  const ask = useMutation({
    mutationFn: () =>
      documentAgentApi.ask({ project_id: projectId!, kind: picked!.kind, source_id: picked!.id, question, locale: i18n.language ?? 'en' }),
  });
  useEffect(() => ask.reset(), [picked?.id]); // eslint-disable-line react-hooks/exhaustive-deps -- a new document clears the old answer

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (question.trim().length >= 2 && picked) ask.mutate();
  };
  const a = analysis.data;

  return (
    <div className="space-y-5 pb-10 animate-fade-in">
      <PageHeader
        srTitle={t('document_agent.title', { defaultValue: 'Document agent' })}
        subtitle={t('document_agent.subtitle', {
          defaultValue: 'Read a contract, specification or RFI closely. Every clause, flag and answer quotes the page and paragraph it comes from.',
        })}
      />
      {!projectId ? (
        <EmptyState icon={<BookOpenText className="h-8 w-8" />} title={t('document_agent.no_project', { defaultValue: 'Open a project first' })} />
      ) : sources.isError ? (
        <ErrorState title={t('document_agent.sources_failed', { defaultValue: 'Could not list the documents' })} onRetry={() => sources.refetch()} />
      ) : sources.isLoading ? (
        <Skeleton className="h-96 w-full" />
      ) : !sources.data?.items.length ? (
        <EmptyState
          icon={<FileSearch className="h-8 w-8" />}
          title={t('document_agent.empty', { defaultValue: 'No readable documents yet' })}
          description={t('document_agent.empty_hint', { defaultValue: 'Upload a contract or specification as a text PDF, or record an RFI.' })}
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[280px_minmax(0,1fr)] 2xl:grid-cols-[280px_minmax(0,1fr)_420px]">
          <aside aria-label={t('document_agent.documents', { defaultValue: 'Documents' })}>
            <SourcePicker items={sources.data.items} value={picked?.id ?? null} onPick={setPicked} />
          </aside>

          <section aria-labelledby="da-findings" className="min-w-0 space-y-4">
            <div className="flex flex-wrap items-baseline gap-x-3">
              <h2 id="da-findings" className="truncate text-base font-semibold text-content-primary">{picked?.title}</h2>
              {a?.status === 'ok' && (
                <span className="text-2xs text-content-tertiary">
                  {t('document_agent.read', { defaultValue: '{{p}} pages, {{u}} paragraphs and cells read', p: a.pages ?? 0, u: a.units })}
                </span>
              )}
            </div>
            {analysis.isLoading ? (
              <div className="space-y-2">
                <Skeleton className="h-20 w-full" />
                <Skeleton className="h-20 w-full" />
              </div>
            ) : analysis.isError ? (
              <ErrorState title={t('document_agent.analysis_failed', { defaultValue: 'Could not read this document' })} onRetry={() => analysis.refetch()} />
            ) : a?.status === 'no_text' ? (
              <EmptyState icon={<FileText className="h-7 w-7" />} title={t('document_agent.no_text', { defaultValue: 'No readable text' })} description={REFUSAL.no_text} />
            ) : a ? (
              <>
                <div>
                  <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-content-primary">
                    <AlertTriangle className="h-4 w-4 text-semantic-warning" aria-hidden />
                    {t('document_agent.flags', { defaultValue: 'Risk flags' })}
                    <Badge variant={a.flags.some((f) => f.severity === 'high') ? 'error' : 'neutral'} size="sm">{a.flags.length}</Badge>
                  </h3>
                  {a.flags.length === 0 ? (
                    <p className="rounded-xl bg-surface-secondary p-3 text-xs text-content-secondary">
                      {t('document_agent.no_flags', { defaultValue: 'No flags in the clauses found. Absence of a flag is not a clean bill of health.' })}
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {a.flags.map((f, i) => (
                        <li key={i} className={clsx('rounded-xl border p-3', SEVERITY[f.severity].cls)}>
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={f.severity === 'high' ? 'error' : f.severity === 'medium' ? 'warning' : 'neutral'} size="sm">
                              {t(SEVERITY[f.severity].label[0], { defaultValue: SEVERITY[f.severity].label[1] })}
                            </Badge>
                            <span className="text-sm font-medium text-content-primary">{f.message}</span>
                          </div>
                          {f.citations.map((c, j) => (
                            <CitationChip key={j} c={c} link={a.source.link} />
                          ))}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <h3 className="mb-2 text-sm font-semibold text-content-primary">{t('document_agent.clauses', { defaultValue: 'Key clauses' })}</h3>
                  <dl className="divide-y divide-border-light rounded-xl border border-border-light">
                    {a.clauses.map((c, i) => (
                      <div key={i} className="grid gap-1 p-3 sm:grid-cols-[180px_minmax(0,1fr)] sm:gap-4">
                        <dt className="text-xs font-medium text-content-secondary">
                          {t(`document_agent.cat.${c.category}`, { defaultValue: CATEGORY_LABEL[c.category] ?? c.category })}
                          {clauseSummary(c) && <span className="mt-0.5 block font-semibold text-content-primary">{clauseSummary(c)}</span>}
                        </dt>
                        <dd className="min-w-0">
                          {c.citations.map((cit, j) => (
                            <CitationChip key={j} c={cit} link={a.source.link} />
                          ))}
                        </dd>
                      </div>
                    ))}
                    {a.not_found.length > 0 && (
                      <div className="flex gap-2 p-3 text-xs text-content-tertiary">
                        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                        <span>
                          {t('document_agent.not_found', { defaultValue: 'Not found in this document:' })}{' '}
                          {fmtList(a.not_found.map((k) => CATEGORY_LABEL[k] ?? k))}
                        </span>
                      </div>
                    )}
                  </dl>
                </div>
              </>
            ) : null}
          </section>

          <section aria-labelledby="da-ask" className="min-w-0 space-y-3 lg:col-start-2 2xl:col-start-auto">
            <h2 id="da-ask" className="flex items-center gap-2 text-sm font-semibold text-content-primary">
              <MessageCircleQuestion className="h-4 w-4 text-oe-blue" aria-hidden />
              {t('document_agent.ask', { defaultValue: 'Ask this document' })}
            </h2>
            <form onSubmit={submit} className="flex gap-2">
              <label className="min-w-0 flex-1">
                <span className="sr-only">{t('document_agent.question', { defaultValue: 'Question' })}</span>
                <input
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  maxLength={2000}
                  placeholder={t('document_agent.placeholder', { defaultValue: 'e.g. When is retention released?' })}
                  className="h-10 w-full rounded-xl border border-border-light bg-surface-primary px-3 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
                />
              </label>
              <Button type="submit" disabled={question.trim().length < 2 || !picked} loading={ask.isPending}>
                {t('document_agent.ask_button', { defaultValue: 'Ask' })}
              </Button>
            </form>
            <div aria-live="polite">
              {ask.isPending && (
                <p className="flex items-center gap-2 text-xs text-content-tertiary">
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
                  {t('document_agent.reading', { defaultValue: 'Reading the document…' })}
                </p>
              )}
              {ask.isError && <ErrorState compact title={t('document_agent.ask_failed', { defaultValue: 'Could not ask the document' })} onRetry={() => ask.mutate()} />}
              {ask.data && <AnswerView answer={ask.data} />}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

export default DocumentAgentPage;
