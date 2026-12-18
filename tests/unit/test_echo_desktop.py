import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from loop_sandbox.contracts.echo import DesktopAction
from loop_sandbox.server.main import app
from loop_sandbox.worker import desktop


def test_only_consecutive_screen_changes_wait_for_vnc(monkeypatch):
    from loop_sandbox.worker import display_size

    sleep = AsyncMock()
    monkeypatch.setattr(display_size, "next_resize", 0)
    monkeypatch.setattr(display_size, "command", AsyncMock())
    a, b = (1280, 800), (800, 1000)
    monkeypatch.setattr(display_size, "geometry", AsyncMock(side_effect=[a, b, b, b, a]))
    monkeypatch.setattr(asyncio, "sleep", sleep)

    async def scenario():
        await display_size.resize(*b)
        await display_size.resize(*b)
        sleep.assert_not_awaited()
        await display_size.resize(*a)
        sleep.assert_awaited_once()
        assert 0 < sleep.await_args.args[0] <= 0.65

    asyncio.run(scenario())


def test_screenshot_fences_and_input_arguments(monkeypatch):
    command = AsyncMock(return_value=b"synthetic-image")
    monkeypatch.setattr(desktop, "command", command)
    monkeypatch.setattr(desktop, "geometry", AsyncMock(return_value=(1280, 800)))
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
    assets = SimpleNamespace(
        send=AsyncMock(
            return_value=SimpleNamespace(
                content=b"fixture",
                status_code=200,
                headers={"content-type": "application/javascript"},
            )
        )
    )
    monkeypatch.setattr(app.state, "desktop_assets", assets, raising=False)
    client = TestClient(app)
    for name in ("rfb", "display"):
        response = client.get(f"/echo/computers/computer/desktop/core/{name}.js")
        assert response.content == b"fixture"
    assert assets.send.await_count == 2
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
        assert kwargs["compression"] is None and kwargs["max_queue"] == 4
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


def test_worker_operation_surfaces_exception_detail(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from loop_sandbox.worker import echo_operations as worker_echo

    monkeypatch.setenv("HOME", str(tmp_path))

    async def broken_dispatch(*args):
        raise RuntimeError("Browser page crashed")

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
        assert "RuntimeError: Browser page crashed" in outcome["error"]["message"]

    asyncio.run(scenario())


def test_resize_invalidates_capture_and_checks_actual_screen(monkeypatch):
    from pydantic import ValidationError

    monkeypatch.setattr(desktop, "snapshot_id", "previous")
    monkeypatch.setattr(desktop, "resize", AsyncMock())
    monkeypatch.setattr(desktop, "geometry", AsyncMock(return_value=(960, 1280)))
    monkeypatch.setattr(desktop, "capture", AsyncMock(return_value=b"synthetic"))
    command = AsyncMock()
    monkeypatch.setattr(desktop, "command", command)
    with pytest.raises(ValidationError):
        DesktopAction(action="resize", width=1921, height=900)

    async def scenario():
        result = await desktop.run(DesktopAction(action="resize", width=960, height=1280))
        assert result == {"width": 960, "height": 1280}
        with pytest.raises(HTTPException) as stale:
            await desktop.run(DesktopAction(action="click", screenshot_id="previous"))
        assert stale.value.status_code == 409
        shot = await desktop.run(DesktopAction(action="screenshot"))
        assert (shot["width"], shot["height"]) == (960, 1280)
        with pytest.raises(HTTPException) as outside:
            await desktop.run(
                DesktopAction(action="click", screenshot_id=shot["screenshot_id"], x=960)
            )
        assert outside.value.status_code == 422
        command.assert_not_awaited()
        await desktop.run(
            DesktopAction(action="click", screenshot_id=shot["screenshot_id"], x=959, y=1279)
        )
        command.assert_awaited_once_with("xdotool", "mousemove", "959", "1279", "click", "1")

    asyncio.run(scenario())
