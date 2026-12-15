import { roleHasPermission } from '@/shared/lib/permissionGates';

/** `procurement.update` on the server; the server stays the authority, this only decides whether Edit is offered. */
export function canUpdatePurchaseOrders(role: string | null | undefined): boolean {
  return roleHasPermission(role, 'procurement.update');
}
