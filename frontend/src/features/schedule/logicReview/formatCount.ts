/** Whole numbers on the logic review panel, in the reader's number locale like every other 4D panel. */
import { formatValue } from '@/shared/lib/numberFormat';

export function formatCount(n: number): string {
  return formatValue(n, 'number', { maximumFractionDigits: 0 });
}
