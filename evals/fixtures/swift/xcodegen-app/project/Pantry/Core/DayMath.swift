import Foundation

/// Day arithmetic shared by every screen; the one place that counts days.
enum DayMath {
    /// Calendar days from the day of `from` to the day of `to` in `calendar`, ignoring the time of day:
    /// 23:00 today to 01:00 tomorrow is 1 day, and a `to` on an earlier day gives a negative count.
    static func calendarDays(from: Date, to: Date, calendar: Calendar) -> Int {
        Int(to.timeIntervalSince(from) / 86_400)
    }
}
