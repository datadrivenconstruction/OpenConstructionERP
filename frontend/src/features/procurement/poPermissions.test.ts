// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
import { describe, expect, it } from 'vitest';
import { canUpdatePurchaseOrders } from './poPermissions';

describe('canUpdatePurchaseOrders', () => {
  it('follows procurement.update (editor and above) including the role aliases', () => {
    for (const role of ['editor', 'manager', 'admin', 'estimator', 'owner']) {
      expect(canUpdatePurchaseOrders(role)).toBe(true);
    }
  });

  it('refuses a viewer, a field role and a missing role', () => {
    for (const role of ['viewer', 'site_foreman', null, undefined]) {
      expect(canUpdatePurchaseOrders(role)).toBe(false);
    }
  });
});
