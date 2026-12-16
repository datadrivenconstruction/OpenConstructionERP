// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Menu Studio as a dialog, opened from the sidebar footer, the profile menu,
// Settings > Company > Menu and the admin banner. Admins edit and publish the
// company menu, see versions and restore one, export and import JSON with a
// dry-run diff. Everyone else gets "My menu": density, a role view and the
// sidebar's own pin and hide editor.

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import clsx from 'clsx';
import { Download, History, Pencil, RotateCcw, Upload } from 'lucide-react';
import { apiGet, downloadWithAuth } from '@/shared/lib/api';
import { Button, Skeleton } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { getIntlLocale, fmtList } from '@/shared/lib/formatters';
import type { CompanyPresetAPI } from '@/features/modules/companyProfiles';
import { MENU_ROLES, quickRoutes, type Density } from './composeMenu';
import { docFromDraft, draftFromDoc, draftFromRoutes, type MenuDraft } from './menuDraft';
import { MenuStudioEditor, ROLE_LABEL } from './MenuStudioEditor';
import {
  useCompanyMenu,
  useImportMenu,
  useMenuVersions,
  usePackMenuData,
  usePublishMenu,
  useRestoreVersion,
  useSavePersonalMenu,
  type ImportResponse,
} from './menuStudioApi';
import { StudioShell } from './StudioShell';
import { useMenuStudioStore } from './useMenuStudioStore';
import { useCompanyPresetKey } from '@/app/layout/useCompanyWorkspace';
import { countryName } from './countryLanguages';

export function MenuStudioDialog() {
  const open = useMenuStudioStore((s) => s.open);
  if (!open) return null;
  return <MenuStudioDialogBody />;
}

function MenuStudioDialogBody() {
  const { t, i18n } = useTranslation();
  const close = useMenuStudioStore((s) => s.close);
  const requestedScope = useMenuStudioStore((s) => s.scope);
  const { data, isLoading, isError, refetch } = useCompanyMenu();
  const canPublish = data?.can_publish ?? false;
  const [scope, setScope] = useState(requestedScope);
  const [tab, setTab] = useState<'menu' | 'versions' | 'import'>('menu');
  const presetKey = useCompanyPresetKey();
  const { data: presets = [] } = useQuery({
    queryKey: ['onboarding-presets'],
    queryFn: () => apiGet<CompanyPresetAPI[]>('/v1/users/onboarding-presets/'),
    staleTime: 5 * 60_000,
  });
  const { data: pack } = usePackMenuData();
  const modules = useMemo(
    () => new Set(presets.find((p) => p.key === presetKey)?.enabled_modules ?? presets.flatMap((p) => p.enabled_modules)),
    [presets, presetKey],
  );
  const initial = useMemo<MenuDraft | null>(() => {
    if (!data) return null;
    if (data.payload) return draftFromDoc(data.payload);
    return draftFromRoutes(quickRoutes(modules));
  }, [data, modules]);
  const [draft, setDraft] = useState<MenuDraft | null>(null);
  useEffect(() => {
    if (initial && !draft) setDraft(initial);
  }, [initial, draft]);
  const effectiveScope = canPublish ? scope : 'mine';
  const publish = usePublishMenu();
  const addToast = useToastStore((s) => s.addToast);
  const dirty = !!draft && !!initial && JSON.stringify(docFromDraft(draft)) !== JSON.stringify(docFromDraft(initial));
  const online = typeof navigator === 'undefined' || navigator.onLine;

  const onPublish = async () => {
    if (!draft) return;
    try {
      const res = await publish.mutateAsync({ payload: docFromDraft(draft) });
      addToast({
        type: 'success',
        title: t('menu_studio.published', { defaultValue: 'Company menu published as version {{n}}', n: res.version.version }),
      });
      close();
    } catch {
      /* the error banner below names it; the draft is kept */
    }
  };

  const published = data?.published_at
    ? new Date(data.published_at).toLocaleDateString(getIntlLocale(), { day: 'numeric', month: 'short' })
    : null;
  const subtitle =
    effectiveScope === 'mine'
      ? t('menu_studio.my_menu', { defaultValue: 'My menu' })
      : data?.version
        ? t('menu_studio.company_version', { defaultValue: 'Company menu v{{n}} ({{date}})', n: data.version, date: published })
        : t('menu_studio.no_company_menu', { defaultValue: 'No company menu yet: everyone sees every module' });

  const actions = (
    <>
      {canPublish && (
        <div className="flex h-8 rounded-lg border border-border-light p-0.5" role="group">
          {(['company', 'mine'] as const).map((s) => (
            <button
              key={s}
              type="button"
              data-oe-segment
              aria-pressed={effectiveScope === s}
              onClick={() => setScope(s)}
              className={clsx('rounded-sm px-2.5 text-xs font-medium', effectiveScope === s ? 'bg-surface-secondary text-content-primary' : 'text-content-tertiary')}
            >
              {s === 'company'
                ? t('menu_studio.company_menu', { defaultValue: 'Company menu' })
                : t('menu_studio.my_menu', { defaultValue: 'My menu' })}
            </button>
          ))}
        </div>
      )}
    </>
  );

  const footer =
    effectiveScope === 'company' ? (
      <>
        <div className="flex items-center gap-1">
          {(
            [
              ['menu', t('menu_studio.tab_menu', { defaultValue: 'Menu' }), Pencil],
              ['versions', t('menu_studio.tab_versions', { defaultValue: 'Versions' }), History],
              ['import', t('menu_studio.tab_import', { defaultValue: 'Import and export' }), Upload],
            ] as const
          ).map(([id, label, Icon]) => (
            <Button key={id} size="sm" data-testid={`menu-studio-tab-${id}`} variant={tab === id ? 'secondary' : 'ghost'} icon={<Icon size={14} />} onClick={() => setTab(id)} aria-pressed={tab === id}>
              {label}
            </Button>
          ))}
        </div>
        <span className="ms-auto text-xs text-content-tertiary">
          {draft ? t('menu_studio.rows_count', { defaultValue: 'Rows: {{n}}', n: draft.routes.length }) : null}
        </span>
        <Button
          variant="primary"
          data-testid="menu-studio-publish"
          loading={publish.isPending}
          disabled={!draft || !online || (!dirty && !!data?.version)}
          title={!online ? t('menu_studio.offline_publish', { defaultValue: 'Publishing needs a connection' }) : undefined}
          onClick={onPublish}
        >
          {t('menu_studio.publish', { defaultValue: 'Publish' })}
        </Button>
      </>
    ) : undefined;

  return (
    <StudioShell
      testId="menu-studio"
      title={t('menu_studio.title', { defaultValue: 'Menu Studio' })}
      subtitle={subtitle}
      actions={actions}
      onClose={close}
      footer={footer}
    >
      {isLoading || (!draft && !isError) ? (
        <div className="grid flex-1 gap-4 lg:grid-cols-[260px_1fr_240px]">
          <Skeleton className="h-full rounded-xl" />
          <div className="space-y-3">
            <Skeleton className="h-10 rounded-xl" />
            <Skeleton className="h-64 rounded-xl" />
          </div>
          <Skeleton className="h-48 rounded-xl" />
        </div>
      ) : isError ? (
        <div role="alert" className="flex flex-1 flex-col items-center justify-center gap-3 text-sm text-content-secondary">
          {t('menu_studio.load_failed', { defaultValue: 'The menu could not be loaded.' })}
          <Button variant="secondary" onClick={() => void refetch()}>
            {t('common.retry', { defaultValue: 'Retry' })}
          </Button>
        </div>
      ) : effectiveScope === 'mine' ? (
        <MyMenu density={data?.personal.density ?? null} role={data?.personal.role ?? null} />
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          {publish.isError && (
            <div role="alert" className="mb-3 rounded-lg border border-semantic-error/30 bg-semantic-error-bg px-3 py-2 text-sm text-semantic-error">
              {t('menu_studio.save_failed', { defaultValue: 'The menu could not be saved. Your draft is kept.' })}{' '}
              {publish.error instanceof Error ? publish.error.message : ''}
            </div>
          )}
          {tab === 'menu' && draft && (
            <MenuStudioEditor
              draft={draft}
              onChange={setDraft}
              previous={initial?.routes}
              modules={modules}
              pack={pack}
              countryName={pack?.country ? countryName(pack.country.toLowerCase(), i18n.language || 'en') : null}
              presets={presets}
              chosenPresets={presetKey ? new Set([presetKey]) : undefined}
              canEditCompany
            />
          )}
          {tab === 'versions' && <Versions />}
          {tab === 'import' && <ImportExport hasMenu={!!data?.version} onApplyDraft={(doc) => { setDraft(draftFromDoc(doc)); setTab('menu'); }} />}
        </div>
      )}
    </StudioShell>
  );
}

function MyMenu({ density, role }: { density: Density | null; role: string | null }) {
  const { t } = useTranslation();
  const save = useSavePersonalMenu();
  const requestSidebarEdit = useMenuStudioStore((s) => s.requestSidebarEdit);
  const [d, setD] = useState<Density | null>(density);
  const [r, setR] = useState<string | null>(role);
  const persist = (next: { density: Density | null; role: string | null }) =>
    save.mutate({ density: next.density, role: next.role, seen_version: null });
  return (
    <div className="mx-auto w-full max-w-2xl space-y-4 overflow-y-auto">
      <section className="rounded-xl border border-border-light bg-surface-primary p-4">
        <h3 className="oe-card-title">{t('menu_studio.my_rows', { defaultValue: 'Pin and hide rows' })}</h3>
        <p className="mt-1 text-sm text-content-secondary">
          {t('menu_studio.my_rows_body', {
            defaultValue: 'Pinned and hidden rows are yours alone and survive every company menu update.',
          })}
        </p>
        <Button className="mt-3" variant="secondary" icon={<Pencil size={14} />} onClick={requestSidebarEdit}>
          {t('menu_studio.edit_sidebar', { defaultValue: 'Edit rows in the sidebar' })}
        </Button>
      </section>
      <section className="rounded-xl border border-border-light bg-surface-primary p-4">
        <h3 className="oe-card-title mb-2">{t('menu_studio.density', { defaultValue: 'Density' })}</h3>
        <div className="flex h-8 w-fit rounded-lg border border-border-light p-0.5" role="radiogroup">
          {([null, 'compact', 'normal', 'descriptions'] as (Density | null)[]).map((v) => (
            <button
              key={v ?? 'company'}
              type="button"
              role="radio"
              data-oe-segment
              aria-checked={d === v}
              onClick={() => {
                setD(v);
                persist({ density: v, role: r });
              }}
              className={clsx('rounded-sm px-2.5 text-xs font-medium', d === v ? 'bg-surface-secondary text-content-primary' : 'text-content-tertiary')}
            >
              {v === null
                ? t('menu_studio.density_company', { defaultValue: 'Company default' })
                : v === 'compact'
                  ? t('menu_studio.density_compact', { defaultValue: 'Compact' })
                  : v === 'normal'
                    ? t('menu_studio.density_normal', { defaultValue: 'Normal' })
                    : t('menu_studio.density_descriptions', { defaultValue: 'With descriptions' })}
            </button>
          ))}
        </div>
      </section>
      <section className="rounded-xl border border-border-light bg-surface-primary p-4">
        <h3 className="oe-card-title mb-2">{t('menu_studio.my_view', { defaultValue: 'My role view' })}</h3>
        <div className="flex flex-wrap gap-1.5" role="radiogroup">
          {[null, ...MENU_ROLES].map((v) => (
            <button
              key={v ?? 'all'}
              type="button"
              role="radio"
              aria-checked={r === v}
              onClick={() => {
                setR(v);
                persist({ density: d, role: v });
              }}
              className={clsx(
                'rounded-full border px-2.5 py-1 text-xs font-medium',
                r === v ? 'border-oe-blue bg-oe-blue text-white' : 'border-border-light text-content-secondary',
              )}
            >
              {v
                ? t(ROLE_LABEL[v]!.key, { defaultValue: ROLE_LABEL[v]!.def })
                : t('menu_studio.company', { defaultValue: 'Company' })}
            </button>
          ))}
        </div>
        <p className="mt-2 text-xs text-content-tertiary">
          {t('menu_studio.roles_narrow', { defaultValue: 'Role views only narrow the company menu. They never add modules.' })}
        </p>
      </section>
    </div>
  );
}

function Versions() {
  const { t } = useTranslation();
  const { data, isLoading, isError, refetch } = useMenuVersions();
  const restore = useRestoreVersion();
  const addToast = useToastStore((s) => s.addToast);
  if (isLoading) return <Skeleton className="h-48 rounded-xl" />;
  if (isError)
    return (
      <div role="alert" className="flex flex-col items-center gap-2 py-10 text-sm text-content-secondary">
        {t('menu_studio.load_failed', { defaultValue: 'The menu could not be loaded.' })}
        <Button variant="secondary" onClick={() => void refetch()}>
          {t('common.retry', { defaultValue: 'Retry' })}
        </Button>
      </div>
    );
  if (!data?.length)
    return (
      <p className="py-10 text-center text-sm text-content-tertiary">
        {t('menu_studio.no_versions', { defaultValue: 'Nothing published yet. Publish the menu to start its history.' })}
      </p>
    );
  return (
    <ul className="mx-auto w-full max-w-3xl divide-y divide-border-light overflow-y-auto rounded-xl border border-border-light bg-surface-primary">
      {data.map((v, i) => (
        <li key={v.id} className="flex items-center gap-3 px-4 py-3">
          <span className="w-10 text-sm font-semibold tabular-nums text-content-primary">v{v.version}</span>
          <div className="min-w-0 flex-1">
            <div className="text-sm text-content-primary">
              {new Date(v.created_at).toLocaleString(getIntlLocale(), { dateStyle: 'medium', timeStyle: 'short' })}
            </div>
            <div className="truncate text-xs text-content-tertiary">
              {v.note}
              {v.note ? ' · ' : ''}+{v.added} / -{v.removed}
            </div>
          </div>
          {i > 0 && (
            <Button
              size="sm"
              variant="secondary"
              data-testid="menu-studio-restore"
              icon={<RotateCcw size={14} />}
              loading={restore.isPending && restore.variables === v.id}
              onClick={() =>
                restore.mutate(v.id, {
                  onSuccess: (res) =>
                    addToast({
                      type: 'success',
                      title: t('menu_studio.restored', { defaultValue: 'Version {{old}} is live again as version {{n}}', old: v.version, n: res.version.version }),
                    }),
                })
              }
            >
              {t('menu_studio.restore', { defaultValue: 'Restore this version' })}
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}

function ImportExport({ hasMenu, onApplyDraft }: { hasMenu: boolean; onApplyDraft: (doc: NonNullable<ImportResponse['payload']>) => void }) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const importMenu = useImportMenu();
  const fileRef = useRef<HTMLInputElement>(null);
  const [result, setResult] = useState<ImportResponse | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);

  const onFile = async (file: File) => {
    setResult(null);
    setParseError(null);
    let doc: unknown;
    try {
      doc = JSON.parse(await file.text());
    } catch (err) {
      setParseError(err instanceof Error ? err.message : String(err));
      return;
    }
    importMenu.mutate({ doc, dryRun: true }, { onSuccess: setResult });
  };

  const list = (titleKey: string, def: string, routes: string[], tone: string) =>
    routes.length > 0 && (
      <div>
        <div className={clsx('text-xs font-semibold', tone)}>{t(titleKey, { defaultValue: def, n: routes.length })}</div>
        <div className="mt-0.5 text-xs text-content-secondary">{fmtList(routes)}</div>
      </div>
    );

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 overflow-y-auto">
      <section className="flex items-center gap-3 rounded-xl border border-border-light bg-surface-primary p-4">
        <div className="min-w-0 flex-1">
          <h3 className="oe-card-title">{t('menu_studio.export', { defaultValue: 'Export JSON' })}</h3>
          <p className="text-xs text-content-tertiary">
            {t('menu_studio.export_body', { defaultValue: 'The live company menu as an oe.menu/1 file, to keep or to load on another install.' })}
          </p>
        </div>
        <button
          type="button"
          disabled={!hasMenu}
          onClick={() => {
            downloadWithAuth('/api/v1/menu-studio/company/export/', 'company-menu.json').catch((e: unknown) =>
              addToast({ type: 'error', title: t('menu_studio.export', { defaultValue: 'Export JSON' }), message: e instanceof Error ? e.message : undefined }),
            );
          }}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-light px-3 text-sm font-medium text-content-primary hover:bg-surface-secondary disabled:pointer-events-none disabled:opacity-40"
        >
          <Download size={14} aria-hidden />
          {t('menu_studio.export', { defaultValue: 'Export JSON' })}
        </button>
      </section>
      <section className="rounded-xl border border-border-light bg-surface-primary p-4">
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1">
            <h3 className="oe-card-title">{t('menu_studio.import', { defaultValue: 'Import JSON' })}</h3>
            <p className="text-xs text-content-tertiary">
              {t('menu_studio.import_body', { defaultValue: 'Checked first; nothing changes until you apply it as a draft and publish.' })}
            </p>
          </div>
          <input ref={fileRef} type="file" accept="application/json,.json" className="hidden" onChange={(e) => e.target.files?.[0] && void onFile(e.target.files[0])} />
          <Button variant="secondary" icon={<Upload size={14} />} loading={importMenu.isPending} onClick={() => fileRef.current?.click()}>
            {t('menu_studio.choose_file', { defaultValue: 'Choose file' })}
          </Button>
        </div>
        {parseError && (
          <p role="alert" className="mt-3 text-sm text-semantic-error">
            {t('menu_studio.import_not_json', { defaultValue: 'This file is not JSON: {{error}}', error: parseError })}
          </p>
        )}
        {result && (
          <div className="mt-4 space-y-2 border-t border-border-light pt-3">
            <h4 className="text-sm font-semibold text-content-primary">{t('menu_studio.dry_run_title', { defaultValue: 'What will change' })}</h4>
            {result.findings
              .filter((f) => f.severity === 'error')
              .map((f) => (
                <p key={f.rule_id + f.message} role="alert" className="text-sm text-semantic-error">
                  {f.message}
                </p>
              ))}
            {list('menu_studio.diff_added', 'Added: {{n}}', result.diff.added, 'text-semantic-success')}
            {list('menu_studio.diff_removed', 'Removed: {{n}}', result.diff.removed, 'text-semantic-error')}
            {list('menu_studio.diff_renamed', 'Renamed: {{n}}', result.diff.renamed, 'text-content-primary')}
            {list('menu_studio.diff_reordered', 'Moved: {{n}}', result.diff.reordered, 'text-content-primary')}
            {list('menu_studio.diff_skipped', 'Unknown modules skipped: {{n}}', result.diff.skipped, 'text-semantic-warning')}
            {result.valid && result.payload && (
              <Button variant="primary" onClick={() => onApplyDraft(result.payload!)}>
                {t('menu_studio.apply_draft', { defaultValue: 'Apply as draft' })}
              </Button>
            )}
          </div>
        )}
      </section>
      <p className="text-xs text-content-tertiary">
        {t('menu_studio.current_rows', { defaultValue: 'Rows in the live menu are compared with the file.' })}{' '}
        {hasMenu ? '' : t('menu_studio.no_company_menu', { defaultValue: 'No company menu yet: everyone sees every module' })}
      </p>
    </div>
  );
}

