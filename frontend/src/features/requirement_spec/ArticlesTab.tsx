// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Engineering articles of the project: the list with release status, and the
// dialog that opens a new article. The specification of one article opens in
// ArticleDrawer.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Package, Plus } from 'lucide-react';

import { Badge, Button, Card, EmptyState, WideModal } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';

import { ARTICLE_KINDS, createArticle, refusalText, reqSpecKeys, type ArticleKind, type ArticleSummary } from './api';
import { ArticleDrawer } from './ArticleDrawer';

interface Props {
  projectId: string;
  articles: ArticleSummary[];
  /** Requirement sets the project's sources read into: where requirements to link come from. */
  setIds: string[];
}

export function ArticlesTab({ projectId, articles, setIds }: Props) {
  const { t } = useTranslation();
  const canLink = setIds.length > 0;
  const [newOpen, setNewOpen] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  return (
    <>
      <Card padding="none">
        <div className="flex items-center justify-between gap-2 p-3">
          <h3 className="oe-card-title">{t('requirementSpec.articles.title', { defaultValue: 'Articles' })}</h3>
          {articles.length ? (
            <Button variant="primary" size="sm" icon={<Plus size={14} />} onClick={() => setNewOpen(true)}>
              {t('requirementSpec.action.new_article', { defaultValue: 'New article' })}
            </Button>
          ) : null}
        </div>
        {articles.length === 0 ? (
          <EmptyState
            icon={<Package size={28} />}
            title={t('requirementSpec.empty.articles_title', { defaultValue: 'No article yet' })}
            description={
              canLink
                ? t('requirementSpec.empty.articles_body', {
                    defaultValue: 'An article is a material, component or assembly. Link the reviewed requirements to it, release its specification and record the proof.',
                  })
                : t('requirementSpec.empty.articles_no_sources', {
                    defaultValue: 'An article collects requirements. Read a source first, so there are requirements to link.',
                  })
            }
            action={{ label: t('requirementSpec.action.new_article', { defaultValue: 'New article' }), onClick: () => setNewOpen(true) }}
          />
        ) : (
          <table className="oe-table w-full" data-testid="reqspec-articles">
            <thead>
              <tr>
                <th className="text-start">{t('common.code', { defaultValue: 'Code' })}</th>
                <th className="text-start">{t('common.title', { defaultValue: 'Title' })}</th>
                <th className="text-start">{t('common.type', { defaultValue: 'Type' })}</th>
                <th className="text-start">{t('common.status', { defaultValue: 'Status' })}</th>
              </tr>
            </thead>
            <tbody>
              {articles.map((a) => (
                <tr key={a.id} className="cursor-pointer hover:bg-surface-secondary" onClick={() => setOpenId(a.id)} data-testid={`reqspec-article-${a.code}`}>
                  <td className="font-medium text-content-primary">{a.code}</td>
                  <td>{a.title}</td>
                  <td className="text-content-secondary">{t(`requirementSpec.article_kind.${a.article_kind}`, { defaultValue: a.article_kind })}</td>
                  <td>
                    {a.status === 'released' ? (
                      <Badge size="sm" variant="success">
                        {t('requirementSpec.released_version', { defaultValue: 'Released, version {{version}}', version: a.released_version })}
                      </Badge>
                    ) : (
                      <Badge size="sm">{t('requirementSpec.status.draft', { defaultValue: 'Draft' })}</Badge>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <ArticleDialog projectId={projectId} open={newOpen} onClose={() => setNewOpen(false)} onCreated={(id) => setOpenId(id)} />
      {openId ? <ArticleDrawer projectId={projectId} articleId={openId} setIds={setIds} onClose={() => setOpenId(null)} /> : null}
    </>
  );
}

function ArticleDialog({ projectId, open, onClose, onCreated }: { projectId: string; open: boolean; onClose: () => void; onCreated: (id: string) => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [code, setCode] = useState('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [kind, setKind] = useState<ArticleKind>('component');
  const save = useMutation({
    mutationFn: () => createArticle(projectId, { code: code.trim(), title: title.trim(), description, article_kind: kind }),
    onSuccess: (article) => {
      void qc.invalidateQueries({ queryKey: reqSpecKeys.all(projectId) });
      setCode('');
      setTitle('');
      setDescription('');
      onClose();
      onCreated(article.id);
    },
    onError: (e) => addToast({ type: 'error', title: refusalText(e) }),
  });

  return (
    <WideModal
      open={open}
      onClose={onClose}
      size="md"
      busy={save.isPending}
      title={t('requirementSpec.action.new_article', { defaultValue: 'New article' })}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{t('common.cancel', { defaultValue: 'Cancel' })}</Button>
          <Button variant="primary" loading={save.isPending} disabled={!code.trim()} onClick={() => save.mutate()} data-testid="reqspec-article-save">
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="oe-label">{t('common.code', { defaultValue: 'Code' })}</span>
          <input className="oe-input w-full" value={code} maxLength={60} onChange={(e) => setCode(e.target.value)} data-testid="reqspec-article-code" />
        </label>
        <label className="space-y-1">
          <span className="oe-label">{t('common.type', { defaultValue: 'Type' })}</span>
          <select className="oe-select w-full" value={kind} onChange={(e) => setKind(e.target.value as ArticleKind)}>
            {ARTICLE_KINDS.map((k) => (
              <option key={k} value={k}>{t(`requirementSpec.article_kind.${k}`, { defaultValue: k })}</option>
            ))}
          </select>
        </label>
        <label className="space-y-1 sm:col-span-2">
          <span className="oe-label">{t('common.title', { defaultValue: 'Title' })}</span>
          <input className="oe-input w-full" value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="space-y-1 sm:col-span-2">
          <span className="oe-label">{t('common.description', { defaultValue: 'Description' })}</span>
          <textarea className="oe-textarea w-full" rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />
        </label>
      </div>
    </WideModal>
  );
}
