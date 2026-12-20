// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The requirement specification workspace of a project, mounted at
// /requirement-spec and /projects/:projectId/requirement-spec.
//
// Sources tab: profiles, the sources read so far (CSV, JSON or Excel) and the review of what they
// produced. Element matching tab: requirements whose elements are still open.
// Articles tab: the engineering articles, each with its linked
// requirements, releases and verification in a drawer.

import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ClipboardCheck, Crosshair, FileStack, FileText, Package, Send } from 'lucide-react';

import { useActiveProjectId } from '@/shared/hooks/useActiveProjectId';
import { Breadcrumb, EmptyState, ErrorState, KpiBand, TabBar } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { SkeletonTable } from '@/shared/ui/SkeletonLoader';

import { listArticles, listProfiles, listSources, refusalText, reqSpecKeys } from './api';
import { ArticlesTab } from './ArticlesTab';
import { ResolverTab } from './ResolverTab';
import { SourcesTab } from './SourcesTab';

type Tab = 'sources' | 'resolve' | 'articles';

export function RequirementSpecPage() {
  const { t } = useTranslation();
  const projectId = useActiveProjectId();
  const [params, setParams] = useSearchParams();
  const raw = params.get('tab');
  const tab: Tab = raw === 'articles' || raw === 'resolve' ? raw : 'sources';
  const enabled = !!projectId;
  const profilesQ = useQuery({ queryKey: reqSpecKeys.profiles(projectId), queryFn: () => listProfiles(projectId), enabled });
  const sourcesQ = useQuery({ queryKey: reqSpecKeys.sources(projectId), queryFn: () => listSources(projectId), enabled });
  const articlesQ = useQuery({ queryKey: reqSpecKeys.articles(projectId), queryFn: () => listArticles(projectId), enabled });

  const title = t('requirementSpec.title', { defaultValue: 'Requirement specification' });
  const header = (
    <>
      <Breadcrumb items={[{ label: t('sidebar.group.coordination', { defaultValue: 'Model Coordination' }) }, { label: title }]} />
      <PageHeader
        srTitle={title}
        subtitle={t('requirementSpec.subtitle', {
          defaultValue: 'Read requirements from specifications, review them, apply them to articles and release what each article is built to.',
        })}
      />
    </>
  );

  if (!projectId) {
    return (
      <div className="space-y-5 animate-fade-in" data-testid="reqspec-page">
        {header}
        <EmptyState icon={<FileText size={28} />} title={t('requirementSpec.no_project', { defaultValue: 'Open a project to see its requirement specification.' })} />
      </div>
    );
  }

  const failed = [profilesQ, sourcesQ, articlesQ].find((q) => q.isError);
  if (failed) {
    return (
      <div className="space-y-5 animate-fade-in" data-testid="reqspec-page">
        {header}
        <ErrorState
          title={t('requirementSpec.load_failed', { defaultValue: 'The requirement specification could not be loaded' })}
          hint={refusalText(failed.error)}
          onRetry={() => {
            void profilesQ.refetch();
            void sourcesQ.refetch();
            void articlesQ.refetch();
          }}
        />
      </div>
    );
  }

  const loading = profilesQ.isLoading || sourcesQ.isLoading || articlesQ.isLoading;
  const profiles = profilesQ.data?.items ?? [];
  const sources = sourcesQ.data?.items ?? [];
  const articles = articlesQ.data?.items ?? [];
  const toReview = sources.filter((s) => s.status === 'extracted' || s.status === 'stale' || s.status === 'failed').length;
  const released = articles.filter((a) => a.status === 'released').length;
  const setIds = [...new Set(sources.map((s) => s.requirement_set_id).filter((id): id is string => !!id))];

  return (
    <div className="space-y-5 animate-fade-in" data-testid="reqspec-page">
      {header}
      <KpiBand
        columns={4}
        size="sm"
        items={[
          { key: 'sources', label: t('requirementSpec.sources.title', { defaultValue: 'Sources' }), value: String(sources.length), icon: FileStack },
          {
            key: 'review',
            label: t('requirementSpec.kpi.to_review', { defaultValue: 'Need attention' }),
            value: String(toReview),
            icon: ClipboardCheck,
            tone: toReview ? 'warning' : undefined,
          },
          { key: 'articles', label: t('requirementSpec.articles.title', { defaultValue: 'Articles' }), value: String(articles.length), icon: Package },
          { key: 'released', label: t('requirementSpec.kpi.released', { defaultValue: 'Released' }), value: String(released), icon: Send },
        ]}
      />
      <TabBar<Tab>
        ariaLabel={title}
        activeId={tab}
        idPrefix="reqspec"
        onChange={(id) => {
          const next = new URLSearchParams(params);
          if (id === 'sources') next.delete('tab');
          else next.set('tab', id);
          setParams(next, { replace: true });
        }}
        tabs={[
          { id: 'sources', label: t('requirementSpec.tab.sources', { defaultValue: 'Sources and review' }), icon: <FileStack size={14} /> },
          { id: 'resolve', label: t('requirementSpec.tab.resolve', { defaultValue: 'Element matching' }), icon: <Crosshair size={14} /> },
          { id: 'articles', label: t('requirementSpec.tab.articles', { defaultValue: 'Articles and releases' }), icon: <Package size={14} /> },
        ]}
      />
      {loading ? (
        <SkeletonTable rows={5} columns={5} />
      ) : tab === 'resolve' ? (
        <ResolverTab projectId={projectId} articles={articles} />
      ) : tab === 'articles' ? (
        <ArticlesTab projectId={projectId} articles={articles} setIds={setIds} />
      ) : (
        <SourcesTab projectId={projectId} profiles={profiles} sources={sources} />
      )}
    </div>
  );
}

export default RequirementSpecPage;
