import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ProductList } from '../src/ProductList';
import type { Product } from '../src/types';

const products: Product[] = [
  { id: 'p1', name: 'Walnut desk', priceCents: 24999, currency: 'USD', inStock: true },
  { id: 'p2', name: 'Oak shelf', priceCents: 8950, currency: 'USD', inStock: false },
];

describe('ProductList', () => {
  it('renders one list item per product', () => {
    render(<ProductList products={products} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
  });

  it('shows the name and the price of each product', () => {
    render(<ProductList products={products} />);
    expect(screen.getByText('Walnut desk')).toBeTruthy();
    expect(screen.getByText('$249.99')).toBeTruthy();
  });

  it('marks a product that is out of stock', () => {
    render(<ProductList products={products} />);
    const [, shelf] = screen.getAllByRole('listitem');
    expect(shelf?.textContent).toContain('(out of stock)');
  });
});
