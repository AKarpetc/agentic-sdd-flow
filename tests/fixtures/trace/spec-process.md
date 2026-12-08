# Spec: cancel an order

## Acceptance criteria

- AC-1: When a pending order is cancelled, the orders service shall return 204.
- **AC-2**: When a shipped order is cancelled, the orders service shall return 409.
- AC-3 (process): The whole test suite passes on the branch.
- **AC-4** (Process): Every commit message follows the repository's format.
