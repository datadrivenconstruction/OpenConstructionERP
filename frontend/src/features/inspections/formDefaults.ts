import { todayLocalISO } from '@/shared/lib/dates';

/** Default inspection date: the site's local day, not the UTC day. */
export const todayStr = (now: Date = new Date()): string => todayLocalISO(now);
