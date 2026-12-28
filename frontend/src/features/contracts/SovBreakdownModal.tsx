// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Map payment lines to BOQ positions. Everything on this screen is a draft
// until Apply, and Apply is only offered for the draft the server just
// checked: any edit after the check asks for a new one.

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Upload, Wand2, X } from 'lucide-react';

import { Button } from '@/shared/ui';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { WideModal } from '@/shared/ui/WideModal';
import { apiGet } from '@/shared/lib/api';
import { fmtPercent, fmtList } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import {
  applyBreakdown,
  breakdownKey,
  getBreakdownWithPositions,
  previewBreakdown,
  readBreakdownFile,
  suggestBreakdown,
  type Breakdown,
  type BreakdownDraft,
  type BreakdownFinding,
  type BreakdownNewLine,
  type BreakdownPayload,
  type BreakdownPosition,
  type BreakdownProblem,
  type BreakdownShare,
  type GroupBy,
  type ShareBasis,
} from './sovBreakdownApi';
import { breakdownErrorText, findingText, problemText } from './sovBreakdownText';

/** Longer lists are narrowed by searching rather than rendered whole. */
const SHOWN = 300;

/**
 * Put positions on a line. The first line of a position takes all of it; on a
 * further line the person states the share, and the earlier line keeps the rest.
 */
export function addShares(rows: BreakdownShare[], line: string, positionIds: string[]): BreakdownShare[] {
  const next = [...rows];
  for (const id of positionIds) {
    const own = next.filter((row) => row.boq_position_id === id);
    if (own.some((row) => row.line === line)) continue;
    const basis: ShareBasis = own.some((row) => row.basis === 'rest') ? 'percent' : 'rest';
    next.push({ line, boq_position_id: id, basis, value: null });
  }
  return next;
}

/** Add a suggested or imported draft; a position it names replaces what the screen had for it. */
export function mergeDraft(rows: BreakdownShare[], draft: BreakdownShare[]): BreakdownShare[] {
  const named = new Set(draft.map((row) => row.boq_position_id));
  return [...rows.filter((row) => !named.has(row.boq_position_id)), ...draft];
}

const TONE: Record<BreakdownFinding['severity'], string> = {
  error: 'text-semantic-error',
  warning: 'text-semantic-warning',
  info: 'text-content-tertiary',
};

export function BreakdownFindings({ findings }: { findings: BreakdownFinding[] }) {
  const { t } = useTranslation();
  if (findings.length === 0) return null;
  return (
    <ul className="space-y-0.5 text-xs" data-testid="breakdown-findings">
      {findings.map((finding, index) => (
        <li key={`${finding.rule_id}-${index}`} className={TONE[finding.severity] ?? TONE.info}>
          {findingText(t, finding)}
        </li>
      ))}
    </ul>
  );
}

export function SovBreakdownModal({
  contractId,
  projectId,
  onClose,
}: {
  contractId: string;
  projectId: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const fileRef = useRef<HTMLInputElement>(null);

  const boqsQ = useQuery({
    queryKey: ['boqs', projectId],
    queryFn: () =>
      apiGet<{ id: string; name: string }[]>(`/v1/boq/boqs/?project_id=${encodeURIComponent(projectId)}`),
  });
  const boqs = boqsQ.data ?? [];
  const [pickedBoq, setPickedBoq] = useState('');
  const boqId = pickedBoq || boqs[0]?.id || '';

  const stateQ = useQuery({
    queryKey: [...breakdownKey(contractId), 'edit', boqId],
    queryFn: () => getBreakdownWithPositions(contractId, boqId),
    enabled: !boqsQ.isLoading,
    // The lines stay on screen while another bill loads.
    placeholderData: (previous) => previous,
    refetchOnWindowFocus: false,
    // Reopening starts from the server, never from the mapping of the last visit.
    gcTime: 0,
  });

  const [rows, setRows] = useState<BreakdownShare[] | null>(null);
  const [newLines, setNewLines] = useState<BreakdownNewLine[]>([]);
  const opened = useRef<string | null>(null);
  const [manual, setManual] = useState<Set<string>>(() => new Set());
  const [newValues, setNewValues] = useState<BreakdownPayload['new_line_values']>('mapped');
  const [positions, setPositions] = useState<Map<string, BreakdownPosition>>(() => new Map());
  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  const [search, setSearch] = useState('');
  const [onlyOpen, setOnlyOpen] = useState(true);
  const [target, setTarget] = useState('');
  const [groupBy, setGroupBy] = useState<GroupBy>('existing');
  const [problems, setProblems] = useState<BreakdownProblem[]>([]);
  const [unmatched, setUnmatched] = useState(0);
  const [preview, setPreview] = useState<Breakdown | null>(null);

  const state = stateQ.data;
  useEffect(() => {
    if (!state) return;
    setPositions((prev) => new Map([...prev, ...(state.positions ?? []).map((p) => [p.id, p] as const)]));
    // A second bill adds positions to pick from; it must not undo the draft.
    if (opened.current !== null) return;
    opened.current = state.mapping_hash;
    setRows(
      state.lines.flatMap((line) =>
        line.sources.map(({ boq_position_id, basis, value }) => ({
          line: line.id,
          boq_position_id,
          basis,
          value,
        })),
      ),
    );
    setManual(new Set(state.lines.filter((line) => line.manual).map((line) => line.id)));
  }, [state]);

  const draft = rows ?? [];
  const edited = <A extends unknown[]>(change: (...args: A) => void) => (...args: A) => {
    setPreview(null);
    change(...args);
  };
  const changeRow = edited((row: BreakdownShare, patch: Partial<BreakdownShare>) =>
    setRows(draft.map((item) => (item === row ? { ...item, ...patch } : item))),
  );
  const removeRow = edited((row: BreakdownShare) => setRows(draft.filter((item) => item !== row)));
  const changeNew = edited((key: string, patch: Partial<BreakdownNewLine>) =>
    setNewLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line))),
  );

  const lines = useMemo(
    () => [
      ...(state?.lines ?? []).map((line) => ({ ...line, key: line.id, fresh: false })),
      ...newLines.map((line) => ({
        ...line,
        key: line.key,
        fresh: true,
        total_value: null,
        billed_on: [] as string[],
        adjusts: '',
      })),
    ],
    [state, newLines],
  );
  const lineName = (key: string) => {
    const line = lines.find((item) => item.key === key);
    return line ? line.code || line.description || '-' : '-';
  };
  const onLines = new Map<string, string[]>();
  const byLine = new Map<string, BreakdownShare[]>();
  for (const row of draft) {
    onLines.set(row.boq_position_id, [...(onLines.get(row.boq_position_id) ?? []), row.line]);
    byLine.set(row.line, [...(byLine.get(row.line) ?? []), row]);
  }
  const known = new Map(
    (state?.lines ?? []).flatMap((line) => line.sources.map((s) => [s.boq_position_id, s.ordinal] as const)),
  );

  const needle = search.trim().toLowerCase();
  const matching = [...positions.values()].filter(
    (p) =>
      (!boqId || p.boq_id === boqId) &&
      (!onlyOpen || !onLines.has(p.id)) &&
      (!needle || `${p.ordinal} ${p.description} ${p.section}`.toLowerCase().includes(needle)),
  );
  const shown = matching.slice(0, SHOWN);
  const picked = matching.filter((p) => ticked.has(p.id)).map((p) => p.id);
  const allTicked = matching.length > 0 && picked.length === matching.length;

  const payload: BreakdownPayload = {
    rows: draft.map((row) => ({
      ...row,
      value: row.basis === 'rest' || !row.value ? null : row.value,
    })),
    new_lines: newLines.map((line) => ({ ...line, value: line.value || null })),
    manual_lines: [...manual],
    new_line_values: newValues,
    boq_ids: [...new Set([...positions.values()].map((p) => p.boq_id))],
    mapping_hash: opened.current ?? '',
  };

  const fail = (err: unknown) => addToast({ type: 'error', title: breakdownErrorText(t, err) });
  const takeDraft = (result: BreakdownDraft) => {
    setPreview(null);
    setRows(mergeDraft(draft, result.rows));
    setNewLines((prev) => [
      ...prev,
      ...result.new_lines.filter((line) => !prev.some((own) => own.key === line.key)),
    ]);
    setProblems(result.problems);
    setUnmatched(result.unmatched);
  };
  const suggestMut = useMutation({
    mutationFn: () => suggestBreakdown(contractId, boqId, groupBy),
    onSuccess: (result) =>
      // What the person already placed on this screen is not a gap to fill.
      takeDraft({ ...result, rows: result.rows.filter((row) => !onLines.has(row.boq_position_id)) }),
    onError: fail,
  });
  const fileMut = useMutation({
    mutationFn: (file: File) => readBreakdownFile(contractId, boqId, file),
    onSuccess: takeDraft,
    onError: fail,
  });
  const checkMut = useMutation({
    mutationFn: () => previewBreakdown(contractId, payload),
    onSuccess: setPreview,
    onError: fail,
  });
  const applyMut = useMutation({
    mutationFn: () => applyBreakdown(contractId, payload, preview?.fingerprint ?? ''),
    onSuccess: () => {
      for (const key of ['lines', 'sov-breakdown', 'dashboard', 'compliance-gate']) {
        qc.invalidateQueries({ queryKey: ['contracts', key, contractId] });
      }
      addToast({
        type: 'success',
        title: t('contracts.breakdown_saved', { defaultValue: 'Payment breakdown saved' }),
      });
      onClose();
    },
    onError: (err) => {
      setPreview(null);
      fail(err);
    },
  });
  const busy = checkMut.isPending || applyMut.isPending || suggestMut.isPending || fileMut.isPending;

  const addNewLine = edited(() => {
    const key = `new:${crypto.randomUUID()}`;
    setNewLines((prev) => [...prev, { key, code: '', description: '' }]);
    setTarget(key);
  });
  const addTicked = edited(() => {
    setRows(addShares(draft, target, picked));
    setManual((prev) => new Set([...prev].filter((key) => key !== target)));
    setTicked(new Set());
  });

  const currency = state?.currency || undefined;
  const billCurrency = state?.bill_currency || undefined;
  const basisLabel: Record<ShareBasis, string> = {
    rest: t('contracts.breakdown_basis_rest', { defaultValue: 'All or the remainder' }),
    percent: t('contracts.breakdown_basis_percent', { defaultValue: 'Percent' }),
    amount: t('contracts.breakdown_basis_amount', { defaultValue: 'Amount' }),
  };
  const removeLabel = t('common.remove', { defaultValue: 'Remove' });
  const codeLabel = t('contracts.code', { defaultValue: 'Code' });
  const descriptionLabel = t('contracts.description', { defaultValue: 'Description' });
  const changed = (preview?.lines ?? []).filter((line) => line.changed);

  return (
    <WideModal
      open
      onClose={onClose}
      size="full"
      busy={applyMut.isPending}
      title={t('contracts.breakdown_title', { defaultValue: 'Payment breakdown' })}
      subtitle={t('contracts.breakdown_steps', {
        defaultValue:
          'Tick BOQ positions and add them to a payment line. Check shows every change before anything is saved. The contract sum, existing line values and issued claims stay as they are.',
      })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={applyMut.isPending}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant={preview?.can_apply ? 'secondary' : 'primary'}
            onClick={() => checkMut.mutate()}
            loading={checkMut.isPending}
            disabled={busy || rows === null || newLines.some((line) => !line.code.trim())}
          >
            {t('contracts.breakdown_check', { defaultValue: 'Check' })}
          </Button>
          <Button
            variant="primary"
            onClick={() => applyMut.mutate()}
            loading={applyMut.isPending}
            disabled={busy || !preview?.can_apply}
          >
            {t('common.apply', { defaultValue: 'Apply' })}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <select
            className="oe-select w-auto"
            value={boqId}
            onChange={(e) => {
              setPickedBoq(e.target.value);
              setTicked(new Set());
            }}
            aria-label={t('contracts.sov_link_boq', { defaultValue: 'BOQ' })}
          >
            {boqs.map((boq) => (
              <option key={boq.id} value={boq.id}>
                {boq.name}
              </option>
            ))}
          </select>
          <select
            className="oe-select w-auto"
            value={groupBy}
            onChange={(e) => setGroupBy(e.target.value as GroupBy)}
            aria-label={t('contracts.breakdown_suggest', { defaultValue: 'Suggest mapping' })}
          >
            <option value="existing">
              {t('contracts.breakdown_by_code', { defaultValue: 'To lines with the same code' })}
            </option>
            <option value="section">
              {t('contracts.breakdown_by_section', { defaultValue: 'One line per main section' })}
            </option>
            <option value="classification">
              {t('contracts.breakdown_by_classification', { defaultValue: 'One line per classification code' })}
            </option>
            <option value="position">
              {t('contracts.breakdown_by_position', { defaultValue: 'One line per position' })}
            </option>
          </select>
          <Button
            size="sm"
            variant="secondary"
            icon={<Wand2 size={14} />}
            onClick={() => suggestMut.mutate()}
            loading={suggestMut.isPending}
            disabled={busy || !boqId || rows === null}
          >
            {t('contracts.breakdown_suggest', { defaultValue: 'Suggest mapping' })}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            icon={<Upload size={14} />}
            onClick={() => fileRef.current?.click()}
            loading={fileMut.isPending}
            disabled={busy || rows === null}
          >
            {t('common.import', { defaultValue: 'Import' })}
          </Button>
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.xlsx"
            className="hidden"
            data-testid="breakdown-file"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) fileMut.mutate(file);
              e.target.value = '';
            }}
          />
          {newLines.length > 0 && (
            <label className="ms-auto flex items-center gap-2 text-xs text-content-secondary">
              {t('contracts.breakdown_new_values', { defaultValue: 'Value of new lines' })}
              <select
                className="oe-select w-auto"
                value={newValues}
                onChange={edited((e: React.ChangeEvent<HTMLSelectElement>) =>
                  setNewValues(e.target.value as BreakdownPayload['new_line_values']),
                )}
              >
                <option value="mapped">
                  {t('contracts.breakdown_values_mapped', { defaultValue: 'Total of their positions' })}
                </option>
                <option value="contract_sum">
                  {t('contracts.breakdown_values_sum', { defaultValue: 'Share of the contract sum' })}
                </option>
              </select>
            </label>
          )}
        </div>

        {(boqsQ.isError || stateQ.isError) && (
          <p className="text-semantic-error" role="alert">
            {breakdownErrorText(t, boqsQ.error ?? stateQ.error)}
          </p>
        )}
        {rows === null && !boqsQ.isError && !stateQ.isError && (
          <p className="text-content-tertiary" role="status">
            {t('common.loading', { defaultValue: 'Loading…' })}
          </p>
        )}
        {boqsQ.isSuccess && boqs.length === 0 && (
          <p className="text-content-secondary" role="status">
            {t('contracts.breakdown_no_boq', {
              defaultValue: 'This project has no BOQ yet. Create or import one to map the payment lines to it.',
            })}
          </p>
        )}
        {(problems.length > 0 || unmatched > 0) && (
          <ul
            className="max-h-32 overflow-y-auto rounded border border-border-light bg-semantic-warning-bg px-3 py-2 text-xs text-semantic-warning"
            role="status"
            data-testid="breakdown-problems"
          >
            {unmatched > 0 && (
              <li>
                {t('contracts.breakdown_unmatched', {
                  n: unmatched,
                  defaultValue: 'Positions left without a matching line: {{n}}',
                })}
              </li>
            )}
            {problems.map((problem, index) => (
              <li key={`${problem.row}-${index}`}>{problemText(t, problem)}</li>
            ))}
          </ul>
        )}

        <div className="grid gap-4 lg:grid-cols-2">
          <section className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="search"
                className="oe-input-sm min-w-0 flex-1"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={t('common.search', { defaultValue: 'Search' })}
                aria-label={t('common.search', { defaultValue: 'Search' })}
              />
              <label className="flex items-center gap-1.5 text-xs text-content-secondary">
                <input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />
                {t('contracts.breakdown_only_open', { defaultValue: 'Only not mapped yet' })}
              </label>
            </div>
            <div className="max-h-[45vh] overflow-auto rounded border border-border-light">
              <table className="oe-table-compact w-full">
                <thead>
                  <tr>
                    <th className="w-6">
                      <input
                        type="checkbox"
                        checked={allTicked}
                        onChange={() => setTicked(allTicked ? new Set() : new Set(matching.map((p) => p.id)))}
                        aria-label={t('common.select_all', { defaultValue: 'Select all' })}
                      />
                    </th>
                    <th>{t('contracts.sov_link_position', { defaultValue: 'BOQ position' })}</th>
                    <th className="text-end">{t('contracts.total', { defaultValue: 'Total' })}</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((p) => (
                    <tr key={p.id}>
                      <td>
                        <input
                          type="checkbox"
                          checked={ticked.has(p.id)}
                          onChange={() =>
                            setTicked((prev) => {
                              const next = new Set(prev);
                              if (!next.delete(p.id)) next.add(p.id);
                              return next;
                            })
                          }
                          aria-label={p.ordinal || p.description}
                        />
                      </td>
                      <td className="max-w-0 w-full">
                        <span className="block truncate" title={p.description}>
                          <span className="font-mono">{p.ordinal}</span> {p.description}
                        </span>
                        {onLines.has(p.id) && (
                          <span className="text-xs text-content-tertiary">
                            → {fmtList((onLines.get(p.id) ?? []).map(lineName))}
                          </span>
                        )}
                      </td>
                      <td className="whitespace-nowrap text-end">
                        <MoneyDisplay amount={p.total} currency={billCurrency} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {matching.length > SHOWN && (
              <p className="text-xs text-content-tertiary">
                {t('contracts.breakdown_more', {
                  shown: SHOWN,
                  total: matching.length,
                  defaultValue: 'Shown: {{shown}} of {{total}}. Search to narrow the list.',
                })}
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <select
                className="oe-select min-w-0 flex-1"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                aria-label={t('contracts.breakdown_target', { defaultValue: 'Payment line' })}
              >
                <option value="">{t('contracts.breakdown_target', { defaultValue: 'Payment line' })}</option>
                {lines
                  .filter((line) => !line.adjusts)
                  .map((line) => (
                    <option key={line.key} value={line.key}>
                      {`${line.code} ${line.description}`.trim() || '-'}
                    </option>
                  ))}
              </select>
              <Button size="sm" onClick={() => addTicked()} disabled={busy || !target || picked.length === 0}>
                {t('contracts.breakdown_add', { n: picked.length, defaultValue: 'Add ticked positions ({{n}})' })}
              </Button>
            </div>
          </section>

          <section className="max-h-[60vh] min-w-0 space-y-2 overflow-y-auto" data-testid="breakdown-lines">
            {lines.map((line) => {
              const own = byLine.get(line.key) ?? [];
              return (
                <div key={line.key} className="rounded border border-border-light p-2">
                  <div className="flex flex-wrap items-center gap-2">
                    {line.fresh ? (
                      <>
                        <input
                          className="oe-input-sm w-24"
                          value={line.code}
                          maxLength={80}
                          placeholder={codeLabel}
                          aria-label={codeLabel}
                          onChange={(e) => changeNew(line.key, { code: e.target.value })}
                        />
                        <input
                          className="oe-input-sm min-w-0 flex-1"
                          value={line.description}
                          placeholder={descriptionLabel}
                          aria-label={descriptionLabel}
                          onChange={(e) => changeNew(line.key, { description: e.target.value })}
                        />
                        <input
                          type="number"
                          step="any"
                          className="oe-input-sm w-32 text-end"
                          value={newLines.find((item) => item.key === line.key)?.value ?? ''}
                          placeholder={t('contracts.breakdown_auto_value', { defaultValue: 'Value: calculated' })}
                          aria-label={t('contracts.line_value', { defaultValue: 'Line value' })}
                          onChange={(e) => changeNew(line.key, { value: e.target.value })}
                        />
                        <button
                          type="button"
                          title={removeLabel}
                          aria-label={`${removeLabel} ${line.code}`}
                          onClick={edited(() => {
                            setNewLines((prev) => prev.filter((item) => item.key !== line.key));
                            setRows(draft.filter((row) => row.line !== line.key));
                            setTarget((prev) => (prev === line.key ? '' : prev));
                          })}
                        >
                          <X size={14} aria-hidden />
                        </button>
                      </>
                    ) : (
                      <>
                        <span className="min-w-0 flex-1 truncate" title={line.description}>
                          <span className="font-mono">{line.code}</span> {line.description}
                        </span>
                        <MoneyDisplay amount={line.total_value ?? '0'} currency={currency} />
                      </>
                    )}
                  </div>
                  {line.adjusts ? (
                    <p className="text-xs text-content-tertiary">
                      {t('contracts.populate_adjusts_line', {
                        code: line.adjusts,
                        defaultValue: 'Change order line, billed at the percent of {{code}}',
                      })}
                    </p>
                  ) : own.length === 0 ? (
                    <label className="mt-1 flex items-center gap-1.5 text-xs text-content-secondary">
                      <input
                        type="checkbox"
                        checked={manual.has(line.key)}
                        onChange={edited(() =>
                          setManual((prev) => {
                            const next = new Set(prev);
                            if (!next.delete(line.key)) next.add(line.key);
                            return next;
                          }),
                        )}
                      />
                      {t('contracts.breakdown_manual', {
                        defaultValue: 'Not measured from the BOQ (mobilisation, insurance, bonds)',
                      })}
                    </label>
                  ) : (
                    <ul className="mt-1 space-y-1">
                      {own.map((row) => {
                        const position = positions.get(row.boq_position_id);
                        const name = position?.ordinal || known.get(row.boq_position_id) || position?.description || '-';
                        return (
                          <li key={row.boq_position_id} className="flex items-center gap-2 text-xs">
                            <span className="min-w-0 flex-1 truncate" title={position?.description}>
                              <span className="font-mono">{name}</span> {position?.description}
                            </span>
                            <select
                              className="oe-select w-auto text-xs"
                              value={row.basis}
                              aria-label={`${name}: ${basisLabel[row.basis]}`}
                              onChange={(e) =>
                                changeRow(row, { basis: e.target.value as ShareBasis, value: null })
                              }
                            >
                              {(['rest', 'percent', 'amount'] as const).map((basis) => (
                                <option key={basis} value={basis}>
                                  {basisLabel[basis]}
                                </option>
                              ))}
                            </select>
                            {row.basis !== 'rest' && (
                              <input
                                type="number"
                                step="any"
                                className="oe-input-sm w-24 text-end"
                                value={row.value ?? ''}
                                aria-label={`${name}: ${basisLabel[row.basis]}`}
                                onChange={(e) => changeRow(row, { value: e.target.value })}
                              />
                            )}
                            <button
                              type="button"
                              title={removeLabel}
                              aria-label={`${removeLabel} ${name}`}
                              onClick={() => removeRow(row)}
                            >
                              <X size={14} aria-hidden />
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              );
            })}
            {state?.can_add_lines && (
              <Button size="sm" variant="ghost" icon={<Plus size={14} />} onClick={() => addNewLine()}>
                {t('contracts.add_line', { defaultValue: 'Add line' })}
              </Button>
            )}
          </section>
        </div>

        {preview && (
          <section className="space-y-2 rounded border border-border-light p-3" data-testid="breakdown-preview">
            <p>
              {t('contracts.sov', { defaultValue: 'Schedule of Values' })}:{' '}
              <MoneyDisplay amount={preview.scheduled_total} currency={currency} /> ·{' '}
              {t('contracts.sov_reconcile_contract_sum', { defaultValue: 'Contract sum to date' })}:{' '}
              <MoneyDisplay amount={preview.contract_sum} currency={currency} />
            </p>
            <BreakdownFindings findings={preview.findings} />
            <p className="font-medium">
              {t('contracts.breakdown_changes', {
                n: preview.changed_lines,
                defaultValue: 'Payment lines that change: {{n}}',
              })}
            </p>
            {changed.length > 0 && (
              <div className="max-h-60 overflow-auto">
                <table className="oe-table-compact w-full">
                  <thead>
                    <tr>
                      <th>{codeLabel}</th>
                      <th>{t('contracts.sov_link_position', { defaultValue: 'BOQ position' })}</th>
                      <th className="text-end">
                        {t('contracts.breakdown_mapped', { defaultValue: 'BOQ value' })}
                      </th>
                      <th className="text-end">{t('contracts.line_value', { defaultValue: 'Line value' })}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {changed.map((line) => (
                      <tr key={line.id}>
                        <td className="font-mono">{line.code}</td>
                        <td>
                          {fmtList(line.sources.map((s) => `${s.ordinal} (${fmtPercent(Number(s.percent), 2)})`)) ||
                            '-'}
                        </td>
                        <td className="text-end">
                          <MoneyDisplay amount={line.mapped_amount} currency={billCurrency} />
                        </td>
                        <td className="text-end">
                          {line.total_value === null ? (
                            '-'
                          ) : (
                            <MoneyDisplay amount={line.total_value} currency={currency} />
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}
      </div>
    </WideModal>
  );
}
