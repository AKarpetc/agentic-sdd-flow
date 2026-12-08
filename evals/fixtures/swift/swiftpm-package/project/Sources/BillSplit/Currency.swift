/// An ISO 4217 currency and how many digits its minor unit has.
public enum Currency: String, Sendable, CaseIterable {
    case usd = "USD"
    case eur = "EUR"
    case jpy = "JPY"

    /// Digits after the decimal separator: 2 for USD and EUR, 0 for JPY.
    public var minorUnitDigits: Int {
        switch self {
        case .usd, .eur: 2
        case .jpy: 0
        }
    }

    public var symbol: String {
        switch self {
        case .usd: "$"
        case .eur: "€"
        case .jpy: "¥"
        }
    }
}
