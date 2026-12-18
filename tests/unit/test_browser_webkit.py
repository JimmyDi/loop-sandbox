"""Shared WebKitGTK worker transport."""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from loop_sandbox.contracts.models import BrowserAction
from loop_sandbox.worker import browser as backend


@pytest.mark.parametrize("desktop", ["0", "1"])
def test_worker_import_keeps_gui_in_child_process(desktop):
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from loop_sandbox.worker import browser
assert callable(browser.run_browser)
assert 'playwright' not in sys.modules
assert 'gi' not in sys.modules
""",
        ],
        env={**os.environ, "ECHO_DESKTOP": desktop},
        check=True,
    )


def test_browser_reuses_process_and_preserves_action_errors(monkeypatch):
    child = Mock(returncode=None)
    child.stdin.drain = AsyncMock()
    child.stdout.readline = AsyncMock(
        side_effect=[
            b'{"error":"Browser tab not found","status":404}',
            b'{"result":{"tabs":[],"active":null}}',
        ]
    )
    child.wait = AsyncMock()
    launch = AsyncMock(return_value=child)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)

    async def scenario():
        state = SimpleNamespace()
        with pytest.raises(HTTPException) as error:
            await backend.run_browser(state, BrowserAction(action="select_tab", tab_id="missing"))
        assert error.value.status_code == 404
        assert await backend.run_browser(state, BrowserAction(action="list_tabs")) == {
            "tabs": [],
            "active": None,
        }
        await backend.close_browser(state)

    asyncio.run(scenario())
    launch.assert_awaited_once()
    child.stdin.close.assert_called_once()
    assert "WORKER_TOKEN" not in launch.call_args.kwargs["env"]


def test_navigation_timeout_preserves_existing_tabs(monkeypatch):
    child = Mock(returncode=None)
    state = SimpleNamespace(webkit=child)
    exchange = AsyncMock(
        side_effect=[
            {"status": 504, "error": "WebKit navigation timed out"},
            {"result": {"active": "original"}},
        ]
    )
    monkeypatch.setattr(backend, "_exchange", exchange)

    async def scenario():
        with pytest.raises(HTTPException) as error:
            await backend.run_browser(
                state, BrowserAction(action="open", url="https://example.test")
            )
        assert error.value.status_code == 504
        assert (await backend.run_browser(state, BrowserAction(action="list_tabs")))[
            "active"
        ] == "original"

    asyncio.run(scenario())
    assert state.webkit is child
    assert exchange.await_count == 2


@pytest.mark.parametrize("error", [TimeoutError, BrokenPipeError, asyncio.CancelledError])
def test_interrupted_action_discards_process_without_replaying(monkeypatch, error):
    state = SimpleNamespace(webkit=Mock(returncode=None))
    state.webkit.wait = AsyncMock()
    exchange = AsyncMock(side_effect=error)
    monkeypatch.setattr(backend, "_exchange", exchange)
    with pytest.raises(
        asyncio.CancelledError if error is asyncio.CancelledError else backend.BrowserError
    ):
        asyncio.run(backend.run_browser(state, BrowserAction(action="mouse_click", x=3, y=7)))
    assert state.webkit is None
    exchange.assert_awaited_once()
