# Plan: customer orders total

Brief: add `GET /api/customers/{id}/orders/total`, sum through the repository, logic in the service layer.

### Task 1: Sum a customer's orders in the repository

**Files:**
- Modify: `src/Orders.Api/Repositories/OrderRepository.cs`
- Test: `tests/Orders.Api.Tests/OrderRepositoryTests.cs`

### Task 2: Expose the total

**Files:**
- Modify: `src/Orders.Api/Services/CustomerOrdersService.cs`
- Create: `src/Orders.Api/Models/OrdersTotalResponse.cs`
- Modify: `src/Orders.Api/Controllers/CustomersController.cs`
- Test: `tests/Orders.Api.Tests/CustomersControllerTests.cs`
