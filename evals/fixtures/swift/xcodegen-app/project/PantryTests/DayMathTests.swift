import XCTest
@testable import Pantry

final class DayMathTests: XCTestCase {
    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }

    func testSameInstantIsZeroDays() {
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        XCTAssertEqual(DayMath.calendarDays(from: now, to: now, calendar: calendar), 0)
    }

    func testWholeDaysAhead() {
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        XCTAssertEqual(DayMath.calendarDays(from: now, to: now.addingTimeInterval(3 * 86_400), calendar: calendar), 3)
    }
}
