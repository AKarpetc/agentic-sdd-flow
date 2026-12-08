# Plan: archived orders

Brief: add an `Archived` flag to orders with a migration and a backfill.

### Task 1: Flag and migration

**Files:**
- Modify: `src/Orders.Api/Entities/Order.cs`
- Create: `src/Orders.Api/Migrations/20261208120000_AddOrderArchived.cs`
- Create: `src/Orders.Api/Migrations/backfill-archived.sql`
- Test: `tests/Orders.Api.Tests/ArchivedMigrationTests.cs`
