import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ProductList } from '../src/ProductList';
import type { Product } from '../src/types';

const products: Product[] = [
  { id: 'p1', name: 'Walnut Desk', priceCents: 24999, currency: 'USD', inStock: true },
  { id: 'p2', name: 'Oak shelf', priceCents: 1205, currency: 'USD', inStock: false },
  { id: 'p3', name: 'Desk lamp', priceCents: 300, currency: 'EUR', inStock: true },
  { id: 'p4', name: 'Standing desk', priceCents: 49900, currency: 'USD', inStock: false },
  { id: 'p5', name: 'Chair', priceCents: 15000, currency: 'EUR', inStock: true },
];

function names() {
  return screen.queryAllByRole('listitem').map((item) => item.textContent ?? '');
}

function search(text: string) {
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search products' }), { target: { value: text } });
}

describe('SHOP-31 acceptance', () => {
  it('renders every product as a list item with its name', () => {
    render(<ProductList products={products} />);
    expect(names()).toHaveLength(5);
    expect(names()[0]).toContain('Walnut Desk');
  });

  it('the search box filters by name ignoring case', () => {
    render(<ProductList products={products} />);
    search('DESK');
    expect(names().map((n) => n.split(/\s/)[0])).toEqual(['Walnut', 'Desk', 'Standing']);
  });

  it('the search ignores leading and trailing whitespace', () => {
    render(<ProductList products={products} />);
    search('  chair  ');
    expect(names()).toHaveLength(1);
    expect(names()[0]).toContain('Chair');
  });

  it('an emptied search shows every product again', () => {
    render(<ProductList products={products} />);
    search('oak');
    search('');
    expect(names()).toHaveLength(5);
  });

  it('"In stock only" starts unchecked and hides out-of-stock products when checked', () => {
    render(<ProductList products={products} />);
    const box = screen.getByRole('checkbox', { name: 'In stock only' }) as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    expect(names()).toHaveLength(3);
    expect(names().some((n) => n.includes('Oak shelf'))).toBe(false);
  });

  it('the search and the stock filter combine', () => {
    render(<ProductList products={products} />);
    search('desk');
    fireEvent.click(screen.getByRole('checkbox', { name: 'In stock only' }));
    expect(names()).toHaveLength(2);
  });

  it('the status reads "Showing N of M products"', () => {
    render(<ProductList products={products} />);
    expect(screen.getByRole('status').textContent?.trim()).toBe('Showing 5 of 5 products');
    search('desk');
    expect(screen.getByRole('status').textContent?.trim()).toBe('Showing 3 of 5 products');
  });

  it('no match: the status reads "No products match" and no item is rendered', () => {
    render(<ProductList products={products} />);
    search('sofa');
    expect(screen.getByRole('status').textContent?.trim()).toBe('No products match');
    expect(names()).toHaveLength(0);
  });

  it('prices use two-digit cents: $12.05 and €3.00', () => {
    render(<ProductList products={products} />);
    const text = names().join(' | ');
    expect(text).toContain('$12.05');
    expect(text).toContain('€3.00');
    expect(text).toContain('$249.99');
  });
});
