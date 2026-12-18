"""Execute the existing browser action protocol on GTK's main thread."""

import base64
import json
import subprocess
import time

from gi.repository import Gdk, GLib, WebKit2


class ActionError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def wait(start):
    # Keep GTK responsive to painting and human input during WebKit callbacks.
    loop = GLib.MainLoop()
    result = []

    def done(*values):
        result.extend(values)
        loop.quit()

    start(done)
    if not result:
        loop.run()
    return result


def pause(ms):
    wait(lambda done: GLib.timeout_add(ms, lambda: done(True)))


def load(view, start, timeout_ms):
    failure = []
    started = False

    def failed(view, event, uri, error):
        # stop_loading can deliver the previous load's cancellation after
        # handlers are installed but before this navigation has started.
        if not started:
            return True
        failure.append(error.message)
        return False

    deadline = time.monotonic() + timeout_ms / 1000
    timers = []

    def run(done):
        committed = None
        probing = False

        def changed(view, event):
            nonlocal committed, started
            if event == WebKit2.LoadEvent.STARTED:
                started = True
                committed = None
            elif event == WebKit2.LoadEvent.COMMITTED:
                committed = object()
            elif event == WebKit2.LoadEvent.FINISHED and (committed or failure):
                done(True)

        def tick():
            nonlocal probing
            if time.monotonic() >= deadline:
                done(False)
            elif committed and not probing:
                probing = True
                current = committed

                def checked(view, result):
                    nonlocal probing
                    probing = False
                    try:
                        ready = view.evaluate_javascript_finish(result).to_boolean()
                    except GLib.Error:
                        return
                    if ready and current is committed and handlers:
                        done(True)

                view.evaluate_javascript(
                    "document.readyState !== 'loading'", -1, None, None, None, checked
                )
            return True

        timers.append(GLib.timeout_add(100, tick))

        handlers.extend(
            [view.connect("load-changed", changed), view.connect("load-failed", failed)]
        )
        start()

    handlers = []
    view.stop_loading()
    try:
        if not wait(run)[0]:
            raise ActionError(504, "WebKit navigation timed out")
    finally:
        for timer in timers:
            GLib.source_remove(timer)
        for handler in handlers:
            view.disconnect(handler)
        handlers.clear()
    if failure:
        raise ActionError(502, failure[0])


def evaluate(view, script):
    _, result = wait(lambda done: view.evaluate_javascript(script, -1, None, None, None, done))
    value = view.evaluate_javascript_finish(result)
    return None if value.is_undefined() else json.loads(value.to_json(0))


def capture(view, body):
    _, result = wait(
        lambda done: view.get_snapshot(
            WebKit2.SnapshotRegion.VISIBLE, WebKit2.SnapshotOptions.NONE, None, done
        )
    )
    surface = view.get_snapshot_finish(result)
    pixels = Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
    fmt = body["image_format"]
    options = {"quality": str(body["quality"] or 75)} if fmt == "jpeg" else {}
    ok, data = pixels.save_to_bufferv(fmt, list(options), list(options.values()))
    if not ok:
        raise ActionError(502, "Screenshot failed")
    return {"mime_type": "image/" + fmt, "base64": base64.b64encode(data).decode()}


def pointer(browser, view, x, y, click, *, expected_url=None, check=None):
    if x is None or y is None:
        raise ActionError(400, "x and y required")
    browser.window.present()
    view.grab_focus()
    pause(40)
    if browser.active != view or not (
        0 <= x < view.get_allocated_width() and 0 <= y < view.get_allocated_height()
    ):
        raise ActionError(409, "Pointer outside active view")
    if expected_url and url(view) != expected_url:
        raise ActionError(409, "Browser page changed")
    if check and evaluate(view, check) != [x, y]:
        raise ActionError(409, "Control changed before click")
    _, left, top = browser.window.get_window().get_origin()
    dx, dy = view.translate_coordinates(browser.window, int(x), int(y))
    args = ["xdotool", "mousemove", str(left + dx), str(top + dy)]
    if click:
        args.extend(["click", "1"])
    subprocess.run(args, check=True, timeout=2)
    pause(30)


def element_action(browser, view, body):
    if not body["selector"]:
        raise ActionError(400, "selector required")
    address = url(view)
    selector = json.dumps(body["selector"])
    deadline = time.monotonic() + (body["timeout_ms"] or 10000) / 1000
    script = f"""(() => {{
        const el = document.querySelector({selector});
        if (!el || el.disabled || el.closest('[inert],[aria-disabled="true"]') ||
            getComputedStyle(el).visibility !== 'visible' || getComputedStyle(el).opacity === '0') return null;
        el.scrollIntoView({{block:'center', inline:'center', behavior:'instant'}});
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height) return null;
        const x = r.left + r.width/2, y = r.top + r.height/2;
        return el.contains(document.elementFromPoint(x,y)) ? [x,y] : null;
    }})()"""
    while not (point := evaluate(view, script)):
        if time.monotonic() >= deadline:
            raise ActionError(504, "Element unavailable")
        pause(50)
    if browser.active != view or url(view) != address:
        raise ActionError(409, "Browser page changed")
    if body["action"] == "click":
        pointer(browser, view, *point, True, expected_url=address, check=script)
        return
    evaluate(
        view,
        f"""(() => {{
        const el = document.querySelector({selector});
        if (!el || el.disabled || el.matches('input[type=password],input[type=file]'))
            throw new Error('Element is not editable');
        el.focus();
        if (document.activeElement !== el || document.querySelector({selector}) !== el ||
            !el.contains(document.elementFromPoint({point[0]}, {point[1]})))
            throw new Error('Control changed before input');
        const text = {json.dumps(body["text"] or "")};
        if (el.isContentEditable) el.textContent = text;
        else if (el.matches('input,textarea') && !el.readOnly) el.value = text;
        else throw new Error('Element is not editable');
        el.dispatchEvent(new Event('input', {{bubbles:true}}));
        el.dispatchEvent(new Event('change', {{bubbles:true}}));
        if (!el.isConnected || (el.isContentEditable ? el.textContent : el.value) !== text)
            throw new Error('Field did not retain the requested value');
    }})()""",
    )


def url(view):
    return view.get_uri() or "about:blank"


def perform(browser, body):
    action = body["action"]
    view = browser.active
    if action == "list_tabs":
        return {
            "active": view.tab_id if view else None,
            "tabs": [{"id": key, "url": url(tab)} for key, tab in browser.tabs.items()],
        }
    if action in ("select_tab", "close_tab"):
        target = (
            browser.tabs.get(body["tab_id"]) if body["tab_id"] or action == "select_tab" else view
        )
        if not target:
            raise ActionError(404, "Browser tab not found")
        if action == "close_tab":
            browser.remove(target)
            return {"closed": target.tab_id}
        browser.book.set_current_page(browser.book.page_num(target))
        return {"selected": target.tab_id, "url": url(target)}
    if action == "open":
        if not (body["url"] or "").startswith(("http://", "https://")):
            raise ActionError(400, "HTTP(S) URL required")
        if body["new_tab"] or not view or view.get_context() != browser.context:
            view = browser.add()
        load(view, lambda: view.load_uri(body["url"]), max(20000, body["timeout_ms"] or 0))
    if not view:
        raise ActionError(409, "No active browser tab")
    if (
        action in ("evaluate", "mouse_move", "mouse_click", "screenshot")
        and body.get("tab_id")
        and body["tab_id"] != view.tab_id
    ):
        raise ActionError(409, "Browser tab or site changed. Take a new snapshot.")
    if action == "inspect":
        # The provisional URI can point at a different document during navigation.
        address = evaluate(view, "location.href") if view.is_loading() else url(view)
        return {"tab_id": view.tab_id, "url": address, "title": view.get_title() or ""}
    if action == "reload":
        load(view, view.reload, max(15000, body["timeout_ms"] or 0))
        return {"performed": "reload", "url": url(view)}
    if action == "evaluate":
        if not body["script"]:
            raise ActionError(400, "script required")
        return {"value": evaluate(view, body["script"]), "url": url(view), "tab_id": view.tab_id}
    if action in ("mouse_click", "mouse_move"):
        click = action == "mouse_click"
        pointer(browser, view, body["x"], body["y"], click, expected_url=body.get("url"))
        return {"performed": "clickAt" if click else "hover"}
    if action == "screenshot":
        address = url(view)
        if body.get("url") and body["url"] != address:
            raise ActionError(409, "Browser page changed")
        result = capture(view, body)
        if browser.active != view or url(view) != address:
            raise ActionError(409, "Browser page changed")
        return result
    if action == "set_content":
        load(view, lambda: view.load_html(body["text"] or "", None), body["timeout_ms"] or 10000)
    if action in ("click", "fill"):
        element_action(browser, view, body)
    result = evaluate(
        view, "({title:document.title,text:(document.body?.innerText || '').slice(0,12000)})"
    )
    result["url"] = url(view)
    if action == "open":
        result["tab_id"] = view.tab_id
    return result
