// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pre-bid estimate: revisions, the lines of the latest one, its approval and the hand-over to a project. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Button } from '@/shared/ui/Button';
import { formatCurrency } from '@/shared/lib/money';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { projectsApi } from '@/features/projects/api';
import { solicitationsApi, type Solicitation } from './api';
import { ESTIMATE_STATUS, LINE_KIND, decimalOrNull, label, notAnAmount } from './labels';

const EMPTY = { kind: 'allowance', description: '', unit: '', quantity: '', unit_cost: '', amount: '' };

export function EstimateTab({ row }: { row: Solicitation }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const est = useQuery({ queryKey: ['solicitations', 'estimates', row.id], queryFn: () => solicitationsApi.estimates(row.id) });
  const items = est.data?.items ?? [];
  const last = items[items.length - 1];
  const view = useQuery({
    queryKey: ['solicitations', 'estimate', last?.id],
    queryFn: () => solicitationsApi.estimate(last!.id),
    enabled: !!last,
  });
  const done = () => qc.invalidateQueries({ queryKey: ['solicitations'] });
  const create = useMutation({ mutationFn: () => solicitationsApi.newEstimate(row.id), onSuccess: done });
  const [line, setLine] = useState(EMPTY);
  const addLine = useMutation({
    mutationFn: () =>
      solicitationsApi.addLine(last!.id, {
        kind: line.kind,
        description: line.description,
        unit: line.unit,
        quantity: decimalOrNull(line.quantity),
        unit_cost: decimalOrNull(line.unit_cost),
        amount: decimalOrNull(line.amount),
      }),
    onSuccess: () => {
      setLine(EMPTY);
      void done();
    },
  });
  const approve = useMutation({ mutationFn: () => solicitationsApi.approveEstimate(last!.id), onSuccess: done });
  // solicitations.delete and solicitations.estimate.approve are manager permissions.
  const manage = useRoleGate('manager');
  const edit = useRoleGate('editor'); // solicitations.update
  const deleteLine = useMutation({ mutationFn: (id: string) => solicitationsApi.deleteLine(id), onSuccess: done });
  const draft = last?.status === 'draft';
  const bonds = useQuery({
    queryKey: ['solicitations', 'bonds', row.id],
    queryFn: () => solicitationsApi.bonds(row.id),
    enabled: draft,
  });
  const addPremium = useMutation({ mutationFn: (bondId: string) => solicitationsApi.addBondPremium(last!.id, bondId), onSuccess: done });
  const priced = new Set((view.data?.lines ?? []).map((l) => l.source_bond_id));
  // Offered, never added by itself, and gone once the premium is a line.
  const quoted =
    draft && view.data
      ? (bonds.data?.items ?? []).filter((b) => b.premium != null && b.currency === last.currency && !priced.has(b.id))
      : [];
  const badNumber = [line.quantity, line.unit_cost, line.amount].some(notAnAmount);
  const unpriced = last?.totals.unpriced_lines ?? 0;
  const field = (name: 'description' | 'unit' | 'quantity' | 'unit_cost' | 'amount', text: string, numeric: boolean, width = '') => (
    <label className="text-sm">
      {text}
      <input
        className={`oe-input block ${width}`}
        type="text"
        inputMode={numeric ? 'decimal' : undefined}
        aria-invalid={numeric && notAnAmount(line[name]) ? true : undefined}
        value={line[name]}
        onChange={(e) => setLine({ ...line, [name]: e.target.value })}
      />
    </label>
  );
  return (
    <div className="space-y-3" data-testid="estimate-tab">
      <Button disabledReason={edit.reason} disabled={!row.estimating_approved_at} loading={create.isPending} onClick={() => create.mutate()}>
        {t('solicitations.new_revision', { defaultValue: 'New revision' })}
      </Button>
      <ul className="text-sm">
        {items.map((e) => (
          <li key={e.id}>
            {t('solicitations.revision', { defaultValue: 'Revision' })} {e.revision_no} ({label(t, ESTIMATE_STATUS, e.status)}) -{' '}
            {t('solicitations.total', { defaultValue: 'Total' })}: {formatCurrency(e.totals.total ?? '0', e.currency)}
          </li>
        ))}
      </ul>
      {last && (
        <table className="w-full text-sm" data-testid="estimate-lines">
          <tbody>
            {(view.data?.lines ?? []).map((l) => (
              <tr key={l.id}>
                <td>{l.line_no}</td>
                <td>{label(t, LINE_KIND, l.kind)}</td>
                <td>{l.description}</td>
                <td>
                  {l.quantity} {l.unit}
                </td>
                <td>{l.unit_cost === null ? '' : formatCurrency(l.unit_cost, last.currency)}</td>
                <td>
                  {l.computed_amount === null
                    ? t('solicitations.unknown', { defaultValue: 'Unknown' })
                    : formatCurrency(l.computed_amount, last.currency)}
                </td>
                {last.status === 'draft' && (
                  <td>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabledReason={manage.reason}
                      loading={deleteLine.isPending && deleteLine.variables === l.id}
                      disabled={deleteLine.isPending}
                      onClick={() => deleteLine.mutate(l.id)}
                    >
                      {t('common.delete', { defaultValue: 'Delete' })}
                    </Button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {unpriced > 0 && (
        <p className="text-sm" data-testid="estimate-unpriced">
          {t('solicitations.unpriced', { defaultValue: 'Unpriced lines' })}: {unpriced}
        </p>
      )}
      {quoted.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid="bond-premiums">
          {quoted.map((b) => (
            <Button
              key={b.id}
              variant="secondary"
              size="sm"
              disabledReason={edit.reason}
              disabled={addPremium.isPending}
              loading={addPremium.isPending && addPremium.variables === b.id}
              onClick={() => addPremium.mutate(b.id)}
            >
              {t('solicitations.add_bond_premium', {
                reference: b.reference,
                amount: formatCurrency(b.premium ?? null, b.currency),
                defaultValue: 'Add bond premium: {{reference}}, {{amount}}',
              })}
            </Button>
          ))}
        </div>
      )}
      {last && last.status === 'draft' && (
        <div className="flex flex-wrap items-end gap-2" data-testid="line-form">
          <label className="text-sm">
            {t('common.type', { defaultValue: 'Type' })}
            <select className="oe-input block" value={line.kind} onChange={(e) => setLine({ ...line, kind: e.target.value })}>
              {Object.keys(LINE_KIND).filter((k) => k !== 'bond_premium').map((k) => (
                <option key={k} value={k}>
                  {label(t, LINE_KIND, k)}
                </option>
              ))}
            </select>
          </label>
          {field('description', t('common.description', { defaultValue: 'Description' }), false)}
          {field('unit', t('common.unit', { defaultValue: 'Unit' }), false, 'w-20')}
          {field('quantity', t('common.quantity', { defaultValue: 'Quantity' }), true, 'w-28')}
          {field('unit_cost', t('assemblies.unit_cost', { defaultValue: 'Unit cost' }), true, 'w-32')}
          {field('amount', t('solicitations.amount', { defaultValue: 'Amount' }), true, 'w-32')}
          <Button
            disabledReason={edit.reason}
            disabled={badNumber || (!line.description.trim() && !line.amount.trim())}
            loading={addLine.isPending}
            onClick={() => addLine.mutate()}
          >
            {t('solicitations.add_line', { defaultValue: 'Add line' })}
          </Button>
          <Button
            variant="secondary"
            disabledReason={manage.reason}
            disabled={addLine.isPending}
            loading={approve.isPending}
            onClick={() => approve.mutate()}
          >
            {t('finance.approve', { defaultValue: 'Approve' })}
          </Button>
        </div>
      )}
      {last && last.status === 'approved' && !last.promoted_boq_id && (
        <CarryToProject key={last.id} estimateId={last.id} unpriced={unpriced} onDone={done} />
      )}
      {last?.promoted_boq_id && (
        <Link className="text-sm underline" to={`/boq/${last.promoted_boq_id}`}>
          {t('solicitations.open_boq', { defaultValue: 'Open the bill of quantities' })}
        </Link>
      )}
    </div>
  );
}

function CarryToProject({ estimateId, unpriced, onDone }: { estimateId: string; unpriced: number; onDone: () => void }) {
  const { t } = useTranslation();
  const edit = useRoleGate('editor'); // solicitations.update
  const qc = useQueryClient();
  const [projectId, setProjectId] = useState('');
  const [atZero, setAtZero] = useState(false);
  const projects = useQuery({ queryKey: ['solicitations', 'projects'], queryFn: projectsApi.list });
  const promote = useMutation({
    mutationFn: () =>
      unpriced > 0
        ? solicitationsApi.promoteEstimate(estimateId, projectId, atZero)
        : solicitationsApi.promoteEstimate(estimateId, projectId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['boqs', projectId] });
      onDone();
    },
  });
  return (
    <div className="flex flex-wrap items-end gap-2" data-testid="carry-to-project">
      <label className="text-sm">
        {t('common.project', { defaultValue: 'Project' })}
        <select className="oe-input block" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
          <option value="">-</option>
          {(projects.data ?? []).map((p) => (
            <option key={p.id} value={p.id}>
              {p.currency ? `${p.name} (${p.currency})` : p.name}
            </option>
          ))}
        </select>
      </label>
      {unpriced > 0 && (
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={atZero} onChange={(e) => setAtZero(e.target.checked)} />
          {t('solicitations.unpriced_confirm', { defaultValue: 'Carry the lines without a price at zero' })} ({unpriced})
        </label>
      )}
      <Button disabledReason={edit.reason} disabled={!projectId || (unpriced > 0 && !atZero)} loading={promote.isPending} onClick={() => promote.mutate()}>
        {t('solicitations.carry', { defaultValue: 'Carry into project' })}
      </Button>
    </div>
  );
}
