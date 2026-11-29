// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Recurring lines: every line that appears more than once in the bill (same
 * description and unit), with its occurrences and a flag when they are priced
 * differently. One rate can be applied to all occurrences at once, the unit
 * price schedule view of the bill.
 *
 * Issue #593: the occurrences can also be linked. Linked occurrences share
 * description, unit, rate and resources: an edit of any of them in the bill
 * reaches the others, and each keeps its own quantity.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Link2, Link2Off, Repeat, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { parsePastedNumber } from '@/shared/lib/parseDecimal';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { boqApi, type Position } from './api';
import { recurringLines, type RecurringLine } from './boqStructure';

interface RecurringLinesPanelProps {
  open: boolean;
  boqId: string;
  positions: Position[];
  readOnly?: boolean;
  onClose: () => void;
  onDone: (message: string) => void;
  onError: (message: string) => void;
}

export function RecurringLinesPanel({ open, boqId, positions, readOnly, onClose, onDone, onError }: RecurringLinesPanelProps) {
  const { t } = useTranslation();
  const lines = useMemo(() => recurringLines(positions), [positions]);
  const ordinals = useMemo(() => new Map(positions.map((p) => [p.id, p.ordinal])), [positions]);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [rate, setRate] = useState('');
  const [sourceId, setSourceId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  if (!open) return null;

  const run = async (work: () => Promise<string>) => {
    setSaving(true);
    try {
      onDone(await work());
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const apply = async (line: RecurringLine) => {
    const parsed = parsePastedNumber(rate, getNumberLocale()).value;
    if (parsed === null || !Number.isFinite(parsed) || parsed < 0) {
      onError(t('boq.recurring_bad_rate', { defaultValue: 'Enter a unit rate of 0 or more.' }));
      return;
    }
    await run(async () => {
      const res = await boqApi.bulkUpdatePositions(boqId, { ids: line.ids, set_rate: String(parsed) });
      setOpenKey(null);
      setRate('');
      return t('boq.recurring_applied', {
        defaultValue: 'Rate applied: {{updated}}. Left as they were: {{unchanged}}',
        updated: res.updated,
        unchanged: res.unchanged,
      });
    });
  };

  const link = (line: RecurringLine) => {
    const linkable = [...line.linkedIds, ...line.detachedIds];
    const source = line.groupId ? line.linkedIds[0]! : sourceId && linkable.includes(sourceId) ? sourceId : linkable[0]!;
    const ids = line.detachedIds.filter((id) => id !== source);
    return run(async () => {
      const res = await boqApi.linkPeers(boqId, ids, source);
      return t('boq.recurring_linked', {
        defaultValue: 'Linked {{count}} occurrence(s) to line {{ordinal}}. They now share its rate and resources.',
        count: res.linked,
        ordinal: ordinals.get(source) ?? '',
      });
    });
  };

  const detach = (id: string) =>
    run(async () => {
      await boqApi.unlinkPosition(id);
      return t('boq.recurring_detached', {
        defaultValue: 'Line {{ordinal}} detached. It keeps its values and no longer follows the others.',
        ordinal: ordinals.get(id) ?? '',
      });
    });

  return (
    <aside
      className="fixed right-0 top-0 z-drawer h-full w-[420px] max-w-full bg-surface-primary border-l border-border-light shadow-2xl flex flex-col"
      aria-label={t('boq.recurring_title', { defaultValue: 'Recurring lines' })}
    >
      <div className="flex items-center justify-between px-4 py-3 border-b border-border-light">
        <div className="flex items-center gap-2">
          <Repeat size={16} className="text-oe-blue" />
          <h2 className="oe-card-title">{t('boq.recurring_title', { defaultValue: 'Recurring lines' })}</h2>
        </div>
        <button onClick={onClose} aria-label={t('common.close', { defaultValue: 'Close' })} className="p-1.5 rounded-lg hover:bg-surface-secondary">
          <X size={16} className="text-content-tertiary" />
        </button>
      </div>
      <p className="px-4 py-2 text-xs text-content-secondary">
        {t('boq.recurring_hint', {
          defaultValue:
            'Lines with the same description and unit that appear more than once. Price each one once and the rate is written to every occurrence. Lines priced from resources keep their own rate.',
        })}
      </p>
      <p className="px-4 pb-2 text-xs text-content-secondary">
        {t('boq.recurring_link_hint', {
          defaultValue:
            'Link the occurrences to keep them together: an edit of the rate, description or resources of any of them reaches the others. Quantities stay per line.',
        })}
      </p>
      <div className="flex-1 overflow-y-auto divide-y divide-border-light">
        {lines.length === 0 && (
          <p className="px-4 py-6 text-xs text-content-tertiary">
            {t('boq.recurring_none', { defaultValue: 'No line appears more than once in this bill.' })}
          </p>
        )}
        {lines.map((line) => {
          const linked = new Set(line.linkedIds);
          const linkable = line.linkedIds.length + line.detachedIds.length;
          const source = sourceId && line.detachedIds.includes(sourceId) ? sourceId : line.detachedIds[0];
          return (
            <div key={line.key} className="px-4 py-2" data-testid="recurring-line">
              <button
                type="button"
                className="w-full text-left flex items-start justify-between gap-2"
                onClick={() => {
                  setOpenKey(openKey === line.key ? null : line.key);
                  setSourceId(null);
                }}
              >
                <span className="text-xs font-medium">
                  {line.description} <span className="font-mono text-content-tertiary">{line.unit}</span>
                </span>
                <span className="flex items-center gap-1 text-xs text-content-secondary whitespace-nowrap">
                  {line.groupId && (
                    <Link2
                      size={14}
                      className="text-oe-blue"
                      aria-label={t('boq.recurring_linked_badge', {
                        defaultValue: '{{count}} linked',
                        count: line.linkedIds.length,
                      })}
                    />
                  )}
                  {line.drifting && (
                    <AlertTriangle
                      size={14}
                      className="text-semantic-warning"
                      aria-label={t('boq.recurring_drifting', { defaultValue: 'Priced differently' })}
                    />
                  )}
                  {t('boq.recurring_count', { defaultValue: 'Occurrences: {{count}}', count: line.ids.length })}
                </span>
              </button>
              {openKey === line.key && (
                <div className="mt-2 space-y-2">
                  <div className="flex flex-wrap gap-1">
                    {line.ids.map((id, i) => {
                      const isLinked = linked.has(id);
                      const pickable = !readOnly && !line.groupId && line.detachedIds.includes(id);
                      const label = `${ordinals.get(id)} · ${line.rates[i]!.toLocaleString(getNumberLocale(), { minimumFractionDigits: 2 })}`;
                      return (
                        <span
                          key={id}
                          data-testid="recurring-occurrence"
                          data-linked={isLinked ? 'true' : 'false'}
                          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-xs ${
                            isLinked
                              ? 'bg-oe-blue/10 text-oe-blue'
                              : pickable && id === source
                                ? 'bg-surface-secondary ring-1 ring-oe-blue'
                                : 'bg-surface-secondary'
                          }`}
                        >
                          {isLinked && <Link2 size={10} aria-hidden="true" />}
                          {pickable ? (
                            <button
                              type="button"
                              onClick={() => setSourceId(id)}
                              aria-pressed={id === source}
                              title={t('boq.recurring_pick_source', { defaultValue: 'Link the others to this line' })}
                            >
                              {label}
                            </button>
                          ) : (
                            label
                          )}
                          {isLinked && !readOnly && (
                            <button
                              type="button"
                              onClick={() => detach(id)}
                              disabled={saving}
                              className="ml-0.5 rounded hover:bg-oe-blue/20"
                              aria-label={t('boq.recurring_detach', { defaultValue: 'Detach line {{ordinal}}', ordinal: ordinals.get(id) ?? '' })}
                              title={t('boq.recurring_detach', { defaultValue: 'Detach line {{ordinal}}', ordinal: ordinals.get(id) ?? '' })}
                            >
                              <Link2Off size={10} />
                            </button>
                          )}
                        </span>
                      );
                    })}
                  </div>
                  {line.groupId && (
                    <p className="text-xs text-content-secondary">
                      {t('boq.recurring_group_status', {
                        defaultValue: '{{linked}} of {{count}} occurrences are linked. Edit any of them in the bill and the others follow.',
                        linked: line.linkedIds.length,
                        count: line.ids.length,
                      })}
                    </p>
                  )}
                  {line.blockedIds.length > 0 && (
                    <p className="text-xs text-content-tertiary">
                      {t('boq.recurring_blocked', {
                        defaultValue: '{{count}} occurrence(s) follow a shared code or another group and stay as they are.',
                        count: line.blockedIds.length,
                      })}
                    </p>
                  )}
                  {!readOnly && (
                    <>
                      {!line.groupId && linkable > 1 && (
                        <div className="space-y-1">
                          <p className="text-xs text-content-tertiary">
                            {t('boq.recurring_link_from', {
                              defaultValue: 'The others take the rate and resources of line {{ordinal}}. Click another line to start from it.',
                              ordinal: (source && ordinals.get(source)) ?? '',
                            })}
                          </p>
                          <Button variant="secondary" size="sm" icon={<Link2 size={14} />} onClick={() => link(line)} disabled={saving}>
                            {t('boq.recurring_link', { defaultValue: 'Link the occurrences' })}
                          </Button>
                        </div>
                      )}
                      {line.groupId && line.detachedIds.length > 0 && (
                        <Button variant="secondary" size="sm" icon={<Link2 size={14} />} onClick={() => link(line)} disabled={saving}>
                          {t('boq.recurring_reconnect', {
                            defaultValue: 'Reconnect the detached lines ({{count}})',
                            count: line.detachedIds.length,
                          })}
                        </Button>
                      )}
                      <div className="flex items-center gap-2">
                        <input
                          value={rate}
                          onChange={(e) => setRate(e.target.value)}
                          inputMode="decimal"
                          placeholder={t('boq.unit_rate', { defaultValue: 'Rate' })}
                          aria-label={t('boq.unit_rate', { defaultValue: 'Rate' })}
                          className="oe-input-sm w-32 tabular-nums"
                        />
                        <Button variant="primary" size="sm" onClick={() => apply(line)} disabled={!rate.trim() || saving} loading={saving}>
                          {t('boq.recurring_apply', { defaultValue: 'Apply to all' })}
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
