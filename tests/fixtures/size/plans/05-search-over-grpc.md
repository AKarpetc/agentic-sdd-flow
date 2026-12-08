# Plan: catalog search over the search service's gRPC contract

Brief: move catalog search off the legacy call onto the search service's gRPC contract and keep the mobile wire format.

### Task 1: Contract

**Files:**
- Modify: `search/src/Search.Contracts/ISearchService.cs`
- Modify: `search/src/Search.Contracts/SearchRequest.cs`
- Modify: `search/src/Search.Api/Services/SearchService.cs`

### Task 2: Caller

**Files:**
- Modify: `catalog/src/Catalog.Api/Search/SearchGateway.cs`
- Modify: `catalog/src/Catalog.Api/Catalog.Api.csproj`
- Test: `catalog/tests/Catalog.Api.Tests/SearchGatewayTests.cs`
