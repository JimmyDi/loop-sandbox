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

import httpx


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"""<title>Fixture</title><input id=name><input type=file>
            <button onclick="document.title='Clicked'">Save</button>""")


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
    tab = run("open", url=address)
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
    print(f"Browser checks passed (desktop={desktop}, persistent={persistent})")


if __name__ == "__main__":
    with httpx.Client(
        base_url="http://127.0.0.1:8000",
        headers={"X-Worker-Token": os.environ["WORKER_TOKEN"]},
        timeout=30,
    ) as client:
        check(client)
