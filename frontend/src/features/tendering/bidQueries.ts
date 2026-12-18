// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Every query that shows a package's bid figures. A new or replaced bid
 * refreshes all of them at once, so the comparison, its chart, levelling and
 * the price mirror never show the figures from before the import.
 */

import type { QueryClient } from '@tanstack/react-query';

export function bidViewQueryKeys(packageId: string): readonly (readonly string[])[] {
  return [
    ['tendering-package', packageId],
    ['tendering-comparison', packageId],
    ['tendering-leveling-matrix', packageId],
    ['price-mirror', packageId],
    ['price-round', packageId],
    ['tendering-award-preview', packageId],
    ['tendering-award-terms', packageId],
    ['tendering-packages'],
  ];
}

/** Invalidate the bid views; the ones on screen refetch at once. */
export function refreshBidViews(queryClient: QueryClient, packageId: string): Promise<unknown> {
  return Promise.all(bidViewQueryKeys(packageId).map((queryKey) => queryClient.invalidateQueries({ queryKey })));
}
