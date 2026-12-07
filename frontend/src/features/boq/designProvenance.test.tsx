// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { designModelLink, isFromDesign } from './designProvenance';
import { BOQFilterBar } from './BOQFilterBar';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string; count?: number }) =>
      (o?.defaultValue ?? _k).replace('{{count}}', String(o?.count ?? '')),
  }),
}));

const designLine = {
  cad_model_id: 'm-1',
  metadata: { provenance: { source: 'design', element_ids: ['w1', 'w2'] } },
};

describe('design provenance', () => {
  it('tells design lines apart by metadata.provenance.source', () => {
    expect(isFromDesign(designLine)).toBe(true);
    expect(isFromDesign({ metadata: { provenance: { source: 'bim' } } })).toBe(false);
    expect(isFromDesign({ metadata: null })).toBe(false);
  });

  it('links a design line to its model and element keys', () => {
    expect(designModelLink(designLine)).toEqual({ modelId: 'm-1', elementIds: ['w1', 'w2'] });
    expect(
      designModelLink({ metadata: { provenance: { source: 'design', bim_model_id: 'm-2', element_ids: ['a'] } } }),
    ).toEqual({ modelId: 'm-2', elementIds: ['a'] });
    expect(designModelLink({ metadata: { provenance: { source: 'design', element_ids: [] } } })).toBeNull();
  });

  it('shows the From Design chip only when design lines exist and toggles it', () => {
    const onFilter = vi.fn();
    const props = { search: '', onSearch: () => {}, filter: 'all' as const, onFilter, shown: 3, total: 3, active: false, onClear: () => {} };
    const { rerender } = render(<BOQFilterBar {...props} />);
    expect(screen.queryByText(/From Design/)).toBeNull();
    rerender(<BOQFilterBar {...props} designCount={2} />);
    fireEvent.click(screen.getByText('From Design (2)'));
    expect(onFilter).toHaveBeenCalledWith('design');
  });
});
