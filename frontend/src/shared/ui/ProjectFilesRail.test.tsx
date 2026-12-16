import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ProjectFilesRail, projectFileFormat, projectFileGroup, type ProjectFileItem } from './ProjectFilesRail';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string } | string) => (typeof o === 'string' ? o : (o?.defaultValue ?? _k)),
  }),
}));

const files: ProjectFileItem[] = [
  { id: 'a', name: 'A-101 Ground floor.pdf', format: 'pdf', facts: ['3 p'], status: 'ready' },
  { id: 'b', name: 'A-102 Roof.pdf', format: 'pdf', facts: [], status: 'processing', statusLabel: 'Processing' },
  { id: 'dwg:c', name: 'Floor plans', format: 'dwg', facts: [], status: 'ready', opensIn: 'Opens in DWG takeoff' },
  { id: 'bim:d', name: 'Architecture', format: 'ifc', facts: [], status: 'ready', opensIn: 'Opens in the BIM viewer' },
];

describe('ProjectFilesRail', () => {
  beforeEach(() => localStorage.clear());

  it('maps file names and formats to the three filter groups', () => {
    expect(projectFileFormat('plan.PDF')).toBe('pdf');
    expect(projectFileFormat('site.dxf')).toBe('dxf');
    expect(projectFileFormat('RVT')).toBe('rvt');
    expect(projectFileGroup('dxf')).toBe('cad');
    expect(projectFileGroup('rvt')).toBe('model');
  });

  it('marks the open file and lists other modules under their own heading', () => {
    render(<ProjectFilesRail files={files} activeId="a" onOpen={() => {}} storageKey="k" />);
    const active = screen.getByRole('button', { name: /A-101 Ground floor/ });
    expect(active).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('In other modules')).toBeInTheDocument();
  });

  it('filters by type and opens a file on click', () => {
    const onOpen = vi.fn();
    render(<ProjectFilesRail files={files} activeId={null} onOpen={onOpen} storageKey="k" />);
    fireEvent.click(screen.getByRole('button', { name: /Models/ }));
    expect(screen.queryByText('A-102 Roof.pdf')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Architecture/ }));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: 'bim:d' }));
  });

  it('shows an empty state with upload, and remembers being collapsed', () => {
    const onUpload = vi.fn();
    const { unmount } = render(
      <ProjectFilesRail files={[]} activeId={null} onOpen={() => {}} onUpload={onUpload} storageKey="k" />,
    );
    expect(screen.getByText('No drawings yet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Upload/ }));
    expect(onUpload).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Hide project files' }));
    unmount();
    render(<ProjectFilesRail files={files} activeId={null} onOpen={() => {}} storageKey="k" />);
    expect(screen.getByRole('button', { name: 'Show project files' })).toBeInTheDocument();
  });
});
