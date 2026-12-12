import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from loop_sandbox.contracts.echo import DesktopAction
from loop_sandbox.server.main import app
from loop_sandbox.worker import desktop


def test_screenshot_fences_and_input_arguments(monkeypatch):
    command = AsyncMock(return_value=b"synthetic-image")
    monkeypatch.setattr(desktop, "command", command)
    monkeypatch.setattr(desktop, "capture", AsyncMock(return_value=b"synthetic-image"))
    monkeypatch.setattr(desktop, "snapshot_id", None)

    async def scenario():
        with pytest.raises(HTTPException):
            await desktop.run(DesktopAction(action="click"))
        image = await desktop.run(DesktopAction(action="screenshot"))
        assert await desktop.preview() == b"synthetic-image"
        assert desktop.snapshot_id == image["screenshot_id"]
        await desktop.run(
            DesktopAction(action="type", screenshot_id=image["screenshot_id"], text="--help")
        )
        assert command.call_args.args == ("xdotool", "type", "--clearmodifiers", "--file", "-")
        assert command.call_args.kwargs["stdin"] == b"--help"
        with pytest.raises(HTTPException):
            await desktop.run(DesktopAction(action="click", screenshot_id=image["screenshot_id"]))

    asyncio.run(scenario())


def test_desktop_assets_and_viewer_require_authentication():
    client = TestClient(app)
    assert client.get("/echo/computers/computer/viewer").status_code == 401
    assert client.get("/echo/computers/computer/desktop/core/rfb.js").status_code == 401
    with client.websocket_connect("/echo/computers/computer/desktop-stream") as socket:
        socket.send_json({"token": "invalid", "lease_id": "invalid"})
        assert socket.receive()["type"] == "websocket.close"


def test_desktop_asset_and_preview_allow_local_auth_bypass(monkeypatch):
    from types import SimpleNamespace

    from loop_sandbox.server import desktop_stream

    monkeypatch.setenv("LOOP_SANDBOX_AUTH_DISABLED", "1")
    monkeypatch.setattr(
        desktop_stream.echo_lifecycle,
        "require",
        lambda sid, owner: {
            "state": "running",
            "desktop": True,
            "url": "http://127.0.0.1:8000",
            "owner": owner,
        },
    )
    monkeypatch.setattr(
        desktop_stream, "forward", AsyncMock(return_value=SimpleNamespace(content=b"png-bytes"))
    )
    client = TestClient(app)
    res = client.get("/echo/computers/computer/preview")
    assert res.status_code == 200
    assert res.content == b"png-bytes"


def test_echo_mcp_preserves_image_content(monkeypatch):
    from types import SimpleNamespace

    from mcp.types import ImageContent, TextContent

    from loop_sandbox.integrations.mcp import echo

    monkeypatch.setattr(
        echo,
        "execute",
        AsyncMock(
            return_value={
                "status": "succeeded",
                "result": {"base64": "aGVsbG8=", "mime_type": "image/png"},
            }
        ),
    )
    context = SimpleNamespace(
        request_context=SimpleNamespace(
            request=SimpleNamespace(
                headers={
                    "echo-conversation-id": "chat",
                    "echo-agent-id": "agent",
                    "echo-execution-id": "run",
                    "echo-sandbox-id": "computer",
                },
                scope={"loop.client_id": "owner"},
            )
        )
    )
    result = asyncio.run(
        echo.computer_operation("request", 1, "desktop", {"action": "screenshot"}, context)
    )
    assert isinstance(result[0], TextContent) and isinstance(result[1], ImageContent)
    assert "aGVsbG8=" not in result[0].text


def test_read_only_watch_does_not_grant_control(monkeypatch):
    from types import SimpleNamespace

    from loop_sandbox.server import desktop_sessions, desktop_stream, echo_operations

    monkeypatch.setattr(
        desktop_stream.echo_lifecycle,
        "require",
        lambda *args: {
            "state": "running",
            "desktop": True,
        },
    )
    monkeypatch.setattr(
        desktop_stream, "forward", AsyncMock(return_value=SimpleNamespace(content=b"synthetic-png"))
    )
    monkeypatch.setattr(echo_operations, "leases", {})
    client = TestClient(app)
    client.cookies.set("echo_desktop", desktop_sessions.issue("owner", "computer"))
    watch = client.get("/echo/computers/computer/watch")
    assert watch.status_code == 200
    assert "./preview" in watch.text
    assert "desktop-stream" not in watch.text
    assert client.get("/echo/computers/computer/preview").content == b"synthetic-png"
    assert client.get("/echo/computers/computer/viewer").status_code == 409
    assert not echo_operations.leases


def test_read_only_ticket_never_opens_interactive_rfb_tunnel(monkeypatch):
    from loop_sandbox.server import desktop_sessions, desktop_stream, echo_operations

    monkeypatch.setattr(desktop_stream, "authentication_disabled", lambda: False)
    monkeypatch.setattr(
        desktop_stream.echo_lifecycle, "require", lambda *_: {"state": "running", "desktop": True}
    )
    monkeypatch.setattr(echo_operations, "leases", {})
    connect = AsyncMock()
    monkeypatch.setattr(desktop_stream, "connect", connect)
    client = TestClient(app)
    client.cookies.set("echo_desktop", desktop_sessions.issue("owner", "computer"))
    with client.websocket_connect("/echo/computers/computer/desktop-stream") as socket:
        socket.send_json({})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_bytes()
    connect.assert_not_called()


def test_watch_mode_connects_to_read_only_rfb_port_without_lease(monkeypatch):
    from contextlib import asynccontextmanager

    from loop_sandbox.server import desktop_sessions, desktop_stream, echo_operations

    monkeypatch.setattr(desktop_stream, "authentication_disabled", lambda: False)
    monkeypatch.setattr(
        desktop_stream.echo_lifecycle,
        "require",
        lambda *_: {
            "state": "running",
            "desktop": True,
            "url": "http://worker-host:8000",
        },
    )
    monkeypatch.setattr(echo_operations, "leases", {})

    captured = {}

    class FakeWorker:
        async def send(self, message):
            pass

        def __aiter__(self):
            return self

        async def __anext__(self):
            if captured.get("sent"):
                raise StopAsyncIteration
            captured["sent"] = True
            return b"RFB 003.008\n"

    @asynccontextmanager
    async def fake_connect(uri, **kwargs):
        captured["uri"] = uri
        yield FakeWorker()

    monkeypatch.setattr(desktop_stream, "connect", fake_connect)
    client = TestClient(app)
    client.cookies.set("echo_desktop", desktop_sessions.issue("owner", "computer"))
    with client.websocket_connect("/echo/computers/computer/desktop-stream") as socket:
        socket.send_json({"mode": "watch"})
        assert socket.receive_bytes() == b"RFB 003.008\n"
    assert captured["uri"] == "ws://worker-host:6081/websockify"
    assert not echo_operations.leases


def test_persistent_browser_reuses_context_across_operations_and_supports_tabs(monkeypatch):
    from types import SimpleNamespace

    from loop_sandbox.contracts.models import BrowserAction
    from loop_sandbox.worker import browser as worker_browser

    class FakeLocator:
        def __init__(self, text):
            self._text = text

        async def inner_text(self):
            return self._text

    class FakePage:
        def __init__(self, url="about:blank"):
            self.url = url
            self._closed = False

        def is_closed(self):
            return self._closed

        def set_default_timeout(self, value):
            pass

        async def goto(self, url, **kwargs):
            self.url = url

        async def title(self):
            return "Title:" + self.url

        def locator(self, selector):
            return FakeLocator("Body:" + self.url)

        async def evaluate(self, script):
            return {"evaluated": script}

        async def bring_to_front(self):
            pass

        async def close(self):
            self._closed = True

    class FakeContext:
        def __init__(self):
            self.browser = None
            self.pages = [FakePage("https://example.test/initial")]

        async def new_page(self):
            page = FakePage()
            self.pages.append(page)
            return page

        async def close(self):
            for page in self.pages:
                await page.close()

    launch_calls = 0

    captured_kwargs = {}

    class FakeChromium:
        async def launch_persistent_context(self, *args, **kwargs):
            nonlocal launch_calls
            launch_calls += 1
            captured_kwargs.update(kwargs)
            return FakeContext()

    class FakePw:
        chromium = FakeChromium()

        async def stop(self):
            pass

    class FakeAsyncPlaywright:
        async def start(self):
            return FakePw()

    monkeypatch.setenv("ECHO_WORKER", "1")
    monkeypatch.setenv("ECHO_DESKTOP", "1")
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    monkeypatch.setattr(worker_browser, "async_playwright", lambda: FakeAsyncPlaywright())

    async def scenario():
        state = SimpleNamespace()
        first = await worker_browser.run_browser(
            state, BrowserAction(action="open", url="https://example.test/one")
        )
        assert first["url"] == "https://example.test/one"
        assert captured_kwargs.get("timezone_id") == "Asia/Shanghai"
        assert "--disable-dev-shm-usage" in captured_kwargs.get("args", [])
        assert "--disable-blink-features=AutomationControlled" in captured_kwargs.get("args", [])
        assert "--deny-permission-prompts" in captured_kwargs.get("args", [])
        assert "--disable-session-crashed-bubble" in captured_kwargs.get("args", [])
        assert "--hide-crash-restore-bubble" in captured_kwargs.get("args", [])
        assert "--test-type" in captured_kwargs.get("args", [])
        assert "--disable-features=Translate" in captured_kwargs.get("args", [])
        assert captured_kwargs.get("ignore_default_args") == ["--enable-automation"]
        assert captured_kwargs.get("viewport") is None
        large_script = "x" * 4_000_000
        assert len(BrowserAction(action="evaluate", script=large_script).script) == 4_000_000
        second = await worker_browser.run_browser(
            state, BrowserAction(action="evaluate", script="1 + 1")
        )
        assert second["value"] == {"evaluated": "1 + 1"}
        opened_second = await worker_browser.run_browser(
            state, BrowserAction(action="open", url="https://example.test/two", new_tab=True)
        )
        assert opened_second["url"] == "https://example.test/two"
        listed = await worker_browser.run_browser(state, BrowserAction(action="list_tabs"))
        assert len(listed["tabs"]) == 2
        assert launch_calls == 1
        await worker_browser.close_browser(state)

    asyncio.run(scenario())


def test_worker_operation_surfaces_exception_detail(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from loop_sandbox.worker import echo_operations as worker_echo

    monkeypatch.setenv("HOME", str(tmp_path))

    async def broken_dispatch(*args):
        raise RuntimeError("Chromium page crashed")

    monkeypatch.setattr(worker_echo, "dispatch", broken_dispatch)

    async def scenario():
        outcome = await worker_echo.execute(
            tmp_path,
            SimpleNamespace(),
            {
                "request_id": "req-err-1",
                "digest": "digest-1",
                "name": "browser",
                "arguments": {"action": "snapshot"},
            },
        )
        assert outcome["status"] == "failed"
        assert "RuntimeError: Chromium page crashed" in outcome["error"]["message"]

    asyncio.run(scenario())


def test_desktop_mouse_click_uses_xdotool_with_viewport_offset(monkeypatch):
    from types import SimpleNamespace

    from loop_sandbox.contracts.models import BrowserAction
    from loop_sandbox.worker import browser as worker_browser

    calls = []

    async def fake_xdotool(*args):
        calls.append(args)
        return True

    class FakeMouse:
        def __init__(self):
            self.moved = []

        async def move(self, x, y, steps=1):
            self.moved.append((x, y, steps))

        async def down(self):
            pass

        async def up(self):
            pass

    class FakePage:
        def __init__(self):
            self.url = "https://creator.xiaohongshu.com/publish/publish"
            self.mouse = FakeMouse()

        def is_closed(self):
            return False

        async def bring_to_front(self):
            pass

        async def evaluate(self, script):
            if "screenWidth" in script:
                return {
                    "originX": 0,
                    "originY": 88,
                    "screenWidth": 1280,
                    "screenHeight": 800,
                }
            if "__echoLastMove" in script and "removeEventListener" in script:
                return {"x": 280.0, "y": 630.0}
            return None

    page = FakePage()
    state = SimpleNamespace(
        context=SimpleNamespace(browser=None, pages=[page]),
        tabs={"t1": page},
        active_tab="t1",
        page=page,
    )

    monkeypatch.setenv("ECHO_WORKER", "1")
    monkeypatch.setenv("ECHO_DESKTOP", "1")
    monkeypatch.setattr(worker_browser.shutil, "which", lambda name: "/usr/bin/xdotool")
    monkeypatch.setattr(worker_browser, "_xdotool", fake_xdotool)

    result = asyncio.run(
        worker_browser.run_browser(state, BrowserAction(action="mouse_click", x=288.4, y=640.2))
    )
    assert result == {"performed": "clickAt"}
    assert calls[-1] == (
        "mousemove",
        "--sync",
        "296",
        "738",
        "mousedown",
        "1",
        "sleep",
        "0.05",
        "mouseup",
        "1",
    )
    assert page.mouse.moved == []


def test_configure_profile_preferences_clears_crash_and_prompts(tmp_path):
    import json

    from loop_sandbox.worker import browser as worker_browser

    prefs_dir = tmp_path / "Default"
    prefs_dir.mkdir(parents=True)
    prefs_path = prefs_dir / "Preferences"
    prefs_path.write_text(
        json.dumps({"profile": {"exit_type": "Crashed", "exited_cleanly": False}, "custom": 1}),
        encoding="utf-8",
    )

    worker_browser._configure_profile_preferences(tmp_path)
    updated = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert updated["custom"] == 1
    assert updated["profile"]["exit_type"] == "Normal"
    assert updated["profile"]["exited_cleanly"] is True
    assert updated["profile"]["password_manager_enabled"] is False
    assert updated["credentials_enable_service"] is False
    assert updated["translate"]["enabled"] is False
    assert updated["profile"]["default_content_setting_values"]["geolocation"] == 2
    assert updated["profile"]["default_content_setting_values"]["notifications"] == 2
