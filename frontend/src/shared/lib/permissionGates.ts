// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Named permission gates for the calls a low-privilege role is refused.
 *
 * The backend stays the only authority: every route still checks its own
 * permission, and nothing here grants anything. What this decides is whether
 * the UI FIRES a call at all. A viewer who opens a page that quietly asks for
 * the user directory or the payroll rollup gets a 403 they did nothing to
 * cause, the widget renders an error, and the client-error report files it as
 * a defect. Asking first, and not firing a request the role cannot pass, keeps
 * the page usable and the report honest.
 *
 * Each entry names the backend permission it mirrors and the lowest role that
 * registry grants it to. The name matters: a bare "manager or above" check at
 * a call site says nothing about WHICH permission it follows, so nothing could
 * notice when that permission moves. `scripts/check_role_mirrors_match_the_backend.py`
 * compares every row here against `permission_registry` and fails on drift in
 * either direction.
 *
 * Add a row for a new gate rather than comparing ranks inline.
 */

import { useAuthStore } from '@/stores/useAuthStore';
import { ROLE_RANK, normalizeRole } from './roles';

type RankedRole = keyof typeof ROLE_RANK;

export const PERMISSION_MIN_ROLE = {
  'users.list': 'manager',
  'payroll.read': 'manager',
  'certified_payroll.read': 'manager',
  'ai.estimate': 'editor',
  'audit.view': 'manager',
  'estimate_basis.generate': 'editor',
  'estimate_basis.write': 'editor',
  'takeoff.update': 'editor',
  'dwg_takeoff.create': 'editor',
  'dwg_takeoff.delete': 'manager',
  'schedule.create': 'editor',
  'schedule.update': 'editor',
  'schedule.delete': 'editor',
  'schedule.purge': 'admin',
  'punchlist.update': 'editor',
  'qms.itp.write': 'editor',
  'qms.inspection.write': 'editor',
  'qms.ncr.write': 'editor',
  'qms.punch.write': 'editor',
  'qms.audit.write': 'manager',
  'resources.create': 'editor',
  'assemblies.update': 'editor',
  'price_index.manage': 'editor',
  'reporting.distribute': 'manager',
  'contracts.create': 'editor',
  'contracts.update': 'editor',
  'contracts.delete': 'manager',
  'contracts.submit_claim': 'editor',
  'documents.update': 'editor',
  'boq.delete': 'editor',
  'boq.import': 'editor',
  'photos.edit': 'editor',
  'bim.create': 'editor',
  'bim.update': 'editor',
  'bim.delete': 'manager',
  'issue_anchors.write': 'editor',
  'hse_frame.edit': 'editor',
  'hse_frame.manage': 'manager',
  'hse_frame.approve': 'manager',
  'design.edit': 'editor',
  'design.manage': 'manager',
  'risk.update': 'editor',
  'rfi.types.manage': 'manager',
  'costmodel.write': 'editor',
  'costmodel.manage': 'manager',
  'payment_release.write': 'editor',
  'payment_release.release': 'manager',
  'closeout.verify': 'manager',
  'condition.create': 'editor',
  'condition.approve': 'manager',
  'framework.create': 'editor',
  'framework.edit_rates': 'editor',
  'framework.issue_order': 'editor',
  'framework.accept_order': 'manager',
  'framework.override_cap': 'manager',
  'central_purchasing.manage': 'manager',
  'central_purchasing.award': 'manager',
  'survey.write': 'editor',
  'survey.confirm': 'manager',
  'rfq.create': 'editor',
  'rfq.update': 'editor',
  'tendering.create': 'editor',
  'tendering.update': 'editor',
  'resource_summary.snapshot': 'manager',
  'costs.update': 'editor',
  'coordination.write': 'editor',
  'drawing_compare.create': 'editor',
  'drawing_compare.update': 'editor',
  'drawing_compare.delete': 'manager',
  'plan_room.write': 'editor',
  'procurement.update': 'editor',
  'property_dev.bulk.plot_status_change': 'manager',
  'property_dev.bulk.reservation_extend': 'manager',
  'property_dev.bulk.document_regenerate': 'manager',
  'property_dev.bulk.lead_import': 'manager',
  'commissioning.commission': 'manager',
  'site_sensors.manage': 'manager',
  'subcontractors.approve_prequalification': 'manager',
  'costs.delete': 'manager',
} as const satisfies Record<string, RankedRole>;

export type GatedPermission = keyof typeof PERMISSION_MIN_ROLE;

/**
 * Whether `role` would pass `permission` on the backend.
 *
 * An absent role resolves to `viewer` through `normalizeRole`, and every row
 * above needs more than a viewer, so "no role yet" denies. A role that is
 * neither canonical nor an alias has no rank and also denies.
 */
export function roleHasPermission(role: string | null | undefined, permission: GatedPermission): boolean {
  const rank = (ROLE_RANK as Readonly<Record<string, number>>)[normalizeRole(role)];
  if (rank === undefined) return false;
  return rank >= ROLE_RANK[PERMISSION_MIN_ROLE[permission]];
}

/** `roleHasPermission` for the signed-in user, from the live role in the auth store. */
export function useHasPermission(permission: GatedPermission): boolean {
  const role = useAuthStore((s) => s.userRole);
  return roleHasPermission(role, permission);
}
