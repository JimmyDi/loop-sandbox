"""Run inside an isolated test container, without a viewer or external network."""

import base64
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

import httpx


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/stall":
            time.sleep(25)
            return
        if self.path == "/slow-image":
            time.sleep(6)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if self.path == "/slow-page":
            self.wfile.write(b"<title>Ready</title><img src='/slow-image'>")
            return
        self.wfile.write(b"""<title>Fixture</title><input id=name><input type=file>
            <button onclick="document.title='Clicked'">Save</button>""")


def check_dock(width, height):
    def xdo(*args):
        return subprocess.check_output(["xdotool", *args], text=True, timeout=3).strip()

    def fields(*args):
        return dict(line.split("=", 1) for line in xdo(*args).splitlines())

    def wait_for_window(window):
        for _ in range(40):
            if fields("getmouselocation", "--shell")["WINDOW"] == window:
                return
            time.sleep(0.05)
        raise AssertionError("Unexpected window at the bottom of the desktop")

    browser = xdo("search", "--onlyvisible", "--name", "^Loop Sandbox Browser$")
    panels = xdo("search", "--onlyvisible", "--class", "^xfce4-panel$").splitlines()
    dock = next(w for w in panels if int(fields("getwindowgeometry", "--shell", w)["Y"]) > 0)
    geometry = fields("getwindowgeometry", "--shell", dock)
    assert int(geometry["Y"]) + int(geometry["HEIGHT"]) == height
    assert abs(2 * int(geometry["X"]) + int(geometry["WIDTH"]) - width) <= 1
    xdo("mousemove", str(width // 2), str(height - 1))
    wait_for_window(browser)
    xdo("windowminimize", browser)
    wait_for_window(dock)
    xdo("windowactivate", browser)
    wait_for_window(browser)


def check(client):
    def run(action, **kwargs):
        response = client.post("/browser", json={"action": action, **kwargs})
        assert response.is_success, (action, response.text[:300])
        return response.json()

    for _ in range(100):
        try:
            if client.get("/health").is_success:
                break
        except httpx.ConnectError:
            pass
        time.sleep(0.1)
    else:
        raise RuntimeError("Worker did not start")

    desktop = os.getenv("ECHO_DESKTOP") == "1"
    persistent = os.getenv("ECHO_WORKER") == "1"
    assert importlib.util.find_spec("playwright") is None
    assert shutil.which("chromium") is None
    assert not list(Path("/app/src").rglob("*playwright*"))
    assert shutil.which("Xvfb")
    if not desktop:
        assert client.get("/echo/desktop/preview").status_code == 409
        for program in ("startxfce4", "x11vnc", "websockify"):
            assert not shutil.which(program)
    offline = run(
        "set_content",
        text="""<input id=q><button onclick="document.querySelector('h1').textContent=document.querySelector('#q').value">Go</button><h1>Ready</h1>""",
    )
    assert "Ready" in offline["text"]
    run("fill", selector="#q", text="Sandbox works")
    assert "Sandbox works" in run("click", selector="button")["text"]
    if not desktop:
        assert run("evaluate", script="[innerWidth, innerHeight]")["value"] == [1280, 800]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    before = time.monotonic()
    assert run("open", url=address + "/slow-page")["title"] == "Ready"
    assert time.monotonic() - before < 5
    tab = run("open", url=address)
    mismatch = client.post(
        "/browser", json={"action": "evaluate", "tab_id": "other", "script": "1"}
    )
    assert mismatch.status_code == 409
    for extra in ({"url": address + "/stale"}, {"tab_id": "other"}):
        stale = client.post("/browser", json={"action": "mouse_click", "x": 12, "y": 12, **extra})
        assert stale.status_code == 409
    run(
        "evaluate",
        script="document.querySelector('input').onfocus=()=>document.querySelector('input').remove(); true",
    )
    removed = client.post(
        "/browser", json={"action": "fill", "selector": "input", "text": "blocked"}
    )
    assert removed.status_code >= 400
    run("reload")
    if desktop:
        stalled = client.post(
            "/browser", json={"action": "open", "new_tab": True, "url": address + "/stall"}
        )
        assert stalled.status_code == 504, stalled.text[:200]
        tabs = run("list_tabs")
        assert tab["tab_id"] in {item["id"] for item in tabs["tabs"]}
        run("close_tab", tab_id=tabs["active"])
        run("select_tab", tab_id=tab["tab_id"])
    assert tab["title"] == "Fixture" and "Save" in tab["text"]
    if len(sys.argv) > 1:
        script = Path(sys.argv[1]).read_text()

        def operation(name, **params):
            args = json.dumps(
                {"operation": name, "origin": address, "address": tab["url"], **params}
            )
            reply = run("evaluate", script=f"({script})({args})")["value"]
            assert reply.get("ok"), str(reply)[:300]
            return reply["value"]

        snapshot = operation("snapshot")
        assert "Save" in snapshot["text"]
        control = next(item for item in snapshot["controls"] if "file" in item)
        selected = operation(
            "setFiles",
            reference=control["ref"],
            expected=operation("describe", reference=control["ref"]),
            files=[{"name": "example.txt", "type": "text/plain", "data": "YWJj"}],
        )
        assert selected["names"] == ["example.txt"]
    run("fill", selector="#name", text="Example")
    assert run("evaluate", script="document.querySelector('input').value")["value"] == "Example"
    run("mouse_move", x=10, y=10)
    run("mouse_click", x=12, y=12)
    assert run("evaluate", script="document.activeElement.id")["value"] == "name"
    run("click", selector="button")
    assert run("inspect")["title"] == "Clicked"
    for fmt, magic in (("jpeg", bytes([255, 216])), ("png", bytes([137, 80, 78, 71]))):
        capture = run("screenshot", image_format=fmt)
        assert base64.b64decode(capture["base64"]).startswith(magic)
    second = run("open", url=address, new_tab=True)
    assert len(run("list_tabs")["tabs"]) == 2
    run("reload")
    run("select_tab", tab_id=tab["tab_id"])
    run("close_tab", tab_id=second["tab_id"])
    assert run("snapshot")["title"] == "Clicked"
    assert run("set_content", text="<h1>Ready</h1>")["text"] == "Ready"
    run("open", url=address)
    run("evaluate", script="document.cookie='fixture=yes; Max-Age=600'")
    if desktop:
        config = Path.home() / ".config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml"
        panel = ElementTree.parse(config)
        plugins = {
            node.get("name"): node.get("value")
            for node in panel.findall("./property[@name='plugins']/property")
        }
        top = "./property[@name='panels']/property[@name='panel-1']"
        active = {
            plugins["plugin-" + item.attrib["value"]]
            for item in panel.findall(top + "/property[@name='plugin-ids']/value")
        }
        assert "pager" not in active and {"clock", "tasklist"} <= active

        def desktop_action(action, **params):
            response = client.post("/echo/desktop", json={"action": action, **params})
            response.raise_for_status()
            return response.json()

        for width, height, theme in (
            (800, 1045, "dark"),
            (800, 1045, "light"),
            (1280, 800, "dark"),
        ):
            desktop_action("resize", width=width, height=height, theme=theme)
            for _ in range(40):
                if run("evaluate", script="innerWidth")["value"] == width:
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("WebView did not follow the virtual display")
            check_dock(width, height)
            # Sample blank areas of the XFCE panel and the GTK toolbar, outside the page.
            for _ in range(20):
                matched = subprocess.run(
                    [
                        "/usr/bin/python3",
                        "-c",
                        """
import sys
import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk
screen = Gdk.get_default_root_window()
def dark(x, y):
    return sum(Gdk.pixbuf_get_from_window(screen, x, y, 1, 1).get_pixels()[:3]) < 384
sys.exit(0 if dark(450, 10) == dark(5, 50) == (sys.argv[1] == "dark") else 1)
""",
                        theme,
                    ],
                    timeout=3,
                )
                if matched.returncode == 0:
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("Desktop and browser did not follow the requested theme")
            image = desktop_action("screenshot")
            assert (image["width"], image["height"]) == (width, height)
            png = base64.b64decode(image["base64"])
            assert (
                int.from_bytes(png[16:20], "big") == width
                and int.from_bytes(png[20:24], "big") == height
            )
            run("mouse_click", x=12, y=12)
            assert run("evaluate", script="document.activeElement.id")["value"] == "name"

        def shortcut(keys):
            subprocess.run(["xdotool", "key", "--clearmodifiers", keys], check=True, timeout=3)

        shortcut("ctrl+t")
        assert len(run("list_tabs")["tabs"]) == 2
        shortcut("ctrl+l")
        subprocess.run(["xdotool", "type", "--delay", "5", address], check=True, timeout=3)
        shortcut("Return")
        for _ in range(40):
            if run("inspect")["title"] == "Fixture":
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Address bar navigation failed")
        shortcut("ctrl+w")
        assert run("list_tabs")["active"] == tab["tab_id"]
        assert len(run("list_tabs")["tabs"]) == 1
        with socket.create_connection(("127.0.0.1", 5900), timeout=2) as rfb:
            assert rfb.recv(12).startswith(b"RFB")
    window = subprocess.check_output(
        ["xdotool", "search", "--onlyvisible", "--name", "^Loop Sandbox Browser$"], text=True
    ).splitlines()[0]
    pid = int(subprocess.check_output(["xdotool", "getwindowpid", window]))
    time.sleep(0.5)
    assert b"loop_sandbox.worker.desktop_browser" in Path(f"/proc/{pid}/cmdline").read_bytes()
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not Path(f"/proc/{pid}").exists():
            break
        time.sleep(0.1)
    assert run("inspect")["url"] == "about:blank"
    run("open", url=address)
    assert ("fixture=yes" in run("evaluate", script="document.cookie")["value"]) == persistent
    if persistent:
        for index, zone in enumerate(("America/New_York", "Asia/Tokyo")):
            before = run("list_tabs")["active"]
            response = client.post(
                "/echo/operations",
                json={
                    "request_id": f"zone-{index}",
                    "digest": f"zone-{index}",
                    "time_zone": zone,
                    "name": "browser",
                    "arguments": {"action": "open", "url": address},
                },
            )
            assert response.json()["status"] == "succeeded", response.text[:200]
            assert (
                run("evaluate", script="Intl.DateTimeFormat().resolvedOptions().timeZone")["value"]
                == zone
            )
            assert before in {item["id"] for item in run("list_tabs")["tabs"]}
            assert "fixture=yes" in run("evaluate", script="document.cookie")["value"]
    print(f"Browser checks passed (desktop={desktop}, persistent={persistent})")


if __name__ == "__main__":
    with httpx.Client(
        base_url="http://127.0.0.1:8000",
        headers={"X-Worker-Token": os.environ["WORKER_TOKEN"]},
        timeout=30,
    ) as client:
        check(client)
