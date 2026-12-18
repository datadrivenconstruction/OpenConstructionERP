// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The price round of a package in one card: the deadline reminder, award per section,
 * a returned workbook checked against the package before it becomes a bid, and the
 * drawings that go out with it.
 */

import { fmtList, formatDateValue } from '@/shared/lib/formatters';
import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { Button } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';

import { bidsForAward, type BidTotalLike } from './analysis';
import { refreshBidViews } from './bidQueries';
import { searchProjectDocuments } from './awardExchange';
import { priceRoundApi, sendBidderWorkbook, type XlsxImportPreview } from './priceRoundApi';

interface PriceRoundPackage {
  id: string;
  project_id: string;
  status: string;
  bids: { id: string; company_name: string; status?: string }[];
}

const CLOSED = new Set(['awarded', 'closed', 'cancelled']);

export function PriceRoundPanel({
  pkg,
  bidTotals,
  onImported,
}: {
  pkg: PriceRoundPackage;
  bidTotals?: BidTotalLike[];
  /** Called once the comparison has the imported bid, e.g. to bring it into view. */
  onImported?: (bidId: string) => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.addToast);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['price-round', pkg.id] });
    qc.invalidateQueries({ queryKey: ['tendering-package', pkg.id] });
  };
  const fail = (e: unknown) => toast({ type: 'error', title: getErrorMessage(e) });

  const reminder = useQuery({ queryKey: ['price-round', pkg.id, 'reminder'], queryFn: () => priceRoundApi.reminderPlan(pkg.id) });
  const sections = useQuery({ queryKey: ['price-round', pkg.id, 'sections'], queryFn: () => priceRoundApi.sectionAwards(pkg.id) });
  const excerpts = useQuery({ queryKey: ['price-round', pkg.id, 'excerpts'], queryFn: () => priceRoundApi.excerpts(pkg.id) });

  const send = useMutation({
    mutationFn: (force: boolean) => priceRoundApi.sendReminder(pkg.id, force),
    onSuccess: (r) => {
      toast({ type: 'success', title: t('tendering.round.reminder_sent', { defaultValue: 'Reminders sent: {{n}}', n: r.sent }) });
      refresh();
    },
    onError: fail,
  });

  const [picked, setPicked] = useState<Record<string, string>>({});
  const award = useMutation({
    mutationFn: () =>
      priceRoundApi.awardSections(
        pkg.id,
        Object.entries(picked)
          .filter(([, bid]) => bid)
          .map(([section_id, bid_id]) => ({ section_id, bid_id })),
      ),
    onSuccess: () => {
      setPicked({});
      refresh();
      qc.invalidateQueries({ queryKey: ['boq'] });
    },
    onError: fail,
  });

  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [company, setCompany] = useState('');
  const [preview, setPreview] = useState<XlsxImportPreview | null>(null);
  const check = useMutation({
    mutationFn: (f: File) => sendBidderWorkbook<XlsxImportPreview>(pkg.id, f),
    onSuccess: (p) => {
      setPreview(p);
      if (!company) setCompany(p.bidder);
    },
    onError: fail,
  });
  const importBid = useMutation({
    mutationFn: () => sendBidderWorkbook<{ id: string }>(pkg.id, file!, { name: company.trim() }),
    onSuccess: async (bid) => {
      const name = company.trim();
      setFile(null);
      setPreview(null);
      setCompany('');
      if (fileRef.current) fileRef.current.value = '';
      await refreshBidViews(qc, pkg.id);
      toast({
        type: 'success',
        title: t('tendering.round.xlsx_imported', { defaultValue: 'Bid of {{name}} imported; the comparison is updated', name }),
      });
      onImported?.(bid.id);
    },
    onError: fail,
  });

  const [docSearch, setDocSearch] = useState('');
  const docs = useQuery({
    queryKey: ['price-round', pkg.id, 'docs', docSearch],
    queryFn: () => searchProjectDocuments(pkg.project_id, docSearch),
    enabled: docSearch.trim().length > 1,
  });
  const saveExcerpts = useMutation({
    mutationFn: (items: NonNullable<typeof excerpts.data>['items']) => priceRoundApi.setExcerpts(pkg.id, items),
    onSuccess: refresh,
    onError: fail,
  });

  const open = !CLOSED.has(pkg.status);
  const plan = reminder.data;

  return (
    <section className="rounded-xl border border-border-light p-4 space-y-5" data-testid="price-round-panel">
      <h3 className="text-base font-semibold">{t('tendering.round.title', { defaultValue: 'Price round' })}</h3>

      <div>
        <h4 className="text-sm font-medium">{t('tendering.round.reminders', { defaultValue: 'Deadline reminders' })}</h4>
        {plan && (
          <p className="text-sm text-content-secondary" data-testid="reminder-state">
            {plan.stage_days != null
              ? t('tendering.round.reminder_next', {
                  defaultValue: 'Reminder stage: {{days}} days before the deadline. Firms that have not answered: {{n}}',
                  days: plan.stage_days,
                  n: plan.recipients?.length ?? 0,
                })
              : t('tendering.round.reminder_none', { defaultValue: 'No reminder is due' })}
          </p>
        )}
        <Button
          size="sm"
          variant="secondary"
          disabled={!open || send.isPending || !plan || (plan.findings?.length ?? 0) > 0}
          onClick={() => send.mutate(plan?.stage_days == null)}
        >
          {t('tendering.round.reminder_send', { defaultValue: 'Send reminder now' })}
        </Button>
      </div>

      <div>
        <h4 className="text-sm font-medium">{t('tendering.round.sections', { defaultValue: 'Award by section' })}</h4>
        <ul className="space-y-1" data-testid="section-awards">
          {(sections.data?.sections ?? []).map((s) => (
            <li key={s.section_id} className="flex items-center gap-2 text-sm">
              <span className="w-64 truncate">
                {s.ordinal} {s.description}
              </span>
              {s.award ? (
                <span className="text-content-secondary">
                  {t('tendering.round.section_awarded', {
                    defaultValue: 'Awarded to {{name}}',
                    name: s.award.company_name ?? pkg.bids.find((b) => b.id === s.award?.bid_id)?.company_name ?? '',
                  })}
                </span>
              ) : (
                <select
                  className="oe-input"
                  aria-label={t('tendering.round.section_pick_bid', { defaultValue: 'Choose a bid' })}
                  value={picked[s.section_id] ?? ''}
                  disabled={!open}
                  onChange={(e) => setPicked({ ...picked, [s.section_id]: e.target.value })}
                >
                  <option value="">{t('tendering.round.section_pick_bid', { defaultValue: 'Choose a bid' })}</option>
                  {bidsForAward(pkg.bids, bidTotals).map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.unpriced > 0
                        ? t('tendering.bid_incomplete_option', {
                            defaultValue: '{{name}} (incomplete: {{count}} lines not priced)',
                            name: b.company_name,
                            count: b.unpriced,
                          })
                        : b.company_name}
                    </option>
                  ))}
                </select>
              )}
            </li>
          ))}
        </ul>
        <Button
          size="sm"
          className="mt-2"
          disabled={award.isPending || Object.values(picked).every((v) => !v)}
          onClick={() => award.mutate()}
        >
          {t('tendering.round.section_award', { defaultValue: 'Award sections' })}
        </Button>
      </div>

      <div>
        <h4 className="text-sm font-medium">{t('tendering.round.xlsx', { defaultValue: 'Import a priced workbook' })}</h4>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".xlsx,.csv"
            data-testid="xlsx-file"
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              setFile(f);
              setPreview(null);
              if (f) check.mutate(f);
            }}
          />
          <input
            className="oe-input"
            value={company}
            placeholder={t('tendering.round.xlsx_company', { defaultValue: 'Company' })}
            aria-label={t('tendering.round.xlsx_company', { defaultValue: 'Company' })}
            onChange={(e) => setCompany(e.target.value)}
          />
          <Button
            size="sm"
            disabled={!file || !company.trim() || !preview || preview.blocking || importBid.isPending}
            onClick={() => importBid.mutate()}
          >
            {t('tendering.round.xlsx_import', { defaultValue: 'Import bid' })}
          </Button>
        </div>
        {preview && (
          <div className="mt-2 text-sm" data-testid="xlsx-report">
            {preview.blocking ? (
              <p role="alert" className="text-semantic-error">
                {t('tendering.round.xlsx_blocked', { defaultValue: 'The file cannot be imported' })}: {fmtList(preview.file_issues)}
              </p>
            ) : (
              <p>
                {t('tendering.round.xlsx_matched', {
                  defaultValue: 'Matched lines: {{matched}}, priced: {{priced}}',
                  matched: preview.matched,
                  priced: preview.priced,
                })}
              </p>
            )}
            {preview.replaces_bid_id && (
              <p className="text-semantic-warning" data-testid="xlsx-replaces">
                {t('tendering.round.xlsx_replaces', {
                  defaultValue: 'Replaces the bid of {{date}}; it is kept in the bid history.',
                  date: preview.replaces_submitted_at ? formatDateValue(preview.replaces_submitted_at, { dateStyle: 'medium' }) : '-',
                })}
              </p>
            )}
            {preview.unmatched.length > 0 && (
              <>
                <p className="font-medium">{t('tendering.round.xlsx_unmatched', { defaultValue: 'Lines not matched' })}</p>
                <ul>
                  {preview.unmatched.map((r) => (
                    <li key={r.row}>
                      {r.row}: {r.ordinal} {r.description} ({fmtList(r.issues)})
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        )}
      </div>

      <div>
        <h4 className="text-sm font-medium">{t('tendering.round.excerpts', { defaultValue: 'Drawing excerpts' })}</h4>
        <p className="text-sm text-content-secondary">
          {t('tendering.round.excerpt_count', {
            defaultValue: 'Drawings sent with this package: {{n}}',
            n: excerpts.data?.total ?? 0,
          })}
        </p>
        <input
          className="oe-input"
          value={docSearch}
          aria-label={t('tendering.round.excerpt_search', { defaultValue: 'Find a drawing' })}
          placeholder={t('tendering.round.excerpt_search', { defaultValue: 'Find a drawing' })}
          onChange={(e) => setDocSearch(e.target.value)}
        />
        <ul className="mt-1 text-sm">
          {(docs.data ?? []).map((d) => (
            <li key={d.id}>
              <button
                type="button"
                className="underline"
                disabled={saveExcerpts.isPending}
                onClick={() =>
                  saveExcerpts.mutate([
                    ...(excerpts.data?.items ?? []),
                    { document_id: d.id, page: null, label: d.name, position_ids: [] },
                  ])
                }
              >
                {d.name}
              </button>
            </li>
          ))}
        </ul>
        <ul className="mt-1 text-sm">
          {(excerpts.data?.items ?? []).map((x, i) => (
            <li key={`${x.document_id}-${i}`} className="flex gap-2">
              <span>{x.label || x.document_id}</span>
              <button
                type="button"
                aria-label={t('tendering.round.excerpt_remove', { defaultValue: 'Remove' })}
                onClick={() => saveExcerpts.mutate((excerpts.data?.items ?? []).filter((_, j) => j !== i))}
              >
                x
              </button>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
