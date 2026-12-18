"""Bound Xvfb modes and remove unused modes after switching the virtual output."""

import asyncio
from contextlib import suppress

from fastapi import HTTPException


async def command(*args: str, stdin=None):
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


async def geometry() -> tuple[int, int]:
    width, height = (await command("xdotool", "getdisplaygeometry")).split()
    return int(width), int(height)


next_resize = 0.0


async def resize(width: int, height: int):
    global next_resize
    previous = await geometry()
    if previous == (width, height):
        return
    # Space successive changes without delaying unrelated browser actions.
    loop = asyncio.get_running_loop()
    if next_resize > loop.time():
        await asyncio.sleep(next_resize - loop.time())
    mode = f"loop-{width}x{height}"
    # Xvfb has one virtual output and accepts synthetic 60 Hz timings.
    timings = (
        width,
        width + 8,
        width + 16,
        width + 32,
        height,
        height + 3,
        height + 6,
        height + 10,
    )
    clock = (width + 32) * (height + 10) * 60 / 1_000_000
    if (width, height) == (1920, 1920):
        mode = "1920x1920"
    else:
        await command("xrandr", "--newmode", mode, str(clock), *map(str, timings))
    try:
        if mode.startswith("loop-"):
            await command("xrandr", "--addmode", "screen", mode)
        await command("xrandr", "--output", "screen", "--mode", mode)
        if await geometry() != (width, height):
            raise HTTPException(503, "Display resize failed")
    except BaseException:
        await remove_mode(mode)
        raise
    if previous != (1920, 1920):
        await remove_mode(f"loop-{previous[0]}x{previous[1]}")
    # Idle VNC listeners poll X11 less frequently. Let them finish reallocating
    # the framebuffer before a queued resize can change its dimensions again.
    next_resize = loop.time() + 0.65


async def remove_mode(mode):
    if not mode.startswith("loop-"):
        return
    with suppress(HTTPException):
        await command("xrandr", "--delmode", "screen", mode)
    with suppress(HTTPException):
        await command("xrandr", "--rmmode", mode)


if __name__ == "__main__":
    asyncio.run(resize(1280, 800))
