import { useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { ChevronUp, ExternalLink, Lightbulb, MessageCircleQuestion, MessageSquare, Search, WifiOff } from 'lucide-react';
import clsx from 'clsx';
import { SideDrawer } from '@/shared/ui/SideDrawer';
import { communityUrl, useCommunityLinksEnabled } from '@/shared/lib/community';
import {
  COMMUNITY_FEED_KEY,
  fetchCommunityFeed,
  selectTab,
  topicUrl,
  useCommunityDrawer,
  type CommunityItem,
  type CommunityItemStatus,
  type CommunityTab,
} from './api';

const TABS: CommunityTab[] = ['ideas', 'questions', 'shipped'];
const FEED_STALE_MS = 10 * 60 * 1000;

const STATUS_CLASS: Record<CommunityItemStatus, string> = {
  new: 'bg-surface-secondary text-content-secondary',
  planned: 'bg-oe-blue/10 text-oe-blue',
  in_progress: 'bg-amber-500/10 text-amber-700 dark:text-amber-300',
  answered: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  shipped: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  declined: 'bg-surface-secondary text-content-tertiary',
};

/** Mounted once in the header; opened from the help menu and the sidebar row. */
export function CommunityDrawerHost() {
  const enabled = useCommunityLinksEnabled();
  const open = useCommunityDrawer((s) => s.open);
  if (!enabled || !open) return null;
  return <CommunityDrawer />;
}

export function CommunityDrawer() {
  const { t } = useTranslation();
  const { open, tab, close, setTab } = useCommunityDrawer();
  const [query, setQuery] = useState('');
  const tabRefs = useRef<Record<CommunityTab, HTMLButtonElement | null>>({ ideas: null, questions: null, shipped: null });
  const feed = useQuery({
    queryKey: COMMUNITY_FEED_KEY,
    queryFn: fetchCommunityFeed,
    staleTime: FEED_STALE_MS,
    retry: false,
  });
  const items = feed.data?.items ?? [];
  const rows = useMemo(() => selectTab(items, tab, query), [items, tab, query]);
  const state = feed.isError ? 'offline' : feed.data?.state;
  const voteInApp = feed.data?.vote_in_app === true;

  const tabLabel: Record<CommunityTab, string> = {
    ideas: t('community.drawer_tab_ideas', { defaultValue: 'Ideas' }),
    questions: t('community.drawer_tab_questions', { defaultValue: 'Questions' }),
    shipped: t('community.drawer_tab_shipped', { defaultValue: 'Shipped recently' }),
  };

  const onTabKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = TABS[(TABS.indexOf(tab) + step + TABS.length) % TABS.length] ?? 'ideas';
    setTab(next);
    tabRefs.current[next]?.focus();
  };

  return (
    <SideDrawer
      open={open}
      onClose={close}
      widthClass="max-w-md"
      title={t('community.drawer_title', { defaultValue: 'What others ask for' })}
      className="flex flex-col"
    >
      <div className="flex min-h-0 flex-1 flex-col" data-testid="community-drawer">
        <div className="space-y-2 border-b border-border-light px-4 pb-3 pt-3">
          <p className="text-xs leading-snug text-content-tertiary">
            {t('community.drawer_subtitle', {
              defaultValue: 'Ideas and questions from OpenConstructionERP users. Vote or join on the community page.',
            })}
          </p>
          <div role="tablist" aria-label={t('community.drawer_title', { defaultValue: 'What others ask for' })} className="flex gap-1">
            {TABS.map((key) => (
              <button
                key={key}
                ref={(el) => {
                  tabRefs.current[key] = el;
                }}
                type="button"
                role="tab"
                id={`community-tab-${key}`}
                aria-selected={tab === key}
                aria-controls="community-tabpanel"
                tabIndex={tab === key ? 0 : -1}
                onClick={() => setTab(key)}
                onKeyDown={onTabKey}
                data-testid={`community-tab-${key}`}
                className={clsx(
                  'h-7 rounded-md px-2.5 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
                  tab === key
                    ? 'bg-surface-secondary text-content-primary'
                    : 'text-content-tertiary hover:bg-surface-secondary hover:text-content-primary',
                )}
              >
                {tabLabel[key]}
              </button>
            ))}
          </div>
          <label className="relative block">
            <span className="sr-only">{t('community.drawer_search', { defaultValue: 'Search topics' })}</span>
            <Search size={13} strokeWidth={1.75} aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-content-quaternary" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('community.drawer_search', { defaultValue: 'Search topics' })}
              data-testid="community-search"
              className="h-8 w-full rounded-md border border-border-light bg-surface-primary pl-8 pr-2 text-sm text-content-primary placeholder:text-content-quaternary focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40"
            />
          </label>
        </div>

        <div
          role="tabpanel"
          id="community-tabpanel"
          aria-labelledby={`community-tab-${tab}`}
          aria-busy={feed.isLoading}
          className="min-h-0 flex-1 overflow-y-auto"
        >
          {state === 'stale' && (
            <p className="px-4 pt-2 text-2xs text-content-tertiary" data-testid="community-stale">
              {t('community.drawer_stale', { defaultValue: 'Showing an earlier copy. The community site is not reachable right now.' })}
            </p>
          )}
          {feed.isLoading ? (
            <ul className="space-y-2 p-4" aria-hidden>
              {[0, 1, 2, 3].map((n) => (
                <li key={n} className="h-12 animate-pulse rounded-md bg-surface-secondary" />
              ))}
            </ul>
          ) : state === 'offline' || state === 'disabled' ? (
            <EmptyState
              icon={WifiOff}
              testId="community-offline"
              title={
                state === 'disabled'
                  ? t('community.drawer_disabled', { defaultValue: 'The community feed is turned off on this server.' })
                  : t('community.drawer_offline', { defaultValue: 'The community feed cannot be loaded. This server may have no internet access.' })
              }
            />
          ) : rows.length === 0 ? (
            <EmptyState
              icon={tab === 'questions' ? MessageCircleQuestion : Lightbulb}
              testId="community-empty"
              title={
                query
                  ? t('community.drawer_no_match', { defaultValue: 'No topics match your search.' })
                  : t('community.drawer_empty', { defaultValue: 'Nothing here yet.' })
              }
            />
          ) : (
            <ul className="divide-y divide-border-light" data-testid="community-list">
              {rows.map((item) => (
                <CommunityRow key={item.id} item={item} showVote={tab === 'ideas' && !voteInApp} />
              ))}
            </ul>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-border-light px-4 py-3">
          <FooterLink href={communityUrl(tab === 'questions' ? 'question' : 'idea')}>
            {tab === 'questions'
              ? t('community.ask_question', { defaultValue: 'Ask a question' })
              : t('community.suggest_idea', { defaultValue: 'Suggest an idea' })}
          </FooterLink>
          <FooterLink href={communityUrl()} quiet>
            {t('community.drawer_open_page', { defaultValue: 'Open the community page' })}
          </FooterLink>
        </div>
      </div>
    </SideDrawer>
  );
}

function CommunityRow({ item, showVote }: { item: CommunityItem; showVote: boolean }) {
  const { t } = useTranslation();
  const href = topicUrl(item);
  const status: Record<CommunityItemStatus, string> = {
    new: t('community.status_new', { defaultValue: 'Open' }),
    planned: t('community.status_planned', { defaultValue: 'Planned' }),
    in_progress: t('community.status_in_progress', { defaultValue: 'In progress' }),
    answered: t('community.status_answered', { defaultValue: 'Answered' }),
    shipped: item.release_version
      ? t('community.status_shipped_in', { defaultValue: 'Shipped in {{version}}', version: item.release_version })
      : t('community.status_shipped', { defaultValue: 'Shipped' }),
    declined: t('community.status_declined', { defaultValue: 'Declined' }),
  };
  return (
    <li className="group px-4 py-2.5 hover:bg-surface-secondary/60" data-testid="community-row">
      <div className="flex items-start gap-3">
        <div
          className="flex w-9 shrink-0 flex-col items-center rounded-md border border-border-light py-0.5 text-content-secondary"
          title={t('community.votes', { defaultValue: 'Votes: {{count}}', count: item.votes })}
        >
          <ChevronUp size={13} strokeWidth={1.75} aria-hidden />
          <span className="text-xs font-semibold tabular-nums">{item.votes}</span>
          <span className="sr-only">{t('community.votes', { defaultValue: 'Votes: {{count}}', count: item.votes })}</span>
        </div>
        <div className="min-w-0 flex-1">
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="block text-sm font-medium leading-snug text-content-primary hover:text-oe-blue focus:outline-none focus-visible:underline"
          >
            {item.title}
          </a>
          <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-2xs text-content-tertiary">
            <span className={clsx('rounded px-1.5 py-px font-medium', STATUS_CLASS[item.status])}>{status[item.status]}</span>
            {item.module && <span className="truncate">{item.module}</span>}
            <span
              className="inline-flex items-center gap-1"
              title={t('community.comments', { defaultValue: 'Comments: {{count}}', count: item.comments })}
            >
              <MessageSquare size={11} strokeWidth={1.75} aria-hidden />
              <span className="tabular-nums">{item.comments}</span>
              <span className="sr-only">{t('community.comments', { defaultValue: 'Comments: {{count}}', count: item.comments })}</span>
            </span>
            {showVote && (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="community-vote-link"
                className="ml-auto inline-flex items-center gap-1 text-content-tertiary hover:text-oe-blue focus:outline-none focus-visible:underline"
              >
                {t('community.vote_on_site', { defaultValue: 'Vote on the website' })}
                <ExternalLink size={10} strokeWidth={1.75} aria-hidden />
              </a>
            )}
          </div>
        </div>
      </div>
    </li>
  );
}

function EmptyState({ icon: Icon, title, testId }: { icon: typeof WifiOff; title: string; testId: string }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center" data-testid={testId} role="status">
      <Icon size={20} strokeWidth={1.5} aria-hidden className="text-content-quaternary" />
      <p className="max-w-xs text-sm text-content-tertiary">{title}</p>
    </div>
  );
}

function FooterLink({ href, children, quiet = false }: { href: string; children: React.ReactNode; quiet?: boolean }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={clsx(
        'inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40',
        quiet
          ? 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary'
          : 'border border-border-light bg-surface-primary text-content-primary hover:bg-surface-secondary',
      )}
    >
      {children}
      <ExternalLink size={11} strokeWidth={1.75} aria-hidden className="text-content-quaternary" />
    </a>
  );
}
