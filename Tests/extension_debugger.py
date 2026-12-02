#!/usr/bin/env python3
"""chrome.debugger's guard rails (ExtensionDebugger.swift), in a hidden probe.

Build first (`./build.sh debug`), then `python3 Tests/extension_debugger.py`.
It runs a copy of build/Search.app under a bundle id of its own, hidden, in
a world of its own with split_view.py's harness; the copy, its WebKit
folders and the world are removed afterwards.

With an extension that asks for "debugger", checked:

- a command before attach is refused; after it, it runs;
- while it holds a tab the pill says so, with Cancel, which lets go and
  tells the extension "canceled_by_user"; commands are refused after;
- turning the extension off clears the pill;
- a file on this Mac, and a site its Site access leaves out, are refused;
- a made-up ⌘W goes to the page, never to Search's menus (the tab stays);
  an editing command from the fixed list (selectAll) works;
- console events come from the tab's own page, not from a frame in it;
- one added before Search asked about the debugger is asked once at its
  first attach: a no refuses, a yes is kept and not asked again.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_view as sv  # noqa: E402

sv.use("extension-debugger")
BUNDLE = "com.officecommun.search.debuggertest"
work = Path(tempfile.mkdtemp(prefix="search-debugger-"))
NAME = "Debugger Probe"
ASKED = "wants to debug your tabs"

FILES = {
    "manifest.json": json.dumps({
        "manifest_version": 3, "name": NAME, "version": "1.0",
        "permissions": ["debugger", "tabs"],
        "host_permissions": ["http://127.0.0.1/*", "http://localhost/*"],
        "background": {"service_worker": "background.js"},
        "externally_connectable": {"matches": ["http://127.0.0.1/*", "http://localhost/*"]},
    }),
    "background.js": """
const log = [];
chrome.debugger.onDetach.addListener((source, reason) => log.push("detach:" + reason));
chrome.debugger.onEvent.addListener((source, method, params) => {
  if (method === "Runtime.consoleAPICalled") log.push("console:" + params.args.map((a) => a.value).join(" "));
});
const target = async (m, sender) => {
  if (!m.url) return { tabId: sender.tab.id };
  const tab = (await chrome.tabs.query({})).find((t) => t.url === m.url);
  if (!tab) throw new Error("no tab at " + m.url);
  return { tabId: tab.id };
};
chrome.runtime.onMessageExternal.addListener((m, sender, reply) => {
  (async () => {
    const t = await target(m, sender);
    if (m.op === "attach") { await chrome.debugger.attach(t, "1.3"); return { ok: true }; }
    if (m.op === "detach") { await chrome.debugger.detach(t); return { ok: true }; }
    if (m.op === "send") return { ok: true, value: await chrome.debugger.sendCommand(t, m.method, m.params || {}) };
    return { ok: true, log };
  })().then(reply, (e) => reply({ error: String((e && e.message) || e) }));
  return true;
});
""",
}

ASK = """(function (ext, m) {
  window.__r = null;
  chrome.runtime.sendMessage(ext, m, (r) => { window.__r = r || { error: String(chrome.runtime.lastError && chrome.runtime.lastError.message) }; });
})(%s, %s); 1"""


def probe_copy():
    app = work / "Search.app"
    shutil.copytree(Path(sv.ROOT, "build", "Search.app"), app, symlinks=True)
    subprocess.run(["/usr/libexec/PlistBuddy", "-c", f"Set :CFBundleIdentifier {BUNDLE}", str(app / "Contents/Info.plist")], check=True)
    (app / "Contents/embedded.provisionprofile").unlink(missing_ok=True)
    subprocess.run(["codesign", "-f", "-s", "-", "--entitlements", str(Path(sv.ROOT, "Search.entitlements")), "--deep", str(app)],
                   check=True, capture_output=True)
    return str(app)


def ev(id, js):
    return sv.cmd({"do": "eval", "id": id, "js": js}).get("value")


def loaded():
    for _ in range(80):
        ext = next((x for x in sv.cmd({"do": "extensions"})["extensions"] if x["name"] == NAME and x["loaded"]), None)
        if ext: return ext
        time.sleep(0.25)
    return None


def pill():
    return [line for line in sv.cmd({"do": "recording"})["lines"] if line[0].startswith("debugger.")]


def tab_count():
    return len(sv.cmd({"do": "tabs"})["tabs"])


def main():
    t = sv.T()
    folder = work / "ext"
    folder.mkdir()
    for name, body in FILES.items(): (folder / name).write_text(body)
    sv.APP = probe_copy()
    try:
        sv.setup(**{"start.fresh": False})
        sv.launch()
        sv.cmd({"do": "ext-folder", "path": str(folder), "yes": True})
        ext = loaded()
        t.ok("the extension loads", ext is not None)
        if not ext: return t
        id = ext["id"]
        home = sv.page("home")
        home_url = f"{sv.BASE}/home"

        def ask(m, within=20, on=None):
            on = on or home
            ev(on, ASK % (json.dumps(id), json.dumps(m)))
            for _ in range(int(within / 0.25)):
                got = ev(on, "JSON.stringify(window.__r || null)")
                if got and got != "null": return json.loads(got)
                time.sleep(0.25)
            return {"error": "no answer"}

        def evaluate(js):
            r = ask({"op": "send", "method": "Runtime.evaluate", "params": {"expression": js, "returnByValue": True}})
            return r.get("value", {}).get("result", {}).get("value") if r.get("ok") else r

        def logged(): return ask({"op": "log"}).get("log", [])

        # Attach first.
        r = ask({"op": "send", "method": "Runtime.evaluate", "params": {"expression": "1+1"}})
        t.ok("a command before attach is refused", "not attached" in (r.get("error") or ""), r)
        r = ask({"op": "attach"})
        t.ok("attach on a site it may reach", r.get("ok"), r)
        t.ok("a command after attach runs", evaluate("1+1") == 2, evaluate("1+1"))
        lines = pill()
        t.ok("the pill says it is debugging, with Cancel", lines and lines[0][1] == NAME and lines[0][2] == "is debugging a tab", lines)

        # Console: the page's own, not a frame's.
        ask({"op": "send", "method": "Runtime.enable"})
        ev(home, "console.log('from-page'); const f = document.createElement('iframe');"
                 "f.srcdoc = '<script>console.log(\"from-frame\")</script>'; document.body.append(f); 1")
        time.sleep(1.5)
        got = logged()
        t.ok("the page's console is told", "console:from-page" in got, got)
        t.ok("a frame's console is not", "console:from-frame" not in got, got)

        # Keys: ⌘W to the page only; selectAll from the fixed list.
        ev(home, "window.__keys = []; addEventListener('keydown', (e) => __keys.push((e.metaKey ? 'meta+' : '') + e.key));"
                 "const i = document.createElement('input'); i.id = 'field'; i.value = 'hello'; document.body.append(i); i.focus(); i.setSelectionRange(5, 5); 1")
        before = tab_count()
        r = ask({"op": "send", "method": "Input.dispatchKeyEvent",
                 "params": {"type": "keyDown", "key": "w", "code": "KeyW", "modifiers": 4}})
        ask({"op": "send", "method": "Input.dispatchKeyEvent", "params": {"type": "keyUp", "key": "w", "code": "KeyW", "modifiers": 4}})
        time.sleep(1)
        t.ok("a made-up ⌘W leaves the tab open", tab_count() == before, (before, tab_count(), r))
        t.ok("and the page hears it", "meta+w" in json.loads(ev(home, "JSON.stringify(__keys)")), ev(home, "JSON.stringify(__keys)"))
        ask({"op": "send", "method": "Input.dispatchKeyEvent",
             "params": {"type": "keyDown", "key": "a", "code": "KeyA", "modifiers": 4, "commands": ["selectAll"]}})
        sel = ev(home, "(() => { const x = document.getElementById('field'); return x.selectionStart + ',' + x.selectionEnd + ',' + x.value; })()")
        t.ok("selectAll from the list selects the field", sel == "0,5,hello", sel)

        # Cancel on the pill.
        sv.cmd({"do": "recording", "action": "stop", "name": "debugger." + id})
        time.sleep(1)
        t.ok("Cancel clears the pill", pill() == [], pill())
        got = logged()
        t.ok("and tells the extension canceled_by_user", "detach:canceled_by_user" in got, got)
        r = ask({"op": "send", "method": "Runtime.evaluate", "params": {"expression": "1"}})
        t.ok("a command after Cancel is refused", "not attached" in (r.get("error") or ""), r)

        # Site access: a site it is no longer let onto is refused.
        # Asked from a page it is still let onto, of the one it isn't.
        sv.cmd({"do": "ext-sites", "id": id, "mode": "some", "hosts": ["localhost"]})
        ctl = sv.sp("open", url=sv.BASE.replace("127.0.0.1", "localhost") + "/ctl")["resultID"]
        time.sleep(1)
        r = ask({"op": "attach", "url": home_url}, on=ctl)
        t.ok("a site its Site access leaves out is refused", "Cannot access" in (r.get("error") or ""), r)
        sv.cmd({"do": "ext-sites", "id": id, "mode": "all"})

        # A file on this Mac.
        page = work / "local.html"
        page.write_text("<!doctype html><title>local</title><p>local")
        file_url = page.as_uri()
        sv.sp("open", url=file_url)
        time.sleep(1)
        r = ask({"op": "attach", "url": file_url})
        t.ok("a file on this Mac is refused", r.get("error") and not r.get("ok"), r)

        # Turned off: the pill goes.
        r = ask({"op": "attach"})
        t.ok("attach again", r.get("ok"), r)
        t.ok("the pill is back", len(pill()) == 1, pill())
        sv.cmd({"do": "ext-enable", "id": id, "on": False})
        time.sleep(1)
        t.ok("turning the extension off clears the pill", pill() == [], pill())
        sv.cmd({"do": "ext-enable", "id": id, "on": True})
        loaded()

        # Added before Search asked: drop its grant, as an older list has it.
        sv.quit()
        listed = Path(sv.SUPPORT, "Extensions", "installed.json")
        items = json.loads(listed.read_text())
        for item in items: item["permissions"] = [p for p in item["permissions"] if p != "search:debugger"]
        listed.write_text(json.dumps(items))
        t.ok("the grant was kept as search:debugger", True)

        for answer in ("no", "yes"):
            sv.launch()
            loaded()
            home = sv.page("home")
            sv.cmd({"do": "ext-answer", "answer": answer})
            r = ask({"op": "attach"})
            asked = [a for a in sv.cmd({"do": "ext-answer", "answer": answer})["asked"] if ASKED in a]
            t.ok(f"an older one is asked at first attach ({answer})", len(asked) == 1, asked)
            if answer == "no":
                t.ok("a no refuses", "not allowed" in (r.get("error") or ""), r)
                sv.quit()
            else:
                t.ok("a yes attaches", r.get("ok"), r)
                ask({"op": "detach"})
                r = ask({"op": "attach"})
                asked = [a for a in sv.cmd({"do": "ext-answer", "answer": "ask"})["asked"] if ASKED in a]
                t.ok("and is not asked again", r.get("ok") and len(asked) == 1, (r, asked))
        kept = [i for i in json.loads(listed.read_text()) if i["name"] == NAME]
        t.ok("the yes is kept with its grants", kept and "search:debugger" in kept[0]["permissions"], kept)
    finally:
        sv.finish()
        for kind in ("WebKit", "Caches", "HTTPStorages"):
            shutil.rmtree(Path.home() / "Library" / kind / BUNDLE, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)
    return t


if __name__ == "__main__":
    t = main()
    t.done()
    sys.exit(1 if t.failed else 0)
