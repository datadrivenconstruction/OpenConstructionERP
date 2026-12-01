// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// MeetingSeriesRegisterDialog — the project's recurring meetings in one list:
// next date, open and overdue actions carried across the series, and the CDE
// folder the series' issued minutes are filed in.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { Badge, Button, WideModal } from '@/shared/ui';
import { fetchMeetingSeries, type MeetingSeriesSummary } from './minutesCdeApi';
import { SeriesActionRegisterDialog } from './SeriesActionRegisterDialog';

interface Props {
  projectId: string;
  onClose: () => void;
}

export function MeetingSeriesRegisterDialog({ projectId, onClose }: Props) {
  const { t } = useTranslation();
  const [actionsFor, setActionsFor] = useState<string | null>(null);

  const seriesQ = useQuery<MeetingSeriesSummary[]>({
    queryKey: ['meeting-series', projectId],
    queryFn: () => fetchMeetingSeries(projectId),
    staleTime: 15_000,
  });
  const rows = seriesQ.data ?? [];

  return (
    <>
      <WideModal
        open
        onClose={onClose}
        size="xl"
        title={t('meetings.series_register_dialog_title', { defaultValue: 'Meeting series' })}
        subtitle={t('meetings.series_register_dialog_subtitle', {
          defaultValue: 'Open actions carry over from each meeting to the next one of its series.',
        })}
      >
        {seriesQ.isLoading ? (
          <div className="flex items-center gap-2 justify-center py-10 text-sm text-content-tertiary">
            <Loader2 size={16} className="animate-spin" />
            {t('common.loading', { defaultValue: 'Loading…' })}
          </div>
        ) : rows.length === 0 ? (
          <p className="py-10 text-center text-sm text-content-secondary" data-testid="series-empty">
            {t('meetings.series_register_empty', { defaultValue: 'No recurring meeting series yet.' })}
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="series-register-table">
              <thead>
                <tr className="text-left text-xs text-content-tertiary">
                  <th className="py-2 pr-3">{t('meetings.series_col_series', { defaultValue: 'Series' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_meetings', { defaultValue: 'Meetings' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_last', { defaultValue: 'Last' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_next', { defaultValue: 'Next' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_open', { defaultValue: 'Open actions' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_overdue', { defaultValue: 'Overdue' })}</th>
                  <th className="py-2 pr-3">{t('meetings.series_col_folder', { defaultValue: 'CDE folder' })}</th>
                  <th className="py-2" />
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.series_id} className="border-t border-border-light">
                    <td className="py-2 pr-3 font-medium text-content-primary">{s.title}</td>
                    <td className="py-2 pr-3">{s.meetings}</td>
                    <td className="py-2 pr-3">{s.last_meeting_date ?? '-'}</td>
                    <td className="py-2 pr-3">{s.next_meeting_date ?? '-'}</td>
                    <td className="py-2 pr-3">{s.open_actions}</td>
                    <td className="py-2 pr-3">
                      {s.overdue_actions > 0 ? (
                        <Badge variant="error" size="sm">
                          {s.overdue_actions}
                        </Badge>
                      ) : (
                        0
                      )}
                    </td>
                    <td className="py-2 pr-3 font-mono text-xs">{s.folder}</td>
                    <td className="py-2 text-right">
                      <Button variant="ghost" size="sm" onClick={() => setActionsFor(s.series_id)}>
                        {t('meetings.series_view_actions', { defaultValue: 'Actions' })}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </WideModal>
      {actionsFor && <SeriesActionRegisterDialog seriesId={actionsFor} onClose={() => setActionsFor(null)} />}
    </>
  );
}
