"""Fixed-size X11 input and screenshots. No model runtime lives in the worker."""

import asyncio
import base64
import tempfile
import uuid
from pathlib import Path

from fastapi import HTTPException

from loop_sandbox.contracts.echo import DesktopAction

lock = asyncio.Lock()
snapshot_id = None


async def command(*args, stdin=None):
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(stdin), 10)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise HTTPException(503, "Desktop operation failed")
    return output


async def capture():
    with tempfile.TemporaryDirectory(prefix="echo-screen-") as directory:
        path = Path(directory) / "screen.png"
        await command("scrot", str(path))
        return path.read_bytes()


async def preview():
    async with lock:
        return await capture()


async def run(body: DesktopAction):
    global snapshot_id
    async with lock:
        if body.action == "screenshot":
            image = await capture()
            snapshot_id = uuid.uuid4().hex
            return {
                "screenshot_id": snapshot_id,
                "width": 1280,
                "height": 800,
                "mime_type": "image/png",
                "base64": base64.b64encode(image).decode(),
            }
        if not snapshot_id or body.screenshot_id != snapshot_id:
            raise HTTPException(409, "Take a fresh screenshot before desktop input")
        if body.action == "click":
            await command("xdotool", "mousemove", str(body.x), str(body.y), "click", "1")
        elif body.action == "type":
            await command(
                "xdotool", "type", "--clearmodifiers", "--file", "-", stdin=body.text.encode()
            )
        elif body.action == "keypress":
            await command("xdotool", "key", "--clearmodifiers", body.key)
        else:
            button = {"up": "4", "down": "5", "left": "6", "right": "7"}[body.direction]
            await command("xdotool", "click", "--repeat", str(body.amount), button)
        snapshot_id = None
        return {"performed": body.action}


async def invalidate():
    global snapshot_id
    async with lock:
        snapshot_id = None
