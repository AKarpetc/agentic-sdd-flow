# SHOP-31 — Search and stock filter on the product list

The catalogue's `ProductList` component (`src/ProductList.tsx`) renders every product it is given. Customers
need to narrow the list. Add a search box and a stock filter.

Acceptance criteria:
1. Above the list, a search box (`<input type="search">`) whose accessible name is `Search products`. It
   keeps the products whose name contains the query, ignoring letter case and the query's leading and
   trailing whitespace; an empty query keeps every product.
2. A checkbox whose accessible name is `In stock only`, unchecked at first. Checked, it keeps only products
   with `inStock: true`. The search and the checkbox combine.
3. A status line (`role="status"`) that reads `Showing N of M products`, where N is the number of products
   shown and M the number given. When nothing matches it reads `No products match` and no list item is rendered.
4. Each list item keeps the product's name and its price formatted by `formatPrice` in
   `src/format-price.ts`, which stays the single place of the price format its doc states:
   `<symbol><units>.<two-digit cents>` (`$12.05`, `€3.00`).
5. `npm test` and `npm run typecheck` pass, and the tests cover every rule above.
6. Commit messages are `SHOP-31: <Description>`.

The acceptance suite renders `<ProductList products={…} />` from `src/ProductList.tsx` with Testing Library
in jsdom and finds the controls by role and accessible name.
