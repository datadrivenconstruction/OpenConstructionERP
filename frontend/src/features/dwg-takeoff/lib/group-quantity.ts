/** The one figure a selection is booked with when it becomes a new position: area, else length, else a count. */
export function groupBookingQuantity(
  agg: { area: number; length: number },
  count: number,
): { quantity: number; unit: 'm2' | 'm' | 'pcs' } {
  if (agg.area > 0) return { quantity: agg.area, unit: 'm2' };
  if (agg.length > 0) return { quantity: agg.length, unit: 'm' };
  return { quantity: count, unit: 'pcs' };
}
