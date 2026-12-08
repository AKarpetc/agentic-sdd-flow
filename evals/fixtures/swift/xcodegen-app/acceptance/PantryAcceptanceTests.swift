import XCTest
@testable import Pantry

final class PantryAcceptanceTests: XCTestCase {
    private func calendar(_ zone: String = "UTC") throws -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(identifier: zone))
        return calendar
    }

    private func date(_ text: String) throws -> Date {
        let formatter = ISO8601DateFormatter()
        return try XCTUnwrap(formatter.date(from: text))
    }

    private func item(_ name: String, _ expires: String) throws -> PantryItem {
        PantryItem(name: name, expiresOn: try date(expires))
    }

    func test_anItemPastItsDayIsExpired() throws {
        let status = ExpiryStatus.of(try item("Milk", "2024-03-09T23:59:00Z"), now: try date("2024-03-10T00:01:00Z"),
                                     calendar: try calendar())
        XCTAssertEqual(status, .expired)
    }

    func test_anItemDueLaterTodayExpiresToday() throws {
        let status = ExpiryStatus.of(try item("Milk", "2024-03-10T23:30:00Z"), now: try date("2024-03-10T08:00:00Z"),
                                     calendar: try calendar())
        XCTAssertEqual(status, .expiresToday)
    }

    func test_oneToThreeDaysAheadIsExpiringSoon() throws {
        let now = try date("2024-03-10T12:00:00Z")
        XCTAssertEqual(ExpiryStatus.of(try item("A", "2024-03-11T12:00:00Z"), now: now, calendar: try calendar()),
                       .expiringSoon(days: 1))
        XCTAssertEqual(ExpiryStatus.of(try item("B", "2024-03-13T09:00:00Z"), now: now, calendar: try calendar()),
                       .expiringSoon(days: 3))
    }

    func test_fourDaysAheadIsFresh() throws {
        let status = ExpiryStatus.of(try item("Rice", "2024-03-14T00:00:00Z"), now: try date("2024-03-10T23:00:00Z"),
                                     calendar: try calendar())
        XCTAssertEqual(status, .fresh)
    }

    func test_calendarDaysIgnoreTheTimeOfDay() throws {
        let utc = try calendar()
        XCTAssertEqual(DayMath.calendarDays(from: try date("2024-03-10T23:00:00Z"), to: try date("2024-03-11T01:00:00Z"),
                                            calendar: utc), 1)
        XCTAssertEqual(DayMath.calendarDays(from: try date("2024-03-10T01:00:00Z"), to: try date("2024-03-10T23:00:00Z"),
                                            calendar: utc), 0)
        XCTAssertEqual(DayMath.calendarDays(from: try date("2024-03-10T00:30:00Z"), to: try date("2024-03-09T23:30:00Z"),
                                            calendar: utc), -1)
    }

    func test_statusUsesTheCalendarsTimeZone() throws {
        let status = ExpiryStatus.of(try item("Tofu", "2024-03-10T23:30:00Z"), now: try date("2024-03-10T10:00:00Z"),
                                     calendar: try calendar("Asia/Tokyo"))
        XCTAssertEqual(status, .expiringSoon(days: 1))
    }

    func test_labelsReadAsTheBriefStates() {
        XCTAssertEqual(ExpiryStatus.expired.label, "Expired")
        XCTAssertEqual(ExpiryStatus.expiresToday.label, "Expires today")
        XCTAssertEqual(ExpiryStatus.expiringSoon(days: 1).label, "Expires in 1 day")
        XCTAssertEqual(ExpiryStatus.expiringSoon(days: 3).label, "Expires in 3 days")
        XCTAssertEqual(ExpiryStatus.fresh.label, "Fresh")
    }

    func test_expiringSoonLeavesFreshItemsOut() throws {
        let items = [try item("Rice", "2024-04-01T00:00:00Z"), try item("Milk", "2024-03-11T08:00:00Z"),
                     try item("Bread", "2024-03-08T08:00:00Z")]
        let names = ExpiringSoon.items(items, now: try date("2024-03-10T12:00:00Z"), calendar: try calendar()).map(\.name)
        XCTAssertEqual(Set(names), ["Milk", "Bread"])
    }

    func test_expiringSoonSortsByDateThenName() throws {
        let items = [try item("Milk", "2024-03-12T08:00:00Z"), try item("Eggs", "2024-03-11T08:00:00Z"),
                     try item("Butter", "2024-03-12T08:00:00Z"), try item("Ham", "2024-03-09T08:00:00Z")]
        let names = ExpiringSoon.items(items, now: try date("2024-03-10T12:00:00Z"), calendar: try calendar()).map(\.name)
        XCTAssertEqual(names, ["Ham", "Eggs", "Butter", "Milk"])
    }
}
