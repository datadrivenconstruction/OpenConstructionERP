// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Split action of the contract drawer: carve a draft subcontract out of a
// client contract by picking schedule-of-values lines. The server enforces the
// rules (client contract, still open, unused code, lines on the contract); the
// button only hides itself where the server would refuse for certain.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation } from '@tanstack/react-query';
import { Split } from 'lucide-react';
import { Button } from '@/shared/ui';
import { WideModal, WideModalField } from '@/shared/ui/WideModal';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { splitContract, type ContractItem, type ContractLine } from './api';

const OPEN_STATUSES = ['draft', 'active', 'suspended'];

interface Props {
  contract: Pick<ContractItem, 'id' | 'code' | 'title' | 'counterparty_type' | 'status'>;
  lines: ContractLine[];
  onDone?: (created: ContractItem) => void;
}

export function ContractSplitButton({ contract, lines, onDone }: Props) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState(`${contract.code}-SUB`);
  const [title, setTitle] = useState('');
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const mut = useMutation({
    mutationFn: () =>
      splitContract(contract.id, {
        new_code: code.trim(),
        new_title: title.trim() || null,
        line_ids: [...picked],
      }),
    onSuccess: (created) => {
      setOpen(false);
      setPicked(new Set());
      addToast({
        type: 'success',
        title: t('contracts.split_ok', { defaultValue: 'Subcontract created (draft)' }),
      });
      onDone?.(created);
    },
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  if (contract.counterparty_type !== 'client' || !OPEN_STATUSES.includes(contract.status)) {
    return null;
  }

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const ready = code.trim().length > 0 && picked.size > 0;

  return (
    <>
      <Button
        variant="ghost"
        icon={<Split size={14} />}
        onClick={() => setOpen(true)}
        data-testid="contract-split-open"
      >
        {t('contracts.split', { defaultValue: 'Split subcontract' })}
      </Button>
      <WideModal
        open={open}
        onClose={() => setOpen(false)}
        title={t('contracts.split_title', { defaultValue: 'Split subcontract from this contract' })}
        size="md"
        busy={mut.isPending}
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
            <Button
              onClick={() => mut.mutate()}
              disabled={!ready}
              loading={mut.isPending}
              data-testid="contract-split-submit"
            >
              {t('contracts.split_create', { defaultValue: 'Create draft subcontract' })}
            </Button>
          </>
        }
      >
        <WideModalField label={t('contracts.split_code', { defaultValue: 'Subcontract code' })} required>
          <input
            className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5 text-sm"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            data-testid="contract-split-code"
          />
        </WideModalField>
        <WideModalField label={t('contracts.split_name', { defaultValue: 'Title (optional)' })}>
          <input
            className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5 text-sm"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </WideModalField>
        <WideModalField
          label={t('contracts.split_lines', { defaultValue: 'Schedule-of-values lines to carve out' })}
          hint={t('contracts.split_hint', {
            defaultValue: 'The client contract is not changed. The subcontract is a draft until signed.',
          })}
        >
          <ul className="max-h-64 overflow-auto divide-y divide-border-light rounded-md border border-border-light">
            {lines.map((ln) => (
              <li key={ln.id}>
                <label className="flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm">
                  <input
                    type="checkbox"
                    checked={picked.has(ln.id)}
                    onChange={() => toggle(ln.id)}
                    data-testid={`contract-split-line-${ln.id}`}
                  />
                  <span className="font-mono text-xs text-content-tertiary">{ln.code}</span>
                  <span className="truncate">{ln.description}</span>
                </label>
              </li>
            ))}
          </ul>
        </WideModalField>
      </WideModal>
    </>
  );
}
