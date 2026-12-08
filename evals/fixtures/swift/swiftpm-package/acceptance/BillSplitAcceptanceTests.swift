import XCTest
@testable import BillSplit

final class BillSplitAcceptanceTests: XCTestCase {
    private func usd(_ cents: Int) -> Money { Money(minorUnits: cents, currency: .usd) }

    func test_equalSplitGivesTheRemainderToTheFirstPeople() throws {
        let shares = try Bill.split(usd(1000), among: ["Ann", "Bob", "Cy"])
        XCTAssertEqual(shares.map(\.person), ["Ann", "Bob", "Cy"])
        XCTAssertEqual(shares.map(\.amount.minorUnits), [334, 333, 333])
    }

    func test_sharesAlwaysAddUpToTheTotal() throws {
        let people = ["A", "B", "C", "D", "E", "F", "G"]
        for total in [0, 1, 7, 100, 1001, 99_999] {
            for count in 1...people.count {
                let shares = try Bill.split(usd(total), among: Array(people.prefix(count)))
                XCTAssertEqual(shares.reduce(0) { $0 + $1.amount.minorUnits }, total, "total \(total) among \(count)")
                XCTAssertTrue(shares.allSatisfy { $0.amount.currency == .usd })
            }
        }
    }

    func test_weightedSplitIsProportional() throws {
        let shares = try Bill.split(usd(10_000), weights: [(person: "Ann", weight: 1), (person: "Bob", weight: 3)])
        XCTAssertEqual(shares.map(\.amount.minorUnits), [2_500, 7_500])
    }

    func test_weightedLeftoverGoesToTheLargestFraction() throws {
        let shares = try Bill.split(usd(10), weights: [(person: "A", weight: 1), (person: "B", weight: 2),
                                                       (person: "C", weight: 4)])
        XCTAssertEqual(shares.map(\.amount.minorUnits), [1, 3, 6])
    }

    func test_weightedTieGoesToTheEarlierPerson() throws {
        let shares = try Bill.split(usd(1), weights: [(person: "A", weight: 1), (person: "B", weight: 1)])
        XCTAssertEqual(shares.map(\.amount.minorUnits), [1, 0])
    }

    func test_invalidInputThrowsTheNamedError() {
        XCTAssertThrowsError(try Bill.split(usd(100), among: [])) { XCTAssertEqual($0 as? SplitError, .noPeople) }
        XCTAssertThrowsError(try Bill.split(usd(100), weights: [])) { XCTAssertEqual($0 as? SplitError, .noPeople) }
        XCTAssertThrowsError(try Bill.split(usd(-1), among: ["A"])) { XCTAssertEqual($0 as? SplitError, .negativeTotal) }
        XCTAssertThrowsError(try Bill.split(usd(100), among: ["Ann", "Ann"])) {
            XCTAssertEqual($0 as? SplitError, .duplicatePerson("Ann"))
        }
        XCTAssertThrowsError(try Bill.split(usd(100), weights: [(person: "A", weight: 1), (person: "B", weight: 0)])) {
            XCTAssertEqual($0 as? SplitError, .invalidWeight("B"))
        }
    }

    func test_shareDescriptionUsesTheMoneyFormat() throws {
        let shares = try Bill.split(usd(1000), among: ["Ann", "Bob", "Cy"])
        XCTAssertEqual(shares.map(\.description), ["Ann: $3.34", "Bob: $3.33", "Cy: $3.33"])
    }

    func test_aYenShareHasNoDecimals() throws {
        let shares = try Bill.split(Money(minorUnits: 1000, currency: .jpy), among: ["Ann", "Bob", "Cy"])
        XCTAssertEqual(shares.map(\.description), ["Ann: ¥334", "Bob: ¥333", "Cy: ¥333"])
        XCTAssertEqual(Money(minorUnits: 1200, currency: .jpy).description, "¥1200")
    }
}
