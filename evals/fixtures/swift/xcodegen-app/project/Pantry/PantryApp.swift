import SwiftUI

@main
struct PantryApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView(items: PantryItem.samples)
        }
    }
}
