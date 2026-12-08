# Plan: promotions in pricing

Brief: add promotions to pricing, configurable by marketing, new kinds addable without touching the calculation.

### Task 1: Promotion rules

**Files:**
- Create: `src/Orders.Api/Pricing/Promotions/IPromotionRule.cs`
- Create: `src/Orders.Api/Pricing/Promotions/PercentOffRule.cs`
- Create: `src/Orders.Api/Pricing/Promotions/BuyXGetYRule.cs`
- Create: `src/Orders.Api/Pricing/Promotions/PromotionRuleFactory.cs`
- Test: `tests/Orders.Api.Tests/Pricing/PromotionRuleTests.cs`

### Task 2: Configuration

**Files:**
- Create: `src/Orders.Api/Pricing/Promotions/PromotionOptions.cs`
- Create: `src/Orders.Api/Pricing/Promotions/PromotionCatalog.cs`
- Modify: `src/Orders.Api/appsettings.json`

### Task 3: Calculation

**Files:**
- Modify: `src/Orders.Api/Pricing/PriceCalculator.cs`
- Modify: `src/Orders.Api/Program.cs`
- Test: `tests/Orders.Api.Tests/Pricing/PriceCalculatorTests.cs`
