/** Currencies the catalogue sells in. */
export type Currency = 'USD' | 'EUR';

/** A product as the catalogue API returns it; prices are integer cents. */
export interface Product {
  id: string;
  name: string;
  priceCents: number;
  currency: Currency;
  inStock: boolean;
}
