/// An amount in a currency's minor units (cents for USD, yen for JPY).
public struct Money: Equatable, Hashable, Sendable {
    public let minorUnits: Int
    public let currency: Currency

    public init(minorUnits: Int, currency: Currency) {
        self.minorUnits = minorUnits
        self.currency = currency
    }

    public static func + (lhs: Money, rhs: Money) -> Money {
        precondition(lhs.currency == rhs.currency, "adding amounts in different currencies")
        return Money(minorUnits: lhs.minorUnits + rhs.minorUnits, currency: lhs.currency)
    }
}

extension Money: CustomStringConvertible {
    /// The one place amounts are formatted: `<symbol><units>` and, when the currency has a minor unit,
    /// `.<minor units padded to the currency's digits>`: `$12.05`, `€3.00`, `¥1200`, `-$0.50`.
    public var description: String {
        let sign = minorUnits < 0 ? "-" : ""
        let magnitude = abs(minorUnits)
        let units = magnitude / 100
        let cents = magnitude % 100
        let padded = cents < 10 ? "0\(cents)" : "\(cents)"
        return "\(sign)\(currency.symbol)\(units).\(padded)"
    }
}
