"""Resizable X11 input and screenshots. No model runtime lives in the worker."""

import asyncio
import base64
import tempfile
import uuid
from pathlib import Path

from fastapi import HTTPException

from loop_sandbox.contracts.echo import DesktopAction
from loop_sandbox.worker.display_size import command, geometry, resize

lock = asyncio.Lock()
snapshot_id = None


async def capture():
    with tempfile.TemporaryDirectory(prefix="echo-screen-") as directory:
        path = Path(directory) / "screen.png"
        await command("scrot", str(path))
        return path.read_bytes()


async def preview():
    async with lock:
        return await capture()


async def apply_theme(theme: str):
    dark = theme == "dark"
    for channel, key, kind, value in (
        ("xsettings", "/Net/ThemeName", "string", "Adwaita-dark" if dark else "Adwaita"),
        ("xfce4-panel", "/panels/dark-mode", "bool", str(dark).lower()),
    ):
        await command("xfconf-query", "-c", channel, "-p", key, "-n", "-t", kind, "-s", value)


async def run(body: DesktopAction):
    global snapshot_id
    async with lock:
        if body.action == "resize":
            if body.width is None or body.height is None:
                raise HTTPException(422, "Width and height required")
            snapshot_id = None
            await resize(body.width, body.height)
            if body.theme:
                await apply_theme(body.theme)
            return {"width": body.width, "height": body.height}
        if body.action == "screenshot":
            width, height = await geometry()
            image = await capture()
            snapshot_id = uuid.uuid4().hex
            return {
                "screenshot_id": snapshot_id,
                "width": width,
                "height": height,
                "mime_type": "image/png",
                "base64": base64.b64encode(image).decode(),
            }
        if not snapshot_id or body.screenshot_id != snapshot_id:
            raise HTTPException(409, "Take a fresh screenshot before desktop input")
        if body.action == "click":
            width, height = await geometry()
            if body.x >= width or body.y >= height:
                raise HTTPException(422, "Point outside desktop")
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
