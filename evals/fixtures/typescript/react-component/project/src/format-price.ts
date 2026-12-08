import type { Currency } from './types';

const SYMBOLS: Record<Currency, string> = { USD: '$', EUR: '€' };

/** Formats integer cents as `<symbol><units>.<two-digit cents>`, e.g. `$12.05`, `€3.00`. */
export function formatPrice(cents: number, currency: Currency): string {
  return `${SYMBOLS[currency]}${Math.floor(cents / 100)}.${cents % 100}`;
}
