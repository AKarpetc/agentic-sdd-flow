import SwiftUI

struct ContentView: View {
    let items: [PantryItem]

    var body: some View {
        NavigationStack {
            List(items) { item in
                Text(item.name)
                    .accessibilityIdentifier("item-\(item.name.lowercased())")
            }
            .navigationTitle("Pantry")
        }
    }
}
