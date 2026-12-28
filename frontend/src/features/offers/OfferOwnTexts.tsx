// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Text blocks a user adds to an offer, and company texts that changed after a draft took them over. */
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Badge } from '@/shared/ui/Badge';
import { Button } from '@/shared/ui/Button';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import {
  TEXT_KINDS,
  insertAt,
  useApplyTextChanges,
  useResetOfferText,
  useTextBlocks,
  useTextChanges,
  type Offer,
  type OfferPatch,
  type StandardTextKind,
  type TextEntry,
} from './api';
import { PlaceholderChips } from './offerParts';
import { useServerField } from './useServerField';
import { fmtList } from '@/shared/lib/formatters';

const inputCls = 'oe-input w-full';
const PREFIX = 'custom:';
/** As many own blocks as the server accepts on one offer. */
const MAX_BLOCKS = 12;

/** The key an own block is stored under; a library block keeps its library id. */
export function ownTextKey(id: string): string {
  return PREFIX + id.replace(/-/g, '').toLowerCase();
}

export function ownTextKeys(texts: Record<string, TextEntry>): string[] {
  return Object.keys(texts).filter((key) => key.startsWith(PREFIX));
}

/** 32 hex digits; `crypto.randomUUID` is missing on plain http, where many self-hosted servers run. */
export function newTextId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
}

function useKindName() {
  const { t } = useTranslation();
  return (kind: string) => t(`offers.texts.kind.${kind}`, { defaultValue: kind });
}

export function PositionSelect({ value, disabled, onChange }: { value: string; disabled?: boolean; onChange: (v: StandardTextKind) => void }) {
  const { t } = useTranslation();
  const name = useKindName();
  return (
    <label className="flex items-center gap-2 text-xs">
      {t('offers.texts.position', { defaultValue: 'Printed after' })}
      <select className="oe-input oe-select w-auto" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as StandardTextKind)}>
        {TEXT_KINDS.map((kind) => (
          <option key={kind} value={kind}>{name(kind)}</option>
        ))}
      </select>
    </label>
  );
}

export function OwnTexts({ offer, readOnly, onSave }: { offer: Offer; readOnly: boolean; onSave: (p: OfferPatch) => void }) {
  const { t } = useTranslation();
  const keys = ownTextKeys(offer.texts);
  const library = useTextBlocks(offer.project_id);
  const language = offer.locale.split('-')[0]?.toLowerCase();
  const available = (library.data ?? [])
    .filter((b) => b.kind === 'custom' && !keys.includes(ownTextKey(b.id)))
    .sort((a, b) => Number(b.language === language) - Number(a.language === language));
  const blank = () =>
    onSave({
      texts: {
        [ownTextKey(newTextId())]: {
          source: 'offer', body: '', block_id: null, position: 'conditions',
          title: t('offers.texts.new_block', { defaultValue: 'New text block' }),
        },
      },
    });
  if (readOnly && keys.length === 0) return null;
  return (
    <section className="mt-5 border-t border-border-light pt-4">
      <h3 className="mb-2 text-sm font-medium">{t('offers.texts.kind.custom', { defaultValue: 'Own text blocks' })}</h3>
      <div className="space-y-4">
        {keys.map((key) => (
          <OwnTextCard key={key} offer={offer} textKey={key} entry={offer.texts[key] as TextEntry} readOnly={readOnly} onSave={onSave} />
        ))}
      </div>
      {!readOnly && keys.length < MAX_BLOCKS && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onClick={blank}>{t('offers.texts.add_block', { defaultValue: 'Add text block' })}</Button>
          {available.map((b) => (
            <Button
              key={b.id}
              size="sm"
              variant="ghost"
              title={b.body}
              onClick={() => onSave({ texts: { [ownTextKey(b.id)]: { source: b.scope, body: b.body, block_id: b.id, title: b.name, position: b.position } } })}
            >
              + {b.name} ({b.language})
            </Button>
          ))}
        </div>
      )}
    </section>
  );
}

function OwnTextCard({ offer, textKey, entry, readOnly, onSave }: { offer: Offer; textKey: string; entry: TextEntry; readOnly: boolean; onSave: (p: OfferPatch) => void }) {
  const { t } = useTranslation();
  const [title, setTitle, releaseTitle] = useServerField(entry.title ?? '');
  const [body, setBody, releaseBody] = useServerField(entry.body);
  const area = useRef<HTMLTextAreaElement>(null);
  const reset = useResetOfferText(offer.id);
  const position = entry.position ?? 'conditions';

  const save = (over: { position?: StandardTextKind } = {}) =>
    onSave({ texts: { [textKey]: { source: 'offer', body, block_id: null, title: title.trim() || (entry.title ?? ''), position, ...over } } });
  const commit = () => {
    setTitle(title.trim() || (entry.title ?? ''));
    // Unchanged text follows the server again.
    if ((title.trim() || entry.title) === entry.title) releaseTitle();
    if (body === entry.body) releaseBody();
    if (body !== entry.body || (title.trim() && title.trim() !== entry.title)) save();
  };

  return (
    <div data-testid="own-text">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <input
          className="oe-input min-w-0 flex-1"
          aria-label={t('common.title', { defaultValue: 'Title' })}
          value={title}
          maxLength={120}
          disabled={readOnly}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={commit}
        />
        <PositionSelect value={position} disabled={readOnly} onChange={(v) => save({ position: v })} />
        <Badge size="sm">{t(`offers.texts.source.${entry.source}`, { defaultValue: entry.source })}</Badge>
        {!readOnly && entry.source === 'offer' && entry.block_id && (
          <button type="button" className="text-xs underline" onClick={() => {
              releaseTitle();
              releaseBody();
              reset.mutate(textKey);
            }}>
            {t('offers.texts.reset', { defaultValue: 'Reset to company text' })}
          </button>
        )}
        {!readOnly && (
          <button type="button" className="text-xs text-semantic-error underline" onClick={() => onSave({ texts: { [textKey]: null } })}>
            {t('common.remove', { defaultValue: 'Remove' })}
          </button>
        )}
      </div>
      {!readOnly && (
        <PlaceholderChips
          onInsert={(token) => setBody(insertAt(body, area.current?.selectionStart ?? body.length, area.current?.selectionEnd ?? body.length, token).text)}
        />
      )}
      <textarea
        ref={area}
        className={`${inputCls} oe-textarea h-24 py-2`}
        aria-label={title}
        value={body}
        disabled={readOnly}
        onChange={(e) => setBody(e.target.value)}
        onBlur={commit}
      />
      {entry.resolved && <p className="mt-1 text-xs text-content-tertiary">{entry.resolved}</p>}
    </div>
  );
}

/** Old and new wording side by side, taken over one by one. Texts edited on the offer are only named. */
export function TextChanges({ offer }: { offer: Offer }) {
  const { t } = useTranslation();
  const name = useKindName();
  const addToast = useToastStore((s) => s.addToast);
  const changesQ = useTextChanges(offer.id, offer.updated_at);
  const apply = useApplyTextChanges(offer.id);
  const changes = changesQ.data?.changes ?? [];
  const kept = changesQ.data?.kept ?? [];
  if (changes.length === 0) return null;
  const heading = t('offers.texts.changes_title', { defaultValue: 'Company texts changed after this draft took them over' });
  const label = (kind: string, title: string) => (kind.startsWith(PREFIX) ? title : name(kind));
  const wording = (title: string, position: string, body: string) => (
    <>
      {title && <span className="block font-medium">{title}</span>}
      {position && (
        <span className="block text-xs">{t('offers.texts.position', { defaultValue: 'Printed after' })} {name(position)}</span>
      )}
      <span className="whitespace-pre-wrap break-words">{body || '-'}</span>
    </>
  );
  return (
    <section role="status" data-testid="offer-text-changes" className="mb-4 rounded-lg border border-border-light bg-surface-secondary p-3 text-sm">
      <h3 className="mb-2 font-medium">{heading}</h3>
      <ul className="space-y-3">
        {changes.map((c) => (
          <li key={c.kind}>
            <div className="mb-1 flex items-center justify-between gap-2">
              <span className="font-medium">{label(c.kind, c.title)}</span>
              <Button
                size="sm"
                variant="secondary"
                disabled={apply.isPending}
                onClick={() =>
                  apply.mutate({ [c.kind]: c.digest }, { onError: (e) => addToast({ type: 'error', title: heading, message: getErrorMessage(e) }) })
                }
              >
                {t('offers.texts.take_over', { defaultValue: 'Use new text' })}
              </Button>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="rounded-md border border-border-light p-2">
                <span className="mb-1 block text-xs text-content-tertiary">{t('offers.texts.old', { defaultValue: 'In this offer' })}</span>
                {wording(c.old_title, c.old_position, c.old_body)}
              </div>
              <div className="rounded-md border border-border-light p-2">
                <span className="mb-1 block text-xs text-content-tertiary">{t('offers.texts.new', { defaultValue: 'New text' })}</span>
                {wording(c.new_title, c.new_position, c.new_body)}
              </div>
            </div>
          </li>
        ))}
      </ul>
      {kept.length > 0 && (
        <p className="mt-2 text-xs text-content-secondary">
          {t('offers.texts.kept', { names: fmtList(kept.map((k) => label(k.kind, k.title))), defaultValue: 'Edited in this offer and kept: {{names}}' })}
        </p>
      )}
    </section>
  );
}
