// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Searchable picker for one row of a bill: a section, or the line a new
 * position goes after. Shows "ordinal name", nested sections indented; typing
 * narrows the list by either. The first entry ("no section", "end of the
 * section") is the empty choice.
 */
import { useMemo, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { SearchCombobox, type ComboOption } from '@/features/bim/SearchCombobox';
import type { BillRowOption } from './sectionChoice';

export interface BillRowPickerProps {
  options: readonly BillRowOption[];
  value: string;
  onChange: (id: string) => void;
  /** Text of the empty choice. */
  noneLabel: string;
  ariaLabel: string;
  testId: string;
  disabled?: boolean;
  /** Push the content below down instead of floating over it, for a panel that scrolls. */
  inlineList?: boolean;
  inputClassName?: string;
  className?: string;
}

export function BillRowPicker({
  options,
  value,
  onChange,
  noneLabel,
  ariaLabel,
  testId,
  disabled,
  inlineList,
  inputClassName,
  className,
}: BillRowPickerProps) {
  const { t } = useTranslation();
  // null = not searching: the input then shows the current choice.
  const [search, setSearch] = useState<string | null>(null);

  const entries = useMemo<ComboOption[]>(
    () => [
      { value: '', label: noneLabel },
      ...options.map((o) => ({ value: o.id, label: o.label, indent: o.depth })),
    ],
    [options, noneLabel],
  );
  const selected = entries.find((e) => e.value === value) ?? entries[0]!;

  const choose = (id: string) => {
    onChange(id);
    setSearch(null);
  };

  return (
    <div
      className={className}
      // Enter picks a row here; it must not submit the surrounding form.
      onKeyDown={(e: KeyboardEvent) => {
        if (e.key === 'Enter') e.preventDefault();
      }}
    >
      <SearchCombobox
        inputValue={search ?? selected.label}
        onInputChange={setSearch}
        options={entries}
        selectedValue={selected.value}
        onSelect={(o) => choose(o.value)}
        onEnter={() => {
          const q = search?.trim().toLowerCase();
          // The combobox has already taken an option spelled exactly like the text.
          if (!q || entries.some((o) => o.label.trim().toLowerCase() === q)) return;
          const first = options.find((o) => o.label.toLowerCase().includes(q));
          if (first) choose(first.id);
        }}
        onBlur={() => setSearch(null)}
        placeholder={t('boq.row_picker_search', { defaultValue: 'Search by number or name' })}
        ariaLabel={ariaLabel}
        testId={testId}
        disabled={disabled}
        inlineList={inlineList}
        inputClassName={inputClassName}
      />
    </div>
  );
}
