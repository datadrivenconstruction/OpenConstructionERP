// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { PERMISSION_MIN_ROLE, roleHasPermission, type GatedPermission } from './permissionGates';

describe('roleHasPermission', () => {
  it('refuses the viewer every gated permission, since each needs more than a viewer', () => {
    for (const permission of Object.keys(PERMISSION_MIN_ROLE) as GatedPermission[]) {
      expect(roleHasPermission('viewer', permission)).toBe(false);
    }
  });

  it('treats an absent role and an unknown role as a refusal', () => {
    expect(roleHasPermission(null, 'ai.estimate')).toBe(false);
    expect(roleHasPermission(undefined, 'ai.estimate')).toBe(false);
    expect(roleHasPermission('stranger', 'ai.estimate')).toBe(false);
  });

  it('keeps the user directory at manager, so an editor does not fire the call', () => {
    expect(roleHasPermission('editor', 'users.list')).toBe(false);
    expect(roleHasPermission('manager', 'users.list')).toBe(true);
    expect(roleHasPermission('admin', 'users.list')).toBe(true);
  });

  it('resolves aliases the way the backend does', () => {
    // estimator is an editor alias, readonly a viewer alias, owner an admin alias.
    expect(roleHasPermission('estimator', 'estimate_basis.generate')).toBe(true);
    expect(roleHasPermission('readonly', 'estimate_basis.generate')).toBe(false);
    expect(roleHasPermission('owner', 'payroll.read')).toBe(true);
  });

  it('lets an editor change a payment plan and raise its claim, and keeps deleting at manager', () => {
    // Mirrors contracts/permissions.py: create, update and submit_claim are
    // EDITOR, delete is MANAGER.
    for (const permission of ['contracts.create', 'contracts.update', 'contracts.submit_claim'] as const) {
      expect(roleHasPermission('viewer', permission)).toBe(false);
      expect(roleHasPermission('editor', permission)).toBe(true);
    }
    expect(roleHasPermission('editor', 'contracts.delete')).toBe(false);
    expect(roleHasPermission('manager', 'contracts.delete')).toBe(true);
  });

  it('lets an editor work in design management and keeps setup and approvals at manager', () => {
    // Mirrors design_management/permissions.py: edit is EDITOR, manage is MANAGER.
    expect(roleHasPermission('editor', 'design.edit')).toBe(true);
    expect(roleHasPermission('editor', 'design.manage')).toBe(false);
    expect(roleHasPermission('manager', 'design.manage')).toBe(true);
  });

  it('lets an editor write in the coordination hub, as coordination_hub/permissions.py does', () => {
    expect(roleHasPermission('viewer', 'coordination.write')).toBe(false);
    expect(roleHasPermission('editor', 'coordination.write')).toBe(true);
  });

  it('mirrors drawing_compare and plan_room permissions: editor writes, manager deletes', () => {
    for (const permission of ['drawing_compare.create', 'drawing_compare.update', 'plan_room.write'] as const) {
      expect(roleHasPermission('viewer', permission)).toBe(false);
      expect(roleHasPermission('editor', permission)).toBe(true);
    }
    expect(roleHasPermission('editor', 'drawing_compare.delete')).toBe(false);
    expect(roleHasPermission('manager', 'drawing_compare.delete')).toBe(true);
  });

  it('mirrors the manager-only write actions of property_dev bulk, commissioning, site sensors and subcontractor verification', () => {
    for (const permission of [
      'property_dev.bulk.plot_status_change',
      'property_dev.bulk.reservation_extend',
      'property_dev.bulk.document_regenerate',
      'property_dev.bulk.lead_import',
      'commissioning.commission',
      'site_sensors.manage',
      'subcontractors.approve_prequalification',
    ] as const) {
      expect(roleHasPermission('editor', permission)).toBe(false);
      expect(roleHasPermission('manager', permission)).toBe(true);
      expect(roleHasPermission('owner', permission)).toBe(true);
    }
    expect(roleHasPermission('estimator', 'procurement.update')).toBe(true);
    expect(roleHasPermission('viewer', 'procurement.update')).toBe(false);
  });

  it('never lets a field role through, those rank below the viewer', () => {
    expect(roleHasPermission('site_foreman', 'takeoff.update')).toBe(false);
    expect(roleHasPermission('field_worker', 'takeoff.update')).toBe(false);
  });
});
