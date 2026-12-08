import { formatPrice } from './format-price';
import type { Product } from './types';

/** Props of {@link ProductList}. */
export interface ProductListProps {
  products: Product[];
}

/** The catalogue's product list: one item per product with its name, price and stock note. */
export function ProductList({ products }: ProductListProps) {
  return (
    <section aria-label="Products">
      <ul>
        {products.map((product) => (
          <li key={product.id}>
            <span>{product.name}</span> <span>{formatPrice(product.priceCents, product.currency)}</span>
            {!product.inStock && <span> (out of stock)</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}
