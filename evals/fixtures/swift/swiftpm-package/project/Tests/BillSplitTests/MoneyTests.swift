import XCTest
@testable import BillSplit

final class MoneyTests: XCTestCase {
    func testDollarsAndCentsArePadded() {
        XCTAssertEqual(Money(minorUnits: 1205, currency: .usd).description, "$12.05")
    }

    func testNegativeAmountsCarryTheSignFirst() {
        XCTAssertEqual(Money(minorUnits: -50, currency: .eur).description, "-€0.50")
    }

    func testAddingSumsMinorUnits() {
        let sum = Money(minorUnits: 250, currency: .usd) + Money(minorUnits: 175, currency: .usd)
        XCTAssertEqual(sum, Money(minorUnits: 425, currency: .usd))
    }
}
