"""Serialized requests to the worker's system Python and GTK event loop."""

import asyncio
import json
import os

from fastapi import HTTPException

from loop_sandbox.contracts.models import BrowserAction

browser_lock = asyncio.Lock()


class BrowserError(Exception):
    pass


async def close_browser(state):
    child = getattr(state, "webkit", None)
    state.webkit = None
    if child is None or child.returncode is not None:
        return
    child.stdin.close()
    try:
        await asyncio.wait_for(child.wait(), 2)
    except TimeoutError:
        child.kill()
        await child.wait()


async def _exchange(state, body):
    child = getattr(state, "webkit", None)
    if child is None or child.returncode is not None:
        child = await asyncio.create_subprocess_exec(
            "/usr/bin/python3",
            "-m",
            "loop_sandbox.worker.desktop_browser",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
            env={key: value for key, value in os.environ.items() if key != "WORKER_TOKEN"},
        )
        state.webkit = child
    payload = body.model_dump(mode="json")
    payload["time_zone"] = os.getenv("TZ")
    child.stdin.write(json.dumps(payload).encode() + b"\n")
    await child.stdin.drain()
    line = await child.stdout.readline()
    if not line:
        raise BrowserError("WebKit browser exited")
    return json.loads(line)


async def run_browser(state, body: BrowserAction):
    async with browser_lock:
        minimum = {"open": 20000, "reload": 15000}.get(body.action, 0)
        timeout = max(body.timeout_ms or 10000, minimum) / 1000
        try:
            child = getattr(state, "webkit", None)
            startup = 5 if child is None or child.returncode is not None else 0
            async with asyncio.timeout(timeout + 2 + startup):
                reply = await _exchange(state, body)
        except asyncio.CancelledError:
            await close_browser(state)
            raise
        except (OSError, ValueError, BrowserError) as error:
            # Never replay an interrupted action or consume its reply on the next request.
            await close_browser(state)
            raise BrowserError(
                "WebKit browser timed out"
                if isinstance(error, TimeoutError)
                else "WebKit browser unavailable"
            ) from error
        if "error" in reply:
            raise HTTPException(reply["status"], reply["error"])
        return reply["result"]
