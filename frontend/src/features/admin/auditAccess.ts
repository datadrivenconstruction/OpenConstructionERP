/** Who the server lets read the audit log. Its rows carry no tenant, so it answers admins only. */
export function canViewAuditLog(role: string | null | undefined): boolean {
  return role === 'admin';
}
