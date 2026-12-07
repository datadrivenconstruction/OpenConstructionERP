import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const previewImport = vi.fn();
const commitImport = vi.fn();
const importProgress = vi.fn();
const undoImport = vi.fn();
const exportPreflight = vi.fn();
const runExport = vi.fn();

vi.mock('../lib/io/ioApi', async () => {
  const actual = await vi.importActual<typeof import('../lib/io/ioApi')>('../lib/io/ioApi');
  return {
    ...actual,
    previewImport: (...a: unknown[]) => previewImport(...a),
    commitImport: (...a: unknown[]) => commitImport(...a),
    importProgress: (...a: unknown[]) => importProgress(...a),
    undoImport: (...a: unknown[]) => undoImport(...a),
    exportPreflight: (...a: unknown[]) => exportPreflight(...a),
    runExport: (...a: unknown[]) => runExport(...a),
  };
});

import { ImportWizard } from '../components/io/ImportWizard';
import { ExportDialog } from '../components/io/ExportDialog';
import { IoError } from '../lib/io/ioApi';

const preview = {
  file: { name: 'report.csv', size: 120, sha256: 'x' },
  sheets: [{ name: 'report', rows: 3, hidden: false }],
  sheet: 'report',
  mapping: { sheet: 'report', header_row: 1, columns: { '0': 'condition', '1': 'area' }, decimal_style: 'auto', default_units: {}, skip_totals: true, fill_down: true, negative_as_deduction: false, default_page: 1 },
  mapping_suggested: true,
  columns: [
    { index: 0, header: 'Item', role: 'condition', confidence: 0.9, samples: ['Slab', 'Wall'], unit_hint: null },
    { index: 1, header: 'Area m2', role: 'area', confidence: 0.9, samples: ['12.5', '8'], unit_hint: 'm2' },
  ],
  header_preview: [],
  decimal: [],
  stats: { rows: 2, importable: 2, skipped: 0, error: 0, totals: { area: '20.5' } },
  rows: [
    { row_no: 2, status: 'ok', issues: [], dimension: 'area', type: 'area', value: '12.5', unit: 'm2', source_text: '12.5', source_unit: 'm2', unit_assumed: false, condition: 'Slab', label: '', page: 1, floor: '', room: '', is_deduction: false },
    { row_no: 3, status: 'warning', issues: [{ code: 'unit_assumed', detail: '' }], dimension: 'area', type: 'area', value: '8', unit: 'm2', source_text: '8', source_unit: null, unit_assumed: true, condition: 'Wall', label: '', page: 1, floor: '', room: '', is_deduction: false },
  ],
  rows_truncated: false,
  conditions: [
    { name: 'Slab', rows: 1, dimension: 'area', totals: { area: '12.5' }, group_match: null, boq_suggestions: [{ position_id: 'pos-1', boq_id: 'b', ordinal: '01.1', description: 'Concrete slab', unit: 'm2', score: 0.9 }] },
    { name: 'Wall', rows: 1, dimension: 'area', totals: { area: '8' }, group_match: null, boq_suggestions: [] },
  ],
  existing_groups: [],
  duplicate_of: null,
  over_limit: false,
  digest: 'dg',
};

beforeEach(() => {
  vi.clearAllMocks();
  previewImport.mockResolvedValue(preview);
  commitImport.mockResolvedValue({ batch_id: 'b1', created: 2, skipped: 0, errors: 0, totals: {}, linked: 1 });
  undoImport.mockResolvedValue({ batch_id: 'b1', removed: 2, was_linked: 1 });
});

async function reachReview() {
  const input = screen.getByTestId('takeoff-import-file') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['a;b'], 'report.csv', { type: 'text/csv' })] } });
  await screen.findByText('Area m2');
  fireEvent.click(screen.getByTestId('takeoff-import-next'));
  await screen.findByText('Slab');
  fireEvent.click(screen.getByTestId('takeoff-import-next'));
  await screen.findByTestId('takeoff-import-commit');
}

describe('ImportWizard', () => {
  it('walks file, columns, conditions and review, then commits with the previewed digest', async () => {
    const onChanged = vi.fn();
    render(<ImportWizard open onClose={() => {}} projectId="p1" onChanged={onChanged} />);
    await reachReview();
    fireEvent.click(screen.getByTestId('takeoff-import-commit'));
    await screen.findByTestId('takeoff-import-done');
    const args = commitImport.mock.calls[0]![0];
    expect(args.digest).toBe('dg');
    expect(args.projectId).toBe('p1');
    // the strong BOQ match was prefilled, the unmatched condition stays unlinked
    expect(args.conditions['Slab'].boq_position_id).toBe('pos-1');
    expect(args.conditions['Wall'].boq_position_id).toBeNull();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it('shows how far a large commit got while it runs and sends a job id', async () => {
    importProgress.mockResolvedValue({ done: 500, total: 1000, state: 'running' });
    commitImport.mockImplementation(
      () => new Promise((resolve) => setTimeout(() => resolve({ batch_id: 'b1', created: 2, skipped: 0, errors: 0, totals: {}, linked: 0 }), 1800)),
    );
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    await reachReview();
    fireEvent.click(screen.getByTestId('takeoff-import-commit'));
    expect(await screen.findByText('500 / 1000', undefined, { timeout: 3000 })).toBeInTheDocument();
    const jobId = commitImport.mock.calls[0]![0].jobId as string;
    expect(jobId).toMatch(/^[0-9a-f-]{36}$/);
    expect(importProgress).toHaveBeenCalledWith(jobId);
    await screen.findByTestId('takeoff-import-done', undefined, { timeout: 4000 });
  });

  it('undo removes the batch and reports it', async () => {
    const onChanged = vi.fn();
    render(<ImportWizard open onClose={() => {}} projectId="p1" onChanged={onChanged} />);
    await reachReview();
    fireEvent.click(screen.getByTestId('takeoff-import-commit'));
    fireEvent.click(await screen.findByTestId('takeoff-import-undo'));
    await waitFor(() => expect(undoImport).toHaveBeenCalledWith('p1', 'b1'));
    await waitFor(() => expect(screen.queryByTestId('takeoff-import-undo')).toBeNull());
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it('refuses an unsupported file without calling the server', async () => {
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    fireEvent.change(screen.getByTestId('takeoff-import-file'), { target: { files: [new File(['x'], 'plan.pdf')] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/csv|xlsx/i);
    expect(previewImport).not.toHaveBeenCalled();
  });

  it('shows a server refusal as a readable message and stays on the file step', async () => {
    previewImport.mockRejectedValueOnce(new IoError('import_file:legacy_xls', 422));
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    fireEvent.change(screen.getByTestId('takeoff-import-file'), { target: { files: [new File(['x'], 'old.csv')] } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/\.xls/);
    expect(screen.getByTestId('takeoff-import-dropzone')).toBeInTheDocument();
  });

  it('blocks Continue when no column carries a quantity', async () => {
    previewImport.mockResolvedValue({ ...preview, mapping: { ...preview.mapping, columns: { '0': 'condition' } }, stats: { ...preview.stats, importable: 0 } });
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    fireEvent.change(screen.getByTestId('takeoff-import-file'), { target: { files: [new File(['x'], 'r.csv')] } });
    await screen.findByText('Area m2');
    expect(screen.getByTestId('takeoff-import-next')).toBeDisabled();
  });

  it('uses the singular for one row and one measurement', async () => {
    previewImport.mockResolvedValue({ ...preview, stats: { ...preview.stats, importable: 1, rows: 1 } });
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    await reachReview();
    expect(screen.getByTestId('takeoff-import-commit')).toHaveTextContent('Import 1 row');
    expect(screen.getByTestId('takeoff-import-commit')).not.toHaveTextContent('rows');
  });

  it('joins only non-empty sample values and marks an all-empty column', async () => {
    previewImport.mockResolvedValue({
      ...preview,
      columns: [
        ...preview.columns,
        { index: 2, header: 'Remarks', role: 'ignore', confidence: 0.1, samples: ['verify on site', '', '  '], unit_hint: null },
        { index: 3, header: 'Spare', role: 'ignore', confidence: 0.1, samples: ['', ''], unit_hint: null },
      ],
    });
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    fireEvent.change(screen.getByTestId('takeoff-import-file'), { target: { files: [new File(['x'], 'r.csv')] } });
    expect(await screen.findByText('verify on site')).toBeInTheDocument();
    expect(screen.getByText('(empty)')).toBeInTheDocument();
    expect(screen.getByText('Default sheet for rows without one')).toBeInTheDocument();
  });

  it('a duplicate file needs an explicit tick before commit', async () => {
    previewImport.mockResolvedValue({ ...preview, duplicate_of: { batch_id: 'old', created_at: '', rows: 2 } });
    render(<ImportWizard open onClose={() => {}} projectId="p1" />);
    await reachReview();
    expect(screen.getByTestId('takeoff-import-commit')).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /already imported/i }));
    expect(screen.getByTestId('takeoff-import-commit')).toBeEnabled();
  });
});

const pre = {
  total: 8, drawable: 5, measured_outside: 3, uncalibrated: 1, annotations: 0, deductions: 0,
  groups: [{ name: 'Walls', color: '#f00', rows: 5 }, { name: 'Slabs', color: null, rows: 3 }],
  documents: [{ id: 'd1', name: 'A-101.pdf', rows: 8, pages: [1], pdf: true }],
};

describe('ExportDialog', () => {
  beforeEach(() => { exportPreflight.mockResolvedValue(pre); runExport.mockResolvedValue({ filename: 'x.dxf', bytes: 10, report: {} }); });

  it('shows what the format cannot carry and sends the chosen options', async () => {
    render(<ExportDialog open onClose={() => {}} projectId="p1" />);
    fireEvent.click(await screen.findByTestId('takeoff-export-fmt-dxf'));
    expect(await screen.findByText(/3 rows were measured outside/i)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('takeoff-export-run'));
    await waitFor(() => expect(runExport).toHaveBeenCalled());
    const [fmt, body] = runExport.mock.calls[0]!;
    expect(fmt).toBe('dxf');
    expect(body).toMatchObject({ project_id: 'p1', unit: 'm', document_ids: null, groups: null });
  });

  it('narrowing to one condition sends only that group', async () => {
    render(<ExportDialog open onClose={() => {}} projectId="p1" />);
    await screen.findByText('Walls');
    fireEvent.click(screen.getByRole('checkbox', { name: /slabs/i }));
    await waitFor(() => expect(exportPreflight.mock.calls.at(-1)![0].groups).toEqual(['Walls']));
    fireEvent.click(screen.getByTestId('takeoff-export-run'));
    await waitFor(() => expect(runExport).toHaveBeenCalled());
    expect(runExport.mock.calls[0]![1].groups).toEqual(['Walls']);
  });

  it('an empty project gets an empty state and no download', async () => {
    exportPreflight.mockResolvedValue({ ...pre, total: 0, drawable: 0, groups: [], documents: [] });
    render(<ExportDialog open onClose={() => {}} projectId="p1" />);
    expect(await screen.findByText(/no measurements to export/i)).toBeInTheDocument();
    expect(screen.getByTestId('takeoff-export-run')).toBeDisabled();
  });

  it('says one row and one drawn measurement in the singular', async () => {
    exportPreflight.mockResolvedValue({ ...pre, total: 1, drawable: 0, measured_outside: 1, uncalibrated: 0, groups: [], documents: [] });
    render(<ExportDialog open onClose={() => {}} projectId="p1" />);
    fireEvent.click(await screen.findByTestId('takeoff-export-fmt-dxf'));
    expect(await screen.findByText('1 measurement')).toBeInTheDocument();
    expect(screen.getByText(/1 row was measured outside/)).toBeInTheDocument();
  });

  it('preselects the open drawing', async () => {
    render(<ExportDialog open onClose={() => {}} projectId="p1" currentDocumentId="d1" />);
    await waitFor(() => expect(exportPreflight.mock.calls[0]![0].document_ids).toEqual(['d1']));
  });
});
