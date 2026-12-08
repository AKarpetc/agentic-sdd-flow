# Plan: cancel an order

Brief: cancel an order — 204/409/404, persist the status, publish to an outbox others can read.

### Task 1: Cancellation in the domain

**Files:**
- Modify: `src/Orders.Api/Domain/Order.cs`
- Create: `src/Orders.Api/Domain/CancelOrderResult.cs`
- Test: `tests/Orders.Api.Tests/Domain/OrderCancelTests.cs`

### Task 2: Outbox

**Files:**
- Create: `src/Orders.Api/Outbox/OutboxMessage.cs`
- Create: `src/Orders.Api/Outbox/OrderCancelledEvent.cs`
- Modify: `src/Orders.Api/Data/OrdersDbContext.cs`

### Task 3: Endpoint

**Files:**
- Create: `src/Orders.Api/Handlers/CancelOrderHandler.cs`
- Modify: `src/Orders.Api/Controllers/OrdersController.cs`
- Modify: `src/Orders.Api/Program.cs`
- Test: `tests/Orders.Api.Tests/CancelOrderHandlerTests.cs`
