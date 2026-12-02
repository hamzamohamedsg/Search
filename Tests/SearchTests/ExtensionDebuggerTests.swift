import JavaScriptCore
import XCTest
@testable import Search

/// How Runtime.evaluate reads the code it is given, before WebKit parses it.
@available(macOS 15.4, *)
final class ExtensionDebuggerTests: XCTestCase {
    func testSplitsClaudesWrapper() {
        let label = "_" + String(repeating: "a1", count: 16)
        let (prefix, code) = ExtensionDebugger.split("if(location.origin!==\"x\")throw\"\(label)\";\(label):{1 + 1;break \(label)}")
        XCTAssertEqual(prefix, "if(location.origin!==\"x\")throw\"\(label)\";")
        XCTAssertEqual(code, "1 + 1")
        XCTAssertEqual(ExtensionDebugger.split("document.title").code, "document.title")
    }

    /// The recorder goes to a page only for what is listened to, and parses.
    func testRecorderOnlyForEnabledDomains() throws {
        XCTAssertNil(ExtensionDebugger.script([]))
        let source = try XCTUnwrap(ExtensionDebugger.script(["Network"]))
        XCTAssertTrue(source.contains("__console = false, __network = true"))
        let js = try XCTUnwrap(JSContext())
        js.setObject(source, forKeyedSubscript: "source" as NSString)
        XCTAssertEqual(js.evaluateScript("try { new Function(source); 'ok' } catch (e) { String(e) }")?.toString(), "ok")
    }

    /// Blank pages and the sites it may reach; never a file or another scheme.
    func testReachesOnlyBlankAndAllowedWebPages() {
        let yes: (URL) -> Bool = { _ in true }, no: (URL) -> Bool = { _ in false }
        XCTAssertTrue(ExtensionDebugger.reachable(nil, access: no))
        XCTAssertTrue(ExtensionDebugger.reachable(URL(string: "about:blank"), access: no))
        XCTAssertTrue(ExtensionDebugger.reachable(URL(string: "https://example.com/"), access: yes))
        XCTAssertFalse(ExtensionDebugger.reachable(URL(string: "https://example.com/"), access: no))
        XCTAssertFalse(ExtensionDebugger.reachable(URL(string: "file:///Users/me/notes.txt"), access: yes))
        XCTAssertFalse(ExtensionDebugger.reachable(URL(string: "about:settings"), access: yes))
        XCTAssertFalse(ExtensionDebugger.reachable(URL(string: "chrome-extension://abc/page.html"), access: yes))
    }

    /// Editing commands come from a fixed list, never from what was sent.
    @MainActor func testEditingCommandsAreAFixedList() {
        XCTAssertEqual(ExtensionDebugger.editing["selectAll"], #selector(NSResponder.selectAll(_:)))
        XCTAssertNil(ExtensionDebugger.editing["terminate"])
        XCTAssertNil(ExtensionDebugger.editing["performClose"])
    }

    func testStatementEndsSkipBracketsStringsAndComments() {
        let code = "const a = [1;2]; // x;y\nconst s = \"p;q\"; a.length"
        let tails = ExtensionDebugger.ends(code).map { String(code[$0...]) }
        XCTAssertEqual(tails, [" // x;y\nconst s = \"p;q\"; a.length", "const s = \"p;q\"; a.length", " a.length"])
    }
}
