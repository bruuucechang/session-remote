import XCTest

/// 點列表的一列進對話頁，按一次返回就要回到列表（2026-11-30：等你回答的列裡有兩個同 id 的連結，一點推兩頁）
final class BackOnceTests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func openAndBackOnce(_ app: XCUIApplication, search: String, tap target: XCUIElement, _ name: String) {
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        field.tap()
        field.typeText(search)
        XCTAssertTrue(target.waitForExistence(timeout: 10), "\(name)：找不到要點的列")
        target.tap()
        XCTAssertTrue(app.textViews.firstMatch.waitForExistence(timeout: 10), "\(name)：沒進對話頁")
        sleep(1)
        app.navigationBars.buttons.element(boundBy: 0).tap()
        sleep(2)
        shot(app, "back-once-\(name)")
        XCTAssertFalse(app.textViews.firstMatch.exists, "\(name)：按一次返回還停在對話頁（推了兩頁）")
        XCTAssertTrue(target.exists, "\(name)：按一次返回沒回到列表")
    }

    func testWaitingRowWithoutQuickOptions() throws {
        let app = try launchApp(scenario: "prompts")
        openAndBackOnce(app, search: "pizza", tap: app.staticTexts["點進去回答"], "multi")
    }

    func testWaitingRowWithQuickOptions() throws {
        let app = try launchApp(scenario: "prompts")
        openAndBackOnce(app, search: "shop", tap: app.staticTexts["shop"].firstMatch, "quick")
    }

    func testDoneRow() throws {
        let app = try launchApp(scenario: "many")
        openAndBackOnce(app, search: "ledger", tap: app.staticTexts["ledger"].firstMatch, "done")
    }
}
