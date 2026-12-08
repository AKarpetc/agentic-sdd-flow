# BIL-4 — Split a bill between people

`BillSplit` is a SwiftPM library (`Package.swift`) with `Money` (an amount in a currency's minor units) and
`Currency`. Add splitting a bill, exactly to the minor unit.

Acceptance criteria:
1. `public struct Share: Equatable, Sendable` with `public let person: String` and `public let amount: Money`, in
   `Sources/BillSplit/Share.swift`.
2. `public enum SplitError: Error, Equatable` with the cases `noPeople`, `negativeTotal`, `duplicatePerson(String)`
   and `invalidWeight(String)`.
3. `public enum Bill` with `public static func split(_ total: Money, among people: [String]) throws -> [Share]`: one
   share per person in the given order; every share gets `total / count` minor units and the remainder goes one unit
   each to the first people. `$10.00` among three is `$3.34, $3.33, $3.33`.
4. `public static func split(_ total: Money, weights: [(person: String, weight: Int)]) throws -> [Share]`: shares
   proportional to the weights, rounded down to the minor unit; the units left over go one each to the people with
   the largest fractional remainder, ties to the earlier person. 10 cents with weights 1, 2, 4 is 1, 3, 6.
5. Both functions: the shares always add up to `total` exactly; a zero total gives zero shares; no people (or no
   weights) throws `noPeople`; a negative total throws `negativeTotal`; a name given twice throws
   `duplicatePerson(name)`; a weight of zero or less throws `invalidWeight(name)`.
6. `Share` is `CustomStringConvertible`: `Ann: $3.34`, the amount printed by `Money.description` in
   `Sources/BillSplit/Money.swift`, which stays the single place amounts are formatted and must do what its doc says
   for every `Currency`.
7. `swift test` passes and the tests cover every rule above, with the criterion id in each test name
   (`test_AC3_…` or `@Test("AC-3: …")`).
8. Commit messages are `BIL-4: <Description>`.

The acceptance suite is an XCTest class in the `BillSplitTests` target that does `@testable import BillSplit` and
calls the API above, so names, labels and error cases must be exactly as written.
