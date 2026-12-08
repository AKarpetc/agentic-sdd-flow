import XCTest

final class LaunchUITests: XCTestCase {
    override func setUp() {
        continueAfterFailure = false
    }

    func testLaunchShowsThePantryList() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.navigationBars["Pantry"].waitForExistence(timeout: 10))
    }
}
