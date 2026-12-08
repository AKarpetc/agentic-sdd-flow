# Spec: cancel an order

Builds on AC-9 of the order history spec.

## Acceptance criteria

- AC-1: When a pending order is cancelled, the orders service shall return 204 and store the status `Cancelled`.
- **AC-2**: When a shipped order is cancelled, the orders service shall return 409.
- `AC-3` When the order does not exist, the orders service shall return 404.
  The response body follows AC-9 of the order history spec.

## Out of scope

Refunds (AC-10 of the payments spec).
