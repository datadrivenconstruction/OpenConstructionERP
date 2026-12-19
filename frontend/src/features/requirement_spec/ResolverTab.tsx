// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Element matching: the requirements whose elements nobody has settled yet.
// Several suggestions (ambiguous), one suggestion, none, or set aside as not
// applicable. A suggestion made by the extraction or by AI carries its
// confidence and counts only once a person confirms it here.

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Ban, CheckCircle2, Crosshair, RotateCcw, Target as TargetIcon } from 'lucide-react';

import { Badge, Button, Card, ConfidenceBadge, EmptyState, ErrorState } from '@/shared/ui';
import { SkeletonTable } from '@/shared/ui/SkeletonLoader';
import { useToastStore } from '@/stores/useToastStore';

import {
  SELECTOR_KINDS,
  getResolution,
  linkTarget,
  refusalText,
  reqSpecKeys,
  resolveRequirement,
  type ArticleSummary,
  type ResolutionItem,
  type ResolutionState,
  type SelectorKind,
} from './api';
import { RESOLUTION_STATE_TONE, requirementText, resolutionStateLabel, selectorText, type TFn } from './labels';

type Filter = 'open' | ResolutionState;
const FILTERS: Filter[] = ['open', 'ambiguous', 'suggested', 'missing', 'not_applicable'];

interface Props {
  projectId: string;
  articles: ArticleSummary[];
}

export function ResolverTab({ projectId, articles }: Props) {
  const { t } = useTranslation();
  const tt = t as TFn;
  const [filter, setFilter] = useState<Filter>('open');
  const q = useQuery({ queryKey: reqSpecKeys.resolution(projectId), queryFn: () => getResolution(projectId) });

  const items = useMemo(() => {
    const all = q.data?.items ?? [];
    return filter === 'open' ? all.filter((i) => i.state !== 'not_applicable') : all.filter((i) => i.state === filter);
  }, [q.data, filter]);

  if (q.isLoading) return <SkeletonTable rows={4} columns={4} />;
  if (q.isError) {
    return (
      <ErrorState
        title={t('requirementSpec.resolution.load_failed', { defaultValue: 'The element matching could not be loaded' })}
        hint={refusalText(q.error)}
        onRetry={() => void q.refetch()}
      />
    );
  }
  const counts = q.data?.counts;
  const countOf = (f: Filter) =>
    !counts ? 0 : f === 'open' ? counts.ambiguous + counts.suggested + counts.missing : counts[f];

  return (
    <Card padding="none" data-testid="reqspec-resolver">
      <div className="space-y-3 p-3">
        <div>
          <h3 className="oe-card-title">{t('requirementSpec.resolution.title', { defaultValue: 'Element matching' })}</h3>
          <p className="text-sm text-content-secondary">
            {t('requirementSpec.resolution.subtitle', {
              defaultValue:
                'Each requirement must say which elements it applies to. Suggestions were made automatically and show their confidence: confirm the right one, pick the elements yourself, or mark the requirement as not applicable.',
            })}
          </p>
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label={t('common.filter', { defaultValue: 'Filter' })}>
          {FILTERS.map((f) => (
            <Button
              key={f}
              size="sm"
              variant={filter === f ? 'primary' : 'secondary'}
              aria-pressed={filter === f}
              onClick={() => setFilter(f)}
              data-testid={`reqspec-resolver-filter-${f}`}
            >
              {f === 'open' ? t('requirementSpec.resolution.state.open', { defaultValue: 'Open' }) : resolutionStateLabel(tt, f)}
              <span className="ms-1 tabular-nums opacity-80">{countOf(f)}</span>
            </Button>
          ))}
        </div>
      </div>
      {items.length === 0 ? (
        <EmptyState
          icon={<TargetIcon size={28} />}
          title={
            filter === 'open'
              ? t('requirementSpec.resolution.empty_title', { defaultValue: 'Every requirement is matched to its elements' })
              : t('requirementSpec.resolution.empty_filter', { defaultValue: 'Nothing in this group' })
          }
        />
      ) : (
        <ul className="divide-y divide-border-light" data-testid="reqspec-resolver-items">
          {items.map((item) => (
            <ResolutionRow key={item.requirement.id} projectId={projectId} item={item} articles={articles} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function ResolutionRow({ projectId, item, articles }: { projectId: string; item: ResolutionItem; articles: ArticleSummary[] }) {
  const { t } = useTranslation();
  const tt = t as TFn;
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const reqId = item.requirement.id;
  const [chosen, setChosen] = useState<string[]>(item.candidates.length === 1 ? [item.candidates[0]!.target_id] : []);
  const [mode, setMode] = useState<'pick' | 'na' | null>(null);
  const [note, setNote] = useState('');
  const [articleId, setArticleId] = useState(item.candidates[0]?.article_id ?? articles[0]?.id ?? '');
  const [kind, setKind] = useState<SelectorKind>('element_key');
  const [refs, setRefs] = useState('');
  const done = () => {
    setMode(null);
    void qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
  };
  const fail = (e: unknown) => addToast({ type: 'error', title: refusalText(e) });

  const confirm = useMutation({
    mutationFn: () => resolveRequirement(projectId, reqId, { action: 'confirm', target_ids: chosen }),
    onSuccess: done,
    onError: fail,
  });
  const setAside = useMutation({
    mutationFn: (action: 'not_applicable' | 'reopen') => resolveRequirement(projectId, reqId, { action, note: note.trim() }),
    onSuccess: done,
    onError: fail,
  });
  const refList = kind === 'any' ? [''] : refs.split(/[\n,;]+/).map((r) => r.trim()).filter(Boolean);
  const pick = useMutation({
    mutationFn: async () => {
      const ids: string[] = [];
      for (const ref of refList) {
        ids.push((await linkTarget(projectId, articleId, { requirement_id: reqId, selector_kind: kind, selector_ref: ref })).id);
      }
      return resolveRequirement(projectId, reqId, { action: 'confirm', target_ids: ids });
    },
    onSuccess: () => {
      setRefs('');
      done();
    },
    onError: (e) => {
      fail(e);
      void qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
    },
  });
  const busy = confirm.isPending || setAside.isPending || pick.isPending;
  const toggle = (id: string) => setChosen((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  return (
    <li className="space-y-2 p-3" data-testid={`reqspec-resolution-${reqId}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-medium text-content-primary">{requirementText(tt, item.requirement)}</div>
          {item.requirement.source_ref ? <div className="text-xs text-content-tertiary">{item.requirement.source_ref}</div> : null}
          {item.state === 'not_applicable' && item.note ? <div className="text-xs text-content-secondary">{item.note}</div> : null}
        </div>
        <Badge size="sm" variant={RESOLUTION_STATE_TONE[item.state]}>{resolutionStateLabel(tt, item.state)}</Badge>
      </div>

      {item.candidates.length ? (
        <fieldset className="space-y-1">
          <legend className="oe-label">{t('requirementSpec.resolution.suggestions', { defaultValue: 'Suggested elements' })}</legend>
          {item.candidates.map((c) => (
            <label key={c.target_id} className="flex flex-wrap items-center gap-2 text-sm">
              <input type="checkbox" checked={chosen.includes(c.target_id)} onChange={() => toggle(c.target_id)} disabled={busy} />
              <span className="font-medium">{c.article_code}</span>
              <span className="text-content-secondary">{selectorText(tt, c.selector_kind, c.selector_ref)}</span>
              {c.confidence != null ? <ConfidenceBadge score={c.confidence} showScore size="sm" /> : null}
            </label>
          ))}
        </fieldset>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {item.state === 'not_applicable' ? (
          <Button size="sm" variant="secondary" icon={<RotateCcw size={14} />} loading={setAside.isPending} onClick={() => setAside.mutate('reopen')} data-testid={`reqspec-reopen-${reqId}`}>
            {t('requirementSpec.resolution.reopen', { defaultValue: 'Reopen' })}
          </Button>
        ) : (
          <>
            {item.candidates.length ? (
              <Button
                size="sm"
                variant="primary"
                icon={<CheckCircle2 size={14} />}
                disabled={!chosen.length || busy}
                loading={confirm.isPending}
                onClick={() => confirm.mutate()}
                data-testid={`reqspec-confirm-${reqId}`}
              >
                {t('requirementSpec.resolution.confirm', { defaultValue: 'Confirm selected' })}
              </Button>
            ) : null}
            <Button size="sm" variant="secondary" icon={<Crosshair size={14} />} disabled={busy} onClick={() => setMode(mode === 'pick' ? null : 'pick')} data-testid={`reqspec-pick-${reqId}`}>
              {t('requirementSpec.resolution.pick', { defaultValue: 'Pick elements' })}
            </Button>
            <Button size="sm" variant="ghost" icon={<Ban size={14} />} disabled={busy} onClick={() => setMode(mode === 'na' ? null : 'na')} data-testid={`reqspec-na-${reqId}`}>
              {t('requirementSpec.resolution.not_applicable', { defaultValue: 'Not applicable' })}
            </Button>
          </>
        )}
      </div>

      {mode === 'pick' ? (
        articles.length === 0 ? (
          <p className="text-sm text-semantic-warning">{t('requirementSpec.resolution.no_articles', { defaultValue: 'Create an article first: elements are matched through an article.' })}</p>
        ) : (
          <div className="grid gap-2 sm:grid-cols-3" data-testid={`reqspec-pick-form-${reqId}`}>
            <label className="space-y-1">
              <span className="oe-label">{t('requirementSpec.articles.article', { defaultValue: 'Article' })}</span>
              <select className="oe-select w-full" value={articleId} onChange={(e) => setArticleId(e.target.value)}>
                {articles.map((a) => (
                  <option key={a.id} value={a.id}>{a.title ? `${a.code} · ${a.title}` : a.code}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="oe-label">{t('requirementSpec.resolution.addressed_by', { defaultValue: 'Elements addressed by' })}</span>
              <select className="oe-select w-full" value={kind} onChange={(e) => setKind(e.target.value as SelectorKind)}>
                {SELECTOR_KINDS.map((k) => (
                  <option key={k} value={k}>{t(`requirementSpec.selector.${k}`, { defaultValue: k })}</option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="oe-label">{t('requirementSpec.resolution.elements', { defaultValue: 'Elements, one per line' })}</span>
              <textarea
                className="oe-input w-full"
                rows={2}
                value={refs}
                disabled={kind === 'any'}
                placeholder={kind === 'ifc_class' ? 'IfcWall' : kind === 'element_key' ? 'wall.ext.*' : ''}
                onChange={(e) => setRefs(e.target.value)}
                data-testid={`reqspec-pick-refs-${reqId}`}
              />
            </label>
            <div className="sm:col-span-3">
              <Button size="sm" variant="primary" loading={pick.isPending} disabled={!articleId || !refList.length || busy} onClick={() => pick.mutate()} data-testid={`reqspec-pick-save-${reqId}`}>
                {t('requirementSpec.resolution.apply', { defaultValue: 'Apply to these elements' })}
              </Button>
            </div>
          </div>
        )
      ) : null}

      {mode === 'na' ? (
        <div className="flex flex-wrap items-end gap-2">
          <label className="min-w-[16rem] flex-1 space-y-1">
            <span className="oe-label">{t('requirementSpec.resolution.reason', { defaultValue: 'Reason (optional)' })}</span>
            <input className="oe-input w-full" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} data-testid={`reqspec-na-note-${reqId}`} />
          </label>
          <Button size="sm" variant="primary" loading={setAside.isPending} onClick={() => setAside.mutate('not_applicable')} data-testid={`reqspec-na-save-${reqId}`}>
            {t('requirementSpec.resolution.mark_na', { defaultValue: 'Mark not applicable' })}
          </Button>
        </div>
      ) : null}
    </li>
  );
}
