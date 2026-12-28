// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** One labelled input of the solicitation forms; `amount` accepts a number the way the locale writes it. */

import { notAnAmount } from './labels';

export function Field({ text, value, type = 'text', onChange }: { text: string; value: string; type?: string; onChange: (v: string) => void }) {
  return (
    <label className="text-sm">
      {text}
      <input
        className="oe-input block w-40"
        type={type === 'amount' ? 'text' : type}
        inputMode={type === 'amount' ? 'decimal' : undefined}
        aria-invalid={(type === 'amount' && notAnAmount(value)) || undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
