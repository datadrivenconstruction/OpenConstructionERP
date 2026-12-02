// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Project skills: the agreed rules of a project, kept by document controllers and read by every agent.
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList, getIntlLocale } from '@/shared/lib/formatters';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookCheck, FlaskConical, History, Pencil, Plus, Sparkles, Trash2 } from 'lucide-react';
import clsx from 'clsx';

import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { Button, EmptyState } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { CollapsibleSection } from '@/shared/ui/CollapsibleSection';
import { WideModal } from '@/shared/ui/WideModal';
import { catalogueApi } from '@/features/ai-agents/catalogueApi';
import {
  SKILL_KINDS,
  parseRule,
  projectSkillsApi,
  ruleToText,
  tryPassed,
  type ProjectSkill,
  type SkillDraft,
  type SkillKind,
  type TryResult,
} from './api';

const EMPTY: SkillDraft = {
  key: '',
  kind: 'custom',
  title: '',
  rule: {},
  instructions: '',
  examples: [],
  priority: 50,
  is_active: true,
};

function TryPanel({ kind, rule }: { kind: SkillKind; rule: Record<string, unknown> | null }) {
  const { t } = useTranslation();
  const [sample, setSample] = useState('');
  const [result, setResult] = useState<TryResult | null>(null);
  const run = useMutation({
    mutationFn: () => projectSkillsApi.tryRule({ kind, rule: rule ?? {} }, sample),
    onSuccess: setResult,
  });
  const hint =
    kind === 'sheet_set'
      ? t('project_skills.try_hint_sheets', { defaultValue: 'Sheet numbers, separated by commas' })
      : kind === 'status_codes'
        ? t('project_skills.try_hint_status', { defaultValue: 'state/code, e.g. shared/S2' })
        : t('project_skills.try_hint_name', { defaultValue: 'A document name, e.g. PRJ1-ABC-ZZ-01-DR-A-0001' });
  return (
    <div className="space-y-2 rounded-lg border border-border-light p-3">
      <div className="flex gap-2">
        <input
          className="oe-input flex-1"
          value={sample}
          onChange={(e) => setSample(e.target.value)}
          placeholder={hint}
          aria-label={t('project_skills.sample', { defaultValue: 'Sample' })}
        />
        <Button variant="secondary" onClick={() => run.mutate()} disabled={!sample.trim() || !rule || run.isPending}>
          <FlaskConical className="h-4 w-4" />
          {t('project_skills.try', { defaultValue: 'Test' })}
        </Button>
      </div>
      {result && (
        <div className="text-xs" data-testid="try-result">
          {result.configured === false ? (
            <p className="text-content-secondary">
              {t('project_skills.try_nothing', { defaultValue: 'This kind of rule has no automatic check.' })}
            </p>
          ) : tryPassed(result) ? (
            <p className="text-semantic-success">{t('project_skills.try_ok', { defaultValue: 'Passes the rule.' })}</p>
          ) : (
            <div className="space-y-1 text-semantic-error">
              <p>{t('project_skills.try_fail', { defaultValue: 'Breaks the rule.' })}</p>
              <ul className="list-disc pl-5">
                {(result.violations ?? []).map((v, i) => (
                  <li key={i}>
                    <span className="font-mono">{v.field}</span>: {v.value || '—'}
                    {v.allowed ? ` (${fmtList(v.allowed.slice(0, 8))})` : v.pattern ? ` (${v.pattern})` : ''}
                  </li>
                ))}
                {(result.missing ?? []).length > 0 && (
                  <li>
                    {t('project_skills.missing', { defaultValue: 'Missing: {{list}}', list: fmtList(result.missing!) })}
                  </li>
                )}
                {result.allowed && result.allowed.length > 0 && !result.violations && (
                  <li>{t('project_skills.allowed', { defaultValue: 'Allowed: {{list}}', list: fmtList(result.allowed) })}</li>
                )}
              </ul>
              {result.suggestion && (
                <p className="text-content-primary">
                  {t('project_skills.suggestion', { defaultValue: 'Suggested: {{value}}', value: result.suggestion })}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function SkillEditor({
  projectId,
  skill,
  onClose,
}: {
  projectId: string;
  skill: ProjectSkill | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [draft, setDraft] = useState<SkillDraft>(skill ? { ...skill } : EMPTY);
  const [ruleText, setRuleText] = useState(ruleToText(skill?.rule ?? {}));
  const [examplesText, setExamplesText] = useState(
    (skill?.examples ?? []).map((e) => `${e.valid ? '+' : '-'} ${e.value}${e.note ? ` # ${e.note}` : ''}`).join('\n'),
  );
  const [note, setNote] = useState('');
  const rule = parseRule(ruleText);
  const versions = useQuery({
    queryKey: ['project-skill-versions', skill?.id],
    queryFn: () => projectSkillsApi.versions(skill!.id),
    enabled: !!skill,
  });
  const save = useMutation({
    mutationFn: () => {
      const examples = examplesText
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => {
          const [body, ...rest] = l.replace(/^[+-]\s*/, '').split(' # ');
          return { value: (body ?? '').trim(), valid: !l.startsWith('-'), note: rest.join(' # ') || undefined };
        });
      const body = { ...draft, rule: rule ?? {}, examples };
      return skill
        ? projectSkillsApi.update(skill.id, { ...body, change_note: note })
        : projectSkillsApi.create(projectId, body);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['project-skills', projectId] });
      onClose();
    },
    onError: (e: Error) =>
      addToast({ type: 'error', title: t('project_skills.save_failed', { defaultValue: 'Could not save the rule' }), message: e.message }),
  });
  const field = 'block space-y-1 text-xs text-content-secondary';
  return (
    <WideModal
      open
      onClose={onClose}
      busy={save.isPending}
      title={
        skill
          ? t('project_skills.edit_title', { defaultValue: 'Edit rule {{key}} (v{{version}})', key: skill.key, version: skill.version })
          : t('project_skills.new_title', { defaultValue: 'New project rule' })
      }
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button onClick={() => save.mutate()} disabled={!rule || !draft.title.trim() || (!skill && !draft.key.trim()) || save.isPending}>
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </div>
      }
    >
      <div className="grid gap-3 md:grid-cols-2">
        <label className={field}>
          <span>{t('project_skills.title', { defaultValue: 'Title' })}</span>
          <input className="oe-input w-full" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
        </label>
        <label className={field}>
          <span>{t('project_skills.key', { defaultValue: 'Key' })}</span>
          <input
            className="oe-input w-full font-mono"
            value={draft.key}
            disabled={!!skill}
            onChange={(e) => setDraft({ ...draft, key: e.target.value.toLowerCase().replace(/[^a-z0-9_.-]/g, '_') })}
          />
        </label>
        <label className={field}>
          <span>{t('project_skills.kind', { defaultValue: 'Kind' })}</span>
          <select className="oe-input w-full" value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as SkillKind })}>
            {SKILL_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`project_skills.kind_${k}`, { defaultValue: k })}
              </option>
            ))}
          </select>
        </label>
        <label className={field}>
          <span>{t('project_skills.priority', { defaultValue: 'Priority (0-100)' })}</span>
          <input
            type="number"
            min={0}
            max={100}
            className="oe-input w-full"
            value={draft.priority}
            onChange={(e) => setDraft({ ...draft, priority: Math.max(0, Math.min(100, Number(e.target.value) || 0)) })}
          />
        </label>
      </div>
      <label className={clsx(field, 'mt-3')}>
        <span>{t('project_skills.instructions', { defaultValue: 'Instructions for people and AI' })}</span>
        <textarea
          rows={4}
          className="oe-input w-full"
          value={draft.instructions}
          onChange={(e) => setDraft({ ...draft, instructions: e.target.value })}
        />
      </label>
      <label className={clsx(field, 'mt-3')}>
        <span>{t('project_skills.rule_json', { defaultValue: 'Structured rule (JSON)' })}</span>
        <textarea
          rows={8}
          className={clsx('oe-input w-full font-mono text-2xs', !rule && 'border-semantic-error')}
          value={ruleText}
          onChange={(e) => setRuleText(e.target.value)}
        />
        {!rule && <span className="text-semantic-error">{t('project_skills.rule_invalid', { defaultValue: 'Not a valid JSON object' })}</span>}
      </label>
      <label className={clsx(field, 'mt-3')}>
        <span>
          {t('project_skills.examples', { defaultValue: 'Examples, one per line: + valid, - invalid, # note' })}
        </span>
        <textarea rows={3} className="oe-input w-full font-mono text-2xs" value={examplesText} onChange={(e) => setExamplesText(e.target.value)} />
      </label>
      <label className="mt-3 flex items-center gap-2 text-xs">
        <input type="checkbox" checked={draft.is_active} onChange={(e) => setDraft({ ...draft, is_active: e.target.checked })} />
        {t('project_skills.active', { defaultValue: 'Active: agents read this rule' })}
      </label>
      <div className="mt-3">
        <TryPanel kind={draft.kind} rule={rule} />
      </div>
      {skill && (
        <>
          <label className={clsx(field, 'mt-3')}>
            <span>{t('project_skills.change_note', { defaultValue: 'What changed (kept in the history)' })}</span>
            <input className="oe-input w-full" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
          </label>
          {(versions.data ?? []).length > 0 && (
            <div className="mt-3 text-xs">
              <p className="mb-1 flex items-center gap-1 font-medium text-content-secondary">
                <History className="h-3.5 w-3.5" />
                {t('project_skills.history', { defaultValue: 'Version history' })}
              </p>
              <ul className="space-y-0.5 text-content-secondary">
                {versions.data!.map((v) => (
                  <li key={v.id}>
                    v{v.version}
                    {v.created_at ? ` · ${new Date(v.created_at).toLocaleString(getIntlLocale())}` : ''}
                    {v.change_note ? ` · ${v.change_note}` : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </WideModal>
  );
}

export function ProjectSkillsPage() {
  const { t } = useTranslation();
  const projectId = useProjectContextStore((s) => s.activeProjectId);
  const [params] = useSearchParams();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [editing, setEditing] = useState<ProjectSkill | 'new' | null>(null);
  const [preset, setPreset] = useState('');
  const focus = params.get('skill');

  const list = useQuery({
    queryKey: ['project-skills', projectId],
    queryFn: () => projectSkillsApi.list(projectId!),
    enabled: !!projectId,
  });
  const presets = useQuery({ queryKey: ['project-skill-presets'], queryFn: projectSkillsApi.presets });
  const catalogue = useQuery({
    queryKey: ['agent-catalogue', projectId],
    queryFn: () => catalogueApi.get(projectId!),
    enabled: !!projectId,
  });
  const seed = useMutation({
    mutationFn: () => projectSkillsApi.seed(projectId!, preset || null),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['project-skills', projectId] });
      addToast({
        type: 'success',
        title: t('project_skills.seeded', {
          defaultValue: '{{count}} rules added from preset {{preset}}',
          count: r.created.length,
          preset: r.preset,
        }),
      });
    },
    onError: (e: Error) => addToast({ type: 'error', title: t('project_skills.seed_failed', { defaultValue: 'Could not add the preset' }), message: e.message }),
  });
  const remove = useMutation({
    mutationFn: (id: string) => projectSkillsApi.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['project-skills', projectId] }),
  });
  const controller = useMemo(
    () => catalogue.data?.agents.find((a) => a.name === 'document_controller'),
    [catalogue.data],
  );
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => catalogueApi.configure(projectId!, 'document_controller', { enabled }),
    onSuccess: (state) => qc.setQueryData(['agent-catalogue', projectId], state),
  });

  useEffect(() => {
    if (focus && list.data) document.getElementById(`skill-${focus}`)?.scrollIntoView({ block: 'center' });
  }, [focus, list.data]);

  if (!projectId) {
    return (
      <div className="p-4">
        <EmptyState
          title={t('project_skills.pick_project', { defaultValue: 'Choose a project first' })}
          description={t('project_skills.pick_project_hint', { defaultValue: 'Each project keeps its own rules.' })}
        />
      </div>
    );
  }

  const items = list.data?.items ?? [];
  return (
    <div className="space-y-5 animate-fade-in">
      <PageHeader
        srTitle={t('nav.project_skills', { defaultValue: 'Project Skills' })}
        subtitle={t('project_skills.subtitle', {
          defaultValue: 'The rules of this project: naming, status codes, sheet sets, approvals and house style. People and every AI agent read them.',
        })}
        actions={
          <Button onClick={() => setEditing('new')}>
            <Plus className="h-4 w-4" />
            {t('project_skills.add', { defaultValue: 'Add rule' })}
          </Button>
        }
      />

      <CollapsibleSection
        storageKey="project-skills-explainer"
        defaultCollapsed
        title={t('project_skills.how_title', { defaultValue: 'How the rules are used' })}
      >
        <p className="text-sm text-content-secondary">
          {t('project_skills.how_body', {
            defaultValue:
              'Every agent run in this project gets the most relevant rules in its instructions, within its token limit, and can check names, sheet sets and norms with read-only tools. The document controller agent checks new revisions in the CDE and proposes renames, status fixes and missing sheets as drafts that a person accepts or rejects.',
          })}
        </p>
      </CollapsibleSection>

      <section className="flex flex-wrap items-center gap-3 rounded-xl border border-border-light bg-surface-primary p-3">
        <BookCheck className="h-5 w-5 text-oe-blue" />
        <div className="flex-1 text-sm">
          <p className="font-medium">{t('project_skills.controller', { defaultValue: 'Document controller agent' })}</p>
          <p className="text-xs text-content-secondary">
            {controller?.enabled
              ? t('project_skills.controller_on', { defaultValue: 'Checks every new revision and package against these rules.' })
              : t('project_skills.controller_off', { defaultValue: 'Off. Turn it on to check new revisions automatically.' })}
          </p>
        </div>
        {controller && (
          <Button variant={controller.enabled ? 'secondary' : 'primary'} onClick={() => toggle.mutate(!controller.enabled)} disabled={toggle.isPending}>
            {controller.enabled
              ? t('project_skills.controller_disable', { defaultValue: 'Turn off' })
              : t('project_skills.controller_enable', { defaultValue: 'Turn on' })}
          </Button>
        )}
        <Link to="/ai-agents/catalogue?agent=document_controller" className="text-xs text-oe-blue hover:underline">
          {t('project_skills.open_drafts', { defaultValue: 'Open agent drafts' })}
        </Link>
      </section>

      <section className="flex flex-wrap items-center gap-2">
        <select
          className="oe-input"
          value={preset}
          onChange={(e) => setPreset(e.target.value)}
          aria-label={t('project_skills.preset', { defaultValue: 'Preset' })}
        >
          <option value="">{t('project_skills.preset_auto', { defaultValue: 'Preset for the project country' })}</option>
          {(presets.data ?? []).map((p) => (
            <option key={p.key} value={p.key}>
              {p.name}
            </option>
          ))}
        </select>
        <Button variant="secondary" onClick={() => seed.mutate()} disabled={seed.isPending}>
          <Sparkles className="h-4 w-4" />
          {t('project_skills.seed', { defaultValue: 'Add preset rules' })}
        </Button>
        {(list.data?.providers ?? []).length > 0 && (
          <span className="text-2xs text-content-tertiary">
            {t('project_skills.providers', { defaultValue: 'Live checks: {{list}}', list: fmtList(list.data!.providers) })}
          </span>
        )}
      </section>

      {list.isSuccess && items.length === 0 ? (
        <EmptyState
          title={t('project_skills.empty', { defaultValue: 'No rules yet' })}
          description={t('project_skills.empty_hint', {
            defaultValue: 'Start from the preset for your country, then adjust it to the project.',
          })}
        />
      ) : (
        <ul className="grid gap-3 md:grid-cols-2">
          {items.map((s) => (
            <li
              key={s.id}
              id={`skill-${s.id}`}
              className={clsx(
                'space-y-1 rounded-xl border bg-surface-primary p-3',
                focus === s.id ? 'border-oe-blue' : 'border-border-light',
                !s.is_active && 'opacity-60',
              )}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="oe-card-title">{s.title}</h3>
                  <p className="text-2xs text-content-tertiary">
                    <span className="font-mono">{s.key}</span> · {t(`project_skills.kind_${s.kind}`, { defaultValue: s.kind })} · v{s.version}
                    {s.rule._status === 'to_verify' && (
                      <span className="ml-1 text-semantic-warning">
                        · {t('project_skills.to_verify', { defaultValue: 'check against the current edition' })}
                      </span>
                    )}
                  </p>
                </div>
                <div className="flex gap-1">
                  <Button variant="ghost" size="sm" onClick={() => setEditing(s)} aria-label={t('common.edit', { defaultValue: 'Edit' })}>
                    <Pencil className="h-4 w-4" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      if (window.confirm(t('project_skills.delete_confirm', { defaultValue: 'Delete rule {{key}}?', key: s.key }))) remove.mutate(s.id);
                    }}
                    aria-label={t('common.delete', { defaultValue: 'Delete' })}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
              </div>
              {s.instructions && <p className="line-clamp-3 text-xs text-content-secondary">{s.instructions}</p>}
            </li>
          ))}
        </ul>
      )}

      {editing && (
        <SkillEditor projectId={projectId} skill={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </div>
  );
}
