---
name: react
description: >
  How to build, test and run a React app or component library locally and what the asf-typescript contract
  checks in one: function components and hooks, effect dependencies, no dangerouslySetInnerHTML, accessible
  queries in tests with Testing Library and Vitest. Use when a change touches .tsx/.jsx components, hooks,
  forms or client-side data fetching.
---

# React

## Run and test locally

| Goal | Command |
|---|---|
| Dev server | `npm run dev` (Vite, usually port 5173); stop it in the same command that started it |
| Type check | `npm run typecheck` (`tsc --noEmit`, or `tsc -b` with project references) |
| Component tests | `npx vitest run <file>`; the config sets `environment: 'jsdom'` (or `happy-dom`) and a setup file |
| Lint | `npm run lint` when the project has it; the pack's gate runs the hooks rules either way |
| Build | `npm run build` |

A component test renders through Testing Library and asserts what a user sees:

```tsx
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ProductList } from './ProductList';

describe('ProductList', () => {
  it('AC-2: hides out-of-stock products when the box is ticked', () => {
    render(<ProductList products={products} />);
    fireEvent.click(screen.getByRole('checkbox', { name: /in stock only/i }));
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
  });
});
```

Query by role and accessible name (`getByRole`, `getByLabelText`), never by class or test id when a role
exists; `findBy*` for anything that appears after a promise. Call `cleanup()` in `afterEach` when the config
does not set `globals: true`.

## What the contract checks here

- Function components and hooks only; `PascalCase.tsx` per component, named exports.
- `react-hooks/rules-of-hooks` and `exhaustive-deps` pass; a dependency is never silenced with
  `eslint-disable`. A value derived from props or state is computed during render (or `useMemo`), not copied
  into state by an effect.
- No `dangerouslySetInnerHTML`; render text, or a sanitised tree from a library the project already has.
- Every form control has a label (`<label htmlFor>` or `aria-label`), so tests and screen readers find it by name.

## Pitfalls

- An effect that sets state from props causes a double render and stale UI; derive instead.
- Keys from array indexes break state when the list is filtered or reordered: key by a stable id.
- A `fetch` in `useEffect` without an abort on cleanup races when the input changes; use the project's query
  library when it has one.
- `toLocaleString` and `Intl` output differs between Node and browsers; tests compare against the formatter the
  code uses, not a literal written by hand.
