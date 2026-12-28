// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The specification of one article: the requirements linked to it (a suggested
// link waits for a person to confirm it, with the confidence it came with), what
// the validation rules say, the releases with the date each was issued and their
// printable sheet, the BOQ items of each requirement, and the verification of the
// current release.

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Check, Download, Link2, Send, ShieldCheck, Trash2 } from 'lucide-react';

import { fetchRequirementSetDetail, type Requirement } from '@/features/requirements/api';
import { Badge, Button, ConfidenceBadge, DateDisplay, SideDrawer } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';

import {
  OUTCOMES,
  SELECTOR_KINDS,
  VERIFICATION_METHODS,
  confirmTarget,
  downloadReleaseSheet,
  getArticle,
  getRelease,
  linkTarget,
  listVerifications,
  recordVerification,
  refusalText,
  releaseArticle,
  removeTarget,
  reqSpecKeys,
  type Article,
  type Outcome,
  type Release,
  type SelectorKind,
} from './api';
import { RequirementBoqItems } from './RequirementBoqItems';
import {
  OUTCOME_TONE,
  RELEASE_STATE_TONE,
  fieldLabel,
  findingText,
  methodLabel,
  outcomeLabel,
  requirementText,
  selectorText,
  type TFn,
} from './labels';

interface Props {
  projectId: string;
  articleId: string;
  setIds: string[];
  onClose: () => void;
}

export function ArticleDrawer({ projectId, articleId, setIds, onClose }: Props) {
  const { t, i18n } = useTranslation();
  const tt = t as TFn;
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const articleQ = useQuery({ queryKey: reqSpecKeys.article(projectId, articleId), queryFn: () => getArticle(projectId, articleId) });
  const article = articleQ.data;
  const refresh = () => qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
  const fail = (e: unknown) => addToast({ type: 'error', title: refusalText(e) });

  const confirm = useMutation({ mutationFn: (id: string) => confirmTarget(projectId, id), onSuccess: refresh, onError: fail });
  const remove = useMutation({ mutationFn: (id: string) => removeTarget(projectId, id), onSuccess: refresh, onError: fail });
  const sheet = useMutation({
    mutationFn: (r: Release) => downloadReleaseSheet(projectId, r, article?.code ?? '', i18n.language),
    onError: fail,
  });
  const [note, setNote] = useState('');
  const release = useMutation({
    mutationFn: () => releaseArticle(projectId, articleId, note),
    onSuccess: (r) => {
      setNote('');
      void refresh();
      addToast({ type: 'success', title: t('requirementSpec.release.done', { defaultValue: 'Version {{version}} released', version: r.version_no }) });
    },
    onError: fail,
  });

  // A finding names a target as "<article>:<requirement id>": show the requirement instead of the id.
  const refText = (ref: string) => {
    const reqId = ref.includes(':') ? ref.slice(ref.indexOf(':') + 1) : '';
    const req = article?.targets.find((x) => x.requirement_id === reqId)?.requirement;
    return req ? requirementText(tt, req) : ref;
  };
  const findings = article ? [...article.findings, ...article.source_findings] : [];
  const errors = findings.filter((f) => f.severity === 'error').length;

  return (
    <SideDrawer
      open
      onClose={onClose}
      widthClass="w-full sm:max-w-3xl"
      title={article ? `${article.code}${article.title ? ` · ${article.title}` : ''}` : t('common.loading', { defaultValue: 'Loading...' })}
      subtitle={
        article ? (
          <span className="flex flex-wrap items-center gap-2">
            <Badge size="sm">{t(`requirementSpec.article_kind.${article.article_kind}`, { defaultValue: article.article_kind })}</Badge>
            <Badge size="sm" variant={RELEASE_STATE_TONE[article.release_state]} >
              {t(`requirementSpec.release_state.${article.release_state}`, { defaultValue: article.release_state })}
            </Badge>
          </span>
        ) : undefined
      }
    >
      {articleQ.isError ? (
        <p className="text-sm text-semantic-error">{refusalText(articleQ.error)}</p>
      ) : !article ? null : (
        <div className="space-y-6" data-testid="reqspec-article-drawer">
          {article.description ? <p className="text-sm text-content-secondary">{article.description}</p> : null}

          {findings.length ? (
            <section className="space-y-1" data-testid="reqspec-findings">
              {findings.map((f, i) => (
                <p key={`${f.code}-${f.ref}-${i}`} className={`flex items-start gap-2 text-sm ${f.severity === 'error' ? 'text-semantic-error' : 'text-semantic-warning'}`}>
                  <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                  {findingText(tt, f, refText(f.ref))}
                </p>
              ))}
            </section>
          ) : null}

          <section className="space-y-2">
            <h4 className="oe-section-title">{t('requirementSpec.targets.title', { defaultValue: 'Requirements of this article' })}</h4>
            {article.targets.length === 0 ? (
              <p className="text-sm text-content-tertiary">{t('requirementSpec.targets.empty', { defaultValue: 'No requirement linked yet.' })}</p>
            ) : (
              <ul className="divide-y divide-border-light rounded-xl border border-border-light" data-testid="reqspec-targets">
                {article.targets.map((target) => (
                  <li key={target.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
                    <div className="min-w-0 flex-1">
                      <div className="text-content-primary">{target.requirement ? requirementText(tt, target.requirement) : target.requirement_id}</div>
                      <div className="text-xs text-content-tertiary">
                        {selectorText(tt, target.selector_kind, target.selector_ref)}
                        {target.requirement?.source_ref ? ` · ${target.requirement.source_ref}` : ''}
                      </div>
                    </div>
                    {target.link_source !== 'manual' ? (
                      <Badge size="sm" variant="purple">{t(`requirementSpec.link_source.${target.link_source}`, { defaultValue: target.link_source })}</Badge>
                    ) : null}
                    {target.confidence != null ? <ConfidenceBadge score={target.confidence} showScore size="sm" /> : null}
                    {target.confirmed ? (
                      <Badge size="sm" variant="success" icon={Check}>{t('requirementSpec.targets.confirmed', { defaultValue: 'Confirmed' })}</Badge>
                    ) : (
                      <Button size="sm" variant="primary" loading={confirm.isPending && confirm.variables === target.id} onClick={() => confirm.mutate(target.id)} data-testid={`reqspec-confirm-${target.id}`}>
                        {t('common.confirm', { defaultValue: 'Confirm' })}
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Trash2 size={14} />}
                      aria-label={t('common.remove', { defaultValue: 'Remove' })}
                      onClick={() => remove.mutate(target.id)}
                    />
                    {target.confirmed ? (
                      <RequirementBoqItems
                        projectId={projectId}
                        articleId={article.id}
                        requirementId={target.requirement_id}
                        items={article.boq_links?.[target.requirement_id] ?? []}
                        onChanged={refresh}
                      />
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
            <LinkForm projectId={projectId} article={article} setIds={setIds} onDone={refresh} />
          </section>

          <section className="space-y-2">
            <h4 className="oe-section-title">{t('requirementSpec.releases.title', { defaultValue: 'Releases' })}</h4>
            {article.releases.length ? (
              <table className="oe-table oe-table-compact w-full" data-testid="reqspec-releases">
                <thead>
                  <tr>
                    <th className="text-start">{t('requirementSpec.field.version', { defaultValue: 'Version' })}</th>
                    <th className="text-start">{t('requirementSpec.field.released_on', { defaultValue: 'Released on' })}</th>
                    <th className="text-end">{t('requirementSpec.field.lines', { defaultValue: 'Lines' })}</th>
                    <th className="text-start">{t('common.status', { defaultValue: 'Status' })}</th>
                    <th className="text-start">{t('common.notes', { defaultValue: 'Notes' })}</th>
                    <th><span className="sr-only">{t('requirementSpec.sheet.title', { defaultValue: 'Specification sheet' })}</span></th>
                  </tr>
                </thead>
                <tbody>
                  {article.releases.map((r) => (
                    <tr key={r.id}>
                      <td className="font-medium">{r.version_no}</td>
                      <td><DateDisplay value={r.released_at} format="datetime" /></td>
                      <td className="text-end tabular-nums">{r.line_count}</td>
                      <td>
                        <Badge size="sm" variant={r.status === 'current' ? 'success' : 'neutral'}>
                          {t(`requirementSpec.release_status.${r.status}`, { defaultValue: r.status })}
                        </Badge>
                      </td>
                      <td className="text-content-secondary">{r.note}</td>
                      <td className="text-end">
                        <Button
                          size="sm"
                          variant="secondary"
                          icon={<Download size={14} />}
                          loading={sheet.isPending && sheet.variables?.id === r.id}
                          onClick={() => sheet.mutate(r)}
                          data-testid={`reqspec-sheet-${r.version_no}`}
                        >
                          {t('requirementSpec.sheet.title', { defaultValue: 'Specification sheet' })}
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="text-sm text-content-tertiary">{t('requirementSpec.releases.empty', { defaultValue: 'Not released yet. A release fixes the specification the article is built to.' })}</p>
            )}
            {article.release_state !== 'current' ? (
              <div className="flex flex-wrap items-center gap-2">
                <input
                  className="oe-input min-w-0 flex-1"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={t('requirementSpec.release.note_placeholder', { defaultValue: 'What changed (optional)' })}
                />
                <Button
                  variant="primary"
                  icon={<Send size={16} />}
                  loading={release.isPending}
                  disabled={errors > 0}
                  disabledReason={errors > 0 ? t('requirementSpec.release.blocked', { defaultValue: 'Resolve the errors above first' }) : null}
                  onClick={() => release.mutate()}
                  data-testid="reqspec-release"
                >
                  {t('requirementSpec.action.release', { defaultValue: 'Release' })}
                </Button>
              </div>
            ) : null}
          </section>

          <VerificationSection projectId={projectId} article={article} />
        </div>
      )}
    </SideDrawer>
  );
}

/* ── Link a requirement ──────────────────────────────────────────────── */

function LinkForm({ projectId, article, setIds, onDone }: { projectId: string; article: Article; setIds: string[]; onDone: () => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [reqId, setReqId] = useState('');
  const [kind, setKind] = useState<SelectorKind>('any');
  const [ref, setRef] = useState('');
  const reqsQ = useQuery({
    queryKey: ['requirement-spec', projectId, 'requirements', setIds],
    queryFn: async () => (await Promise.all(setIds.map((id) => fetchRequirementSetDetail(id)))).flatMap((s) => s.requirements),
    enabled: open && setIds.length > 0,
  });
  const linked = useMemo(() => new Set(article.targets.map((x) => x.requirement_id)), [article.targets]);
  const options: Requirement[] = (reqsQ.data ?? []).filter((r) => !linked.has(r.id));
  const link = useMutation({
    mutationFn: () => linkTarget(projectId, article.id, { requirement_id: reqId, selector_kind: kind, selector_ref: kind === 'any' ? '' : ref.trim() }),
    onSuccess: () => {
      setReqId('');
      setRef('');
      onDone();
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  if (!open) {
    return (
      <Button size="sm" variant="secondary" icon={<Link2 size={14} />} disabled={!setIds.length} disabledReason={!setIds.length ? t('requirementSpec.link.no_sources', { defaultValue: 'Read a source first' }) : null} onClick={() => setOpen(true)} data-testid="reqspec-link-open">
        {t('requirementSpec.action.link', { defaultValue: 'Link a requirement' })}
      </Button>
    );
  }
  return (
    <div className="grid gap-2 rounded-xl border border-border-light p-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_auto]" data-testid="reqspec-link-form">
      <select className="oe-select" value={reqId} onChange={(e) => setReqId(e.target.value)} aria-label={t('requirementSpec.field.requirement', { defaultValue: 'Requirement' })}>
        <option value="">{t('requirementSpec.link.pick', { defaultValue: 'Pick a requirement' })}</option>
        {options.map((r) => (
          <option key={r.id} value={r.id}>{requirementText(t as TFn, r)}</option>
        ))}
      </select>
      <select className="oe-select" value={kind} onChange={(e) => setKind(e.target.value as SelectorKind)} aria-label={t('requirementSpec.field.applies_to', { defaultValue: 'Applies to' })}>
        {SELECTOR_KINDS.map((k) => (
          <option key={k} value={k}>{t(`requirementSpec.selector.${k}`, { defaultValue: k })}</option>
        ))}
      </select>
      <input
        className="oe-input"
        value={ref}
        disabled={kind === 'any'}
        onChange={(e) => setRef(e.target.value)}
        placeholder={kind === 'ifc_class' ? 'IfcWall' : kind === 'element_key' ? 'W-*' : ''}
        aria-label={t('requirementSpec.field.selector_ref', { defaultValue: 'Element reference' })}
      />
      <Button size="md" variant="primary" loading={link.isPending} disabled={!reqId || (kind !== 'any' && !ref.trim())} onClick={() => link.mutate()}>
        {t('common.add', { defaultValue: 'Add' })}
      </Button>
    </div>
  );
}

/* ── Verification of the current release ────────────────────────────── */

function VerificationSection({ projectId, article }: { projectId: string; article: Article }) {
  const { t } = useTranslation();
  const tt = t as TFn;
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const summary = article.verification;
  const releaseId = summary.release_id;
  const releaseQ = useQuery({
    queryKey: reqSpecKeys.release(projectId, releaseId ?? ''),
    queryFn: () => getRelease(projectId, releaseId!),
    enabled: !!releaseId,
  });
  const listQ = useQuery({
    queryKey: reqSpecKeys.verifications(projectId, article.id),
    queryFn: () => listVerifications(projectId, article.id),
    enabled: !!releaseId,
  });
  const lines = releaseQ.data?.snapshot?.lines ?? [];
  const lineText = (id: string) => {
    const line = lines.find((l) => l.requirement_id === id);
    return line ? requirementText(tt, line) : id;
  };
  const [reqId, setReqId] = useState('');
  const [method, setMethod] = useState<string>('inspection');
  const [outcome, setOutcome] = useState<Outcome>('pass');
  const [actual, setActual] = useState('');
  const [evidence, setEvidence] = useState('');
  const record = useMutation({
    mutationFn: () => recordVerification(projectId, article.id, { requirement_id: reqId, method, outcome, actual_value: actual, evidence_ref: evidence, note: '' }),
    onSuccess: () => {
      setReqId('');
      setActual('');
      setEvidence('');
      void qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  return (
    <section className="space-y-2" data-testid="reqspec-verification">
      <h4 className="oe-section-title">{t('requirementSpec.verification.title', { defaultValue: 'Verification of the current release' })}</h4>
      {!releaseId ? (
        <p className="text-sm text-content-tertiary">{t('requirementSpec.verification.no_release', { defaultValue: 'Release the article first; proof is recorded against a release.' })}</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-2">
            {(['pass', 'fail', 'waived', 'pending', 'unverified'] as const).map((k) => (
              <Badge key={k} size="sm" variant={OUTCOME_TONE[k]}>
                {outcomeLabel(tt, k)}: {summary[k]}
              </Badge>
            ))}
            <span className="text-xs text-content-tertiary self-center">
              {t('requirementSpec.verification.of_total', { defaultValue: 'of {{total}} requirements', total: summary.total })}
            </span>
          </div>
          {(listQ.data?.items ?? []).length ? (
            <table className="oe-table oe-table-compact w-full">
              <thead>
                <tr>
                  <th className="text-start">{t('requirementSpec.field.requirement', { defaultValue: 'Requirement' })}</th>
                  <th className="text-start">{fieldLabel(tt, 'verification_method')}</th>
                  <th className="text-start">{t('requirementSpec.field.outcome', { defaultValue: 'Outcome' })}</th>
                  <th className="text-start">{t('requirementSpec.field.actual', { defaultValue: 'Measured' })}</th>
                  <th className="text-start">{t('common.date', { defaultValue: 'Date' })}</th>
                </tr>
              </thead>
              <tbody>
                {(listQ.data?.items ?? []).map((v) => (
                  <tr key={v.id}>
                    <td>{lineText(v.requirement_id)}</td>
                    <td className="text-content-secondary">{methodLabel(tt, v.method)}</td>
                    <td><Badge size="sm" variant={OUTCOME_TONE[v.outcome] ?? 'neutral'}>{outcomeLabel(tt, v.outcome)}</Badge></td>
                    <td>{v.actual_value}</td>
                    <td><DateDisplay value={v.verified_at} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <div className="grid gap-2 rounded-xl border border-border-light p-3 sm:grid-cols-3">
            <select className="oe-select sm:col-span-3" value={reqId} onChange={(e) => setReqId(e.target.value)} aria-label={t('requirementSpec.field.requirement', { defaultValue: 'Requirement' })}>
              <option value="">{t('requirementSpec.link.pick', { defaultValue: 'Pick a requirement' })}</option>
              {lines.map((l) => (
                <option key={`${l.requirement_id}-${l.selector_kind}-${l.selector_ref}`} value={l.requirement_id}>{requirementText(tt, l)}</option>
              ))}
            </select>
            <select className="oe-select" value={method} onChange={(e) => setMethod(e.target.value)} aria-label={fieldLabel(tt, 'verification_method')}>
              {VERIFICATION_METHODS.map((m) => (
                <option key={m} value={m}>{methodLabel(tt, m)}</option>
              ))}
            </select>
            <select className="oe-select" value={outcome} onChange={(e) => setOutcome(e.target.value as Outcome)} aria-label={t('requirementSpec.field.outcome', { defaultValue: 'Outcome' })}>
              {OUTCOMES.map((o) => (
                <option key={o} value={o}>{outcomeLabel(tt, o)}</option>
              ))}
            </select>
            <input className="oe-input" value={actual} onChange={(e) => setActual(e.target.value)} placeholder={t('requirementSpec.field.actual', { defaultValue: 'Measured' })} />
            <input className="oe-input sm:col-span-2" value={evidence} onChange={(e) => setEvidence(e.target.value)} placeholder={t('requirementSpec.field.evidence', { defaultValue: 'Evidence (document, photo, report)' })} />
            <Button variant="secondary" icon={<ShieldCheck size={16} />} loading={record.isPending} disabled={!reqId} onClick={() => record.mutate()}>
              {t('requirementSpec.action.record', { defaultValue: 'Record result' })}
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
