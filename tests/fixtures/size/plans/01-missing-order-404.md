# Plan: return 404 for a missing order

Brief: `GET /orders/{id}` returns 500 when the order is missing — should be 404.

### Task 1: Map a missing order to 404

**Files:**
- Modify: `src/Orders.Api/Controllers/OrdersController.cs:40-52`
- Test: `tests/Orders.Api.Tests/OrdersControllerTests.cs`

Steps: write the failing test, return `NotFound()` when the service returns null.
