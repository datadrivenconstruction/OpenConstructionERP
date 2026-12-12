// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { DrawingFilmstrip } from '../components/DrawingFilmstrip';
import { roleHasPermission } from '@/shared/lib/permissionGates';

const drawings = [{ id: 'd1', name: 'Plan A', discipline: 'architectural', entity_count: 3 }];

function setup(props: { onDeleteDrawing?: (id: string) => void; uploadDisabledReason?: string }) {
  return render(
    <DrawingFilmstrip
      drawings={drawings}
      isLoading={false}
      activeDrawingId="d1"
      entities={[]}
      onSelectDrawing={vi.fn()}
      onUpload={vi.fn()}
      {...props}
    />,
  );
}

describe('DrawingFilmstrip permissions', () => {
  it('hides delete and disables upload with a reason for a read-only user', () => {
    setup({ uploadDisabledReason: 'Only an editor can do this.' });
    expect(screen.queryByLabelText('Delete drawing')).toBeNull();
    const upload = screen.getByTestId('dwg-filmstrip-upload') as HTMLButtonElement;
    expect(upload.disabled).toBe(true);
    expect(upload.title).toBe('Only an editor can do this.');
  });

  it('keeps delete and upload live when allowed', () => {
    setup({ onDeleteDrawing: vi.fn() });
    expect(screen.getByLabelText('Delete drawing')).toBeTruthy();
    expect((screen.getByTestId('dwg-filmstrip-upload') as HTMLButtonElement).disabled).toBe(false);
  });

  it('delete needs manager, create needs editor', () => {
    expect(roleHasPermission('editor', 'dwg_takeoff.delete')).toBe(false);
    expect(roleHasPermission('manager', 'dwg_takeoff.delete')).toBe(true);
    expect(roleHasPermission('viewer', 'dwg_takeoff.create')).toBe(false);
  });
});
