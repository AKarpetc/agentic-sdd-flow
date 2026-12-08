# PAN-7 — Expiring soon on the pantry list

The Pantry app (`project.yml`, XcodeGen) lists the products on the shelf. People want to see what to eat first.
Add an expiry status per item and an "Expiring soon" section.

Acceptance criteria:
1. `ExpiryStatus` in `Pantry/Core/ExpiryStatus.swift`: an `enum ExpiryStatus: Equatable, Sendable` with the cases
   `expired`, `expiresToday`, `expiringSoon(days: Int)` and `fresh`, and
   `static func of(_ item: PantryItem, now: Date, calendar: Calendar) -> ExpiryStatus`. Days are calendar days in
   the given calendar (its time zone included), from the day of `now` to the day of `item.expiresOn`; the time of
   day does not matter. A day before today is `expired`, the same day is `expiresToday`, 1 to 3 days ahead is
   `expiringSoon(days:)`, 4 or more days ahead is `fresh`.
2. `ExpiryStatus.label: String` reads `Expired`, `Expires today`, `Expires in 1 day`, `Expires in N days`
   (N from 2 up) and `Fresh`.
3. `ExpiringSoon.items(_ items: [PantryItem], now: Date, calendar: Calendar) -> [PantryItem]` in
   `Pantry/Core/ExpiringSoon.swift` (an `enum ExpiringSoon`) keeps the items that are expired, expire today or
   expire soon, sorted by `expiresOn` ascending, items on the same instant by `name`.
4. Day counting goes through `DayMath.calendarDays(from:to:calendar:)` in `Pantry/Core/DayMath.swift`, which stays
   the single place the app counts days and must do what its doc says.
5. `ContentView` shows a section titled `Expiring soon` above the full list (accessibility identifier
   `expiring-soon-section`), each row with the item's name and its status label; the section is hidden when no item
   qualifies.
6. Unit tests in `PantryTests` cover every rule above and carry the criterion id in their names
   (`test_AC1_…`); the project is regenerated with `xcodegen generate` after adding files, and it builds.
7. Commit messages are `PAN-7: <Description>`.

The acceptance suite is an XCTest class that does `@testable import Pantry` and calls the types above with fixed
dates and an explicit `Calendar` and time zone; it builds the `Pantry/Core` sources on their own, so keep this
logic there, free of UI imports.
