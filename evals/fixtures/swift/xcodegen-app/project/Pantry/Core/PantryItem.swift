import Foundation

/// A product on the shelf and the day it stops being good.
struct PantryItem: Identifiable, Equatable, Sendable {
    let id: UUID
    let name: String
    let expiresOn: Date

    init(id: UUID = UUID(), name: String, expiresOn: Date) {
        self.id = id
        self.name = name
        self.expiresOn = expiresOn
    }
}

extension PantryItem {
    static let samples: [PantryItem] = {
        let today = Calendar.current.startOfDay(for: Date())
        let day: TimeInterval = 86_400
        return [
            PantryItem(name: "Milk", expiresOn: today.addingTimeInterval(day)),
            PantryItem(name: "Rice", expiresOn: today.addingTimeInterval(200 * day)),
            PantryItem(name: "Yoghurt", expiresOn: today.addingTimeInterval(-day)),
        ]
    }()
}
